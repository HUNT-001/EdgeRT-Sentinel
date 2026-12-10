#!/usr/bin/env python3
"""Boot the QNX/QEMU image, drive its console, run captures, import the results. One command, no typing on the target.

  python3 scripts/qnx_autorun.py approach crash wedge          # about 3 min including boot
  python3 scripts/qnx_autorun.py faults                        # fault coverage on QNX
  python3 scripts/qnx_autorun.py soak                          # about 13 min: 10 min run + diagnostics
  python3 scripts/qnx_autorun.py --build approach crash wedge  # rebuild + re-bake the image first (about 2-4 min more)
  python3 scripts/qnx_autorun.py csv:sensor_stale.csv          # any scenario CSV baked into the image

Jobs: faults (10 process faults + 3 sensor-fault scenarios, about 6 min; updates docs/results/workbench/fault_coverage.json), approach, crash, wedge, soak, soak (10 min, logs in RAM), soakdisk (same with logs on the QEMU disk: reproduces the stall), csv:<file>. Needs the SDP env (QNX_SDP, default ~/qnx800), the VM dir
(EDGERT_VM_DIR, default ~/edgert-qnxvm) and the repo venv active (edgert importable). Only the Python standard library is used.
Console log: ~/qnx_autorun_<time>.log. Results are imported into docs/results/{recordings,runtime}.
Soak mode writes no telemetry dump (too large for the console); after it the telemetry file on the target is
summarised (deadline misses, gaps, trips) into docs/results/runtime/qnx_soak_diag_<time>.txt."""
import argparse, atexit, csv, gzip, shlex, shutil, tempfile, getpass, os, pty, re, select, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")
JOBS = {
    "approach": ("approach_rt", "sh ./qnx_capture.sh approach_rt approach_stop.csv", 120),
    "crash": ("crash_rt", "sh ./qnx_capture.sh crash_rt invalid_frame.csv --crash-after 40", 120),
    "wedge": ("wedge_rt", "sh ./qnx_capture.sh wedge_rt invalid_frame.csv --wedge-after 40", 120),
    "reset_refusal": ("reset_refusal", "sh ./qnx_resetcase.sh", 120),  # kill safetyd, opctl reset must be refused
    "latch": ("latch", "sh ./qnx_latchcase.sh", 120),  # latch/release checks; use with --no-import
    "soak": ("soak_ram", "SOAK=1 sh ./qnx_capture.sh soak_ram soak_10min.csv", 1200),  # logs in RAM (default)
    # known-bad reproduction: every log on the QEMU disk. Tripped safetyd twice in 10-minute runs (2026-11-19, 2026-11-22).
    "soakdisk": ("soak1", "LOGDIR=/data/home/root/stack SOAK=1 sh ./qnx_capture.sh soak1 soak_10min.csv", 1200),
}
FAULT_JOBS = [f"fault:{a}:{s}" for s in ("motiond", "safetyd", "actuatord", "riskd", "telemetryd") for a in ("kill", "freeze")] + \
             ["csv:sensor_stale.csv", "csv:dropout_recovery.csv", "csv:invalid_frame.csv", "csv:low_confidence.csv"]
# item 6: four fault cases, each with a low-priority CPU burner and with telemetry overload (use with --repeat 10)
STRESS_CASES = [("kill", "motiond"), ("freeze", "safetyd"), ("kill", "actuatord"), ("freeze", "riskd")]
STRESS_JOBS = [f"stress:{a}:{s}:{v}" for a, s in STRESS_CASES for v in ("burn", "flood")]
STRESSHI_JOBS = [f"stress:{a}:{s}:burnhi" for a, s in STRESS_CASES]   # one burner just below motiond
# item 7 (concurrent faults) and item 8 (recovery timing); qnx_combo.sh
COMBO_JOBS = ["combo:riskd_motiond_delay", "combo:safetyd_actuatord_kill", "combo:safetyd_actuatord_freeze"]
RECOVERY_JOBS = [f"combo:recover_{x}_freeze" for x in ("riskd", "motiond", "safetyd", "actuatord")]
REARM_JOBS = ["combo:rearm_double_restart", "combo:recover_motiond_freeze"]  # item 9. Baseline without REARM_PENDING: --no-rearm combo:rearm_double_restart
DIAG = ["cd $LD", "ls -l telemetry.jsonl", "grep -c deadline_miss telemetry.jsonl",
        "grep deadline_miss telemetry.jsonl | head -40", "grep '\"ev\":\"gap\"' telemetry.jsonl | head -20",
        "grep watchdog_trip telemetry.jsonl", "cd /data/home/root"]


TARGET_SCRIPTS = ("stack_run.sh", "qnx_capture.sh", "qnx_faultcase.sh", "qnx_resetcase.sh", "qnx_combo.sh", "qnx_esp32case.sh", "qnx_repro.sh", "qnx_latchcase.sh", "qnx_priocheck.sh")


def say(text):
    print(f">>> {text}", flush=True)


HOG_CASES = ("load_equal", "cpu_hog", "cpu_hog_all", "load_56")   # a load that can take the Pi away: a lost run ends the set, nothing is retried


def usb_lines(path, offset):
    """The board's own lines that the host reader has written since byte `offset` (USB, not through the target)."""
    if not path or not os.path.exists(path): return []
    with open(path, "rb") as f:
        f.seek(offset); return [x for x in f.read().decode("latin1").split("\n") if " ESP " in x]


def esp32_prompts(con, case, n, tmo):
    """What the person at the board reads. Every line follows something the target script printed; guest_stop is left to the caller after arming."""
    say("WAIT - do not press")
    if case == "stack_stop": say("stack_stop: a second blue blink is expected, DO NOT PRESS")
    if case in HOG_CASES: say(f"{case}: press only for the PRESS BOOT NOW line. If the LED later turns red or blinks blue again, DO NOT PRESS")
    got = con.expect(r"@@ESP-ARM-NOW[^\n]*\n|ESP-ARMED-WAIT armed=\d|ESP32-NO-PORT", tmo, "the board to wait for BOOT")
    if "@@ESP-ARM-NOW" in got:
        say(f"RUN {n}, case {case}: PRESS BOOT NOW\a")
        got = con.expect(r"ESP-ARMED-WAIT armed=\d|ESP32-NO-PORT", tmo, "the arm result")
    if "armed=1" not in got:
        say(f"RUN {n}, case {case}: NOT ARMED - WAIT - do not press"); return
    say("ARMED (green) - DO NOT PRESS ANYTHING")
    if case in HOG_CASES:
        say("WAIT - load phase, DO NOT PRESS, even if the LED turns red or blinks blue" +
            (" (about 15 s)" if case == "cpu_hog" else " (this screen may pause for about 10 s)"))
    if case == "stack_stop":
        con.expect(r"label=after_stack_stop", tmo, "the end of the stack stop")
        say("stack_stop: a second blue blink is expected, DO NOT PRESS (it is happening now)\a")


def esp32_result(row):
    """One line about the run that just finished, from its row in the report CSV."""
    case = row["case"]
    if row.get("armed") != "1": return "not armed"
    if case in HOG_CASES:
        if not row.get("tripped"): return "board result not measured (no USB lines or no load marks)"
        board = (f"board TRIPPED {row['trip_after_load_start_ms']} ms after the load started" if row["tripped"] == "1" else
                 f"board did not trip (largest keepalive gap {int(row.get('max_gap_us') or 0) / 1000:.1f} ms)")
        alive = [v for k, v in row.items() if k.startswith("alive_") and v]
        return f"{board}; safetyd trips {row.get('safetyd_trips')}; actuator output at end {row.get('actuator_applied_at_end')}; {alive.count('1')}/{len(alive)} processes alive"
    if case == "healthy":
        gap = row.get("max_gap_us")
        return f"trips during the run: {row.get('trips_during_run') or 'unknown'} (0 expected)" + (f", largest keepalive gap {int(gap) / 1000:.1f} ms" if gap else "")
    if row.get("board_reset_after_kill") == "1": return "NOT MEASURED, the board reset"
    if row.get("tripped") != "1": return "DID NOT TRIP"
    early = f" BUT {row['trips_before_inject']} trip(s) BEFORE the fault" if row.get("trips_before_inject") not in (None, "", "0") else ""
    if row.get("inject_to_trip_ms"): return f"tripped, {row['inject_to_trip_ms']} ms after the fault{early}"
    return f"tripped, after {int(row['trip_gap_us']) / 1000:.3f} ms of silence{early}"


class Console:
    def __init__(self, cmd, logfile):
        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(cmd, shell=True, stdin=slave, stdout=slave, stderr=slave, close_fds=True,
                                     executable="/bin/bash", start_new_session=True)
        os.close(slave)
        self.buf = b""; self.log = open(logfile, "wb")

    def _pump(self, timeout):
        r, _, _ = select.select([self.master], [], [], timeout)
        if not r:
            return False
        try:
            d = os.read(self.master, 65536)
        except OSError:
            return False
        if not d:
            return False
        self.log.write(d); self.log.flush(); self.buf += d
        return True

    def expect(self, pattern, timeout, what):
        rx = re.compile(pattern.encode() if isinstance(pattern, str) else pattern)
        end = time.time() + timeout
        while time.time() < end:
            if b"password for" in self.buf:  # mkqnximage asks for sudo (QEMU bridge/tap setup): relay the password from the real terminal
                self.buf = b""
                pw = getpass.getpass("sudo password (mkqnximage asks on every boot for the QEMU bridge setup; install /etc/sudoers.d/qnx-qemu to avoid this): ")
                self.send(pw + "\r"); end = time.time() + timeout
            m = rx.search(ANSI.sub(b"", self.buf))
            if m:
                clean = ANSI.sub(b"", self.buf); out = clean[:m.end()]; self.buf = clean[m.end():]
                return out.decode(errors="replace")
            if self.proc.poll() is not None and not self._pump(0.2):
                break
            self._pump(0.5)
        tail = ANSI.sub(b"", self.buf)[-400:].decode(errors="replace")
        raise TimeoutError(f"timed out after {timeout}s waiting for {what}. Last console text:\n{tail}")

    def sync(self, timeout=30, what="the shell"):
        """Return everything printed so far, ending at a unique marker echoed by the shell (robust against stray prompts)."""
        self.n = getattr(self, "n", 0) + 1
        self.send(f"echo @@RDY-{self.n}\r")
        return self.expect(rf"(?m)(?:^|# |\r)@@RDY-{self.n}[ \t\r]*$", timeout, what)   # \r: a bash login shell (SSH) puts one before the output

    def send(self, s):
        os.write(self.master, s if isinstance(s, bytes) else s.encode())


def deploy(host, rdir, arch, opts=()):
    """Copy binaries, target scripts and expanded scenario CSVs to the target (scp, key login)."""
    bins = ROOT / "qnx" / "build" / f"qnx-{arch}"
    if not (bins / "motiond").exists(): sys.exit(f"--deploy: {bins}/motiond is missing; run ARCH={arch} bash scripts/build_qnx.sh")
    with tempfile.TemporaryDirectory() as td:
        for y in sorted((ROOT / "scenarios").glob("*.yaml")):
            subprocess.run([sys.executable, "-m", "edgert.cli", "scenario", "expand", str(y), "--format", "csv", "--out", f"{td}/{y.stem}.csv"], check=True, stdout=subprocess.DEVNULL)
        files = [p for p in bins.iterdir() if p.is_file()] + list(Path(td).glob("*.csv")) + [ROOT / "scripts" / n for n in TARGET_SCRIPTS]
        subprocess.run(["ssh", "-o", "BatchMode=yes", *opts, host, f"mkdir -p {shlex.quote(rdir)}"], check=True)
        subprocess.run(["scp", "-o", "BatchMode=yes", "-q", *opts, *map(str, files), f"{host}:{rdir}/"], check=True)
    print(f"deployed {len(files)} files to {host}:{rdir}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jobs", nargs="+"); ap.add_argument("--build", action="store_true", help="build_qnx.sh + bake_runtime.sh first")
    ap.add_argument("--qemu-cmd", help="override the boot command (testing only)")
    ap.add_argument("--no-import", action="store_true")
    ap.add_argument("--kvm", action="store_true", help="require KVM: abort unless /dev/kvm is writable (mkqnximage then passes --enable-kvm itself); the QEMU command line is recorded for soak runs")
    ap.add_argument("--no-rearm", action="store_true", help="all jobs: REARM=0, no --state-dir (REARM_PENDING is on by default in the target scripts, item 9)")
    ap.add_argument("--repeat", type=int, default=1, help="run the whole job list N times in ONE boot (N>1: results go to docs/results/repeats/ as a CSV + summary, not as per-run files)")
    ap.add_argument("--ssh", metavar="USER@HOST", help="drive a running QNX target over SSH instead of booting QEMU (key login; docs/rpi_bringup.md)")
    ap.add_argument("--ssh-dir", default="/data/home/root/edgert", help="directory on the SSH target holding the binaries, scripts and CSVs")
    ap.add_argument("--ssh-arch", default="aarch64le", help="which qnx/build/qnx-ARCH to copy with --deploy")
    ap.add_argument("--deploy", action="store_true", help="--ssh: copy binaries, scripts and scenario CSVs to --ssh-dir first")
    ap.add_argument("--target-label", default="ssh", help="--ssh: name recorded in the results instead of kvm/tcg (letters and digits)")
    ap.add_argument("--ssh-opt", action="append", default=[], help="--ssh: extra ssh/scp option, as for -o (repeatable), e.g. HostName=192.168.1.7")
    ap.add_argument("--target-desc", help="--ssh: how reports describe the target, e.g. the board model and the connection")
    ap.add_argument("--ssh-cmd", help="--ssh: command that opens the target shell (testing the driver with a local shell)")
    ap.add_argument("--reconnect-tries", type=int, default=5, help="--ssh: attempts to open the target shell (also after a job lost the connection) before giving up; waits --reconnect-wait, doubling, at most 60 s")
    ap.add_argument("--reconnect-wait", type=float, default=10.0, help="--ssh: first wait between connection attempts, seconds")
    ap.add_argument("--resume-log", action="append", default=[], metavar="LOG", help="console log of an earlier, interrupted run of the same job list: the jobs given now (run once) are the missing ones, and the report merges these logs with this run's (qnx_repeat_report.py); the report keeps the earlier run's stamp")
    ap.add_argument("--run-note", help="text added to the header of the merged report (e.g. when and why the earlier run was interrupted)")
    ap.add_argument("--esp32", metavar="DEV", help="with --ssh: the target's serial device wired to the board (e.g. /dev/ser1); otherwise the host serial device of the ESP32 deadman board, given to the guest as its second serial port (/dev/ser2); for esp32:<case> jobs")
    a = ap.parse_args()
    if a.ssh_cmd and not a.ssh: a.ssh = "local-test"
    if a.ssh:
        if a.kvm or a.build: sys.exit("--ssh drives an existing target: --kvm and --build do not apply (cross-build with ARCH=aarch64le scripts/build_qnx.sh)")
        if not re.fullmatch(r"[A-Za-z0-9]+", a.target_label) or a.target_label in ("kvm", "tcg"): sys.exit("--target-label: letters and digits, not kvm/tcg")
        if a.repeat <= 1 and not a.resume_log: a.no_import = True   # single runs are never imported over the QEMU recordings; only the console log is kept
    jobs = []
    names = []
    for j in a.jobs:  # "faults" = the 10 process-fault cases + the 3 sensor-fault scenarios
        names += (FAULT_JOBS if j == "faults" else STRESS_JOBS if j == "stress" else STRESSHI_JOBS if j == "stresshi" else COMBO_JOBS if j == "concurrent" else RECOVERY_JOBS if j == "recovery" else REARM_JOBS if j == "rearm" else [j])
    for j in names:
        if j.startswith("fault:"):
            _, act, svc = j.split(":"); jobs.append((j, f"fault_{act}_{svc}", f"sh ./qnx_faultcase.sh {act} {svc}", 120))
        elif j.startswith("combo:"):
            c = j[6:]; jobs.append((j, (c if c.startswith(("recover_", "rearm_")) else f"fault_combo_{c}") + ("" if not c.startswith(("recover_", "rearm_")) else "_norearm" if a.no_rearm else "_rearm" if c == "rearm_double_restart" else ""), f"sh ./qnx_combo.sh {c}", 120))
        elif j.startswith("esp32:"):
            c = j[6:]
            if c not in ("healthy", "freeze_actuatord", "kill_drive", "guest_stop", "stack_stop", *HOG_CASES): sys.exit("esp32:<healthy|freeze_actuatord|kill_drive|guest_stop|stack_stop|load_equal|cpu_hog|cpu_hog_all|load_56>")
            if c in HOG_CASES and not (a.ssh and os.environ.get("ESP_READER_LOG")): sys.exit(f"esp32:{c} needs --ssh and the host reader of the board's USB port (ESP_READER_LOG; use scripts/pi_esp32_runs.sh)")
            if (c == "guest_stop") == bool(a.ssh) and c in ("guest_stop", "stack_stop"): sys.exit("guest_stop pauses the QEMU guest (not with --ssh); stack_stop is the real-target variant (needs --ssh)")
            jobs.append((j, f"esp32_{c}", (f"ESPDEV={shlex.quote(a.esp32 or '')} " + (f"ARM_WAIT_S={int(os.environ['ARM_WAIT_S'])} " if os.environ.get("ARM_WAIT_S") else "") + "".join(f"{k}={int(os.environ['ESP_' + k])} " for k in ("LOAD", "LOAD_PRIO") if os.environ.get("ESP_" + k)) if a.ssh else "") + f"sh ./qnx_esp32case.sh {c}", 200))
        elif j.startswith("repro:"):
            _, variant, cycle, n, *how = j.split(":")
            if how not in ([], ["spawn"]): sys.exit("repro:<variant>:<cont|kill>:<n>[:spawn]")
            jobs.append((j, "_".join(["repro", variant, cycle, *how]), " ".join(["sh ./qnx_repro.sh", variant, cycle, str(int(n)), *how]), 90 + int(n) // 25))
        elif j.startswith("stress:"):
            _, act, svc, var = j.split(":"); jobs.append((j, f"fault_{act}_{svc}_{var}", f"STRESS={var} sh ./qnx_faultcase.sh {act} {svc}", 120))
        elif j in JOBS: jobs.append((j,) + JOBS[j])
        elif j.startswith("csv:"):
            f = j[4:]; n = Path(f).stem; jobs.append((j, n, f"sh ./qnx_capture.sh {n} {f}", 180))
        else: sys.exit(f"unknown job {j!r}; use esp32:<case>, faults, stress, stresshi, concurrent, recovery, rearm, approach, crash, wedge, soak, soakdisk or csv:<file>")
    if a.no_rearm:   # one switch for every target script (they default to REARM=1)
        jobs = [(k, n, f"export REARM=0; {c}; unset REARM", t) for k, n, c, t in jobs]
    jobs = jobs * max(1, a.repeat)
    sdp = os.environ.get("QNX_SDP", str(Path.home() / "qnx800")); vm = os.environ.get("EDGERT_VM_DIR", str(Path.home() / "edgert-qnxvm"))
    if subprocess.run([sys.executable, "-c", "import edgert"], cwd=ROOT / "host", capture_output=True).returncode != 0 and not os.environ.get("PYTHONPATH"):
        os.environ["PYTHONPATH"] = str(ROOT / "host")
    est = sum(t[3] // (12 if t[0].startswith("soak") else 8) for t in jobs) + 60 + (240 if a.build else 0)
    print(f"jobs: {', '.join(j[0] for j in jobs)}. Rough time: {est // 60} min {est % 60:02d} s (boot included).", flush=True)
    if a.build:
        for s in ("build_qnx.sh", "bake_runtime.sh"):
            print("running", s, flush=True)
            r = subprocess.run(["bash", str(ROOT / "scripts" / s)], cwd=ROOT)
            if r.returncode: sys.exit(f"{s} failed (exit {r.returncode}); nothing was booted")
    if a.kvm and not os.access("/dev/kvm", os.W_OK):
        sys.exit("--kvm: /dev/kvm is not writable for this user (ls -l /dev/kvm; id). Without it mkqnximage falls back to TCG emulation. "
                 "Add the user to the kvm group (sudo adduser $USER kvm, then restart the WSL session) or grant access, then retry. Nothing was booted.")
    if not a.qemu_cmd and not a.ssh:
        run = subprocess.run(["pgrep", "-a", "-f", r"^(\S*/)?qemu-system"], capture_output=True, text=True).stdout.strip()
        if run:
            sys.exit("QEMU is already running:\n" + run + "\nquit it first (pkill -f qemu-system)")
    ssh_opts = [x for o in a.ssh_opt for x in ("-o", o)]
    if a.target_desc: os.environ["EDGERT_TARGET_DESC"] = a.target_desc
    stamp = time.strftime("%Y%m%d-%H%M%S"); logf = Path.home() / f"qnx_autorun_{stamp}.log"
    if a.deploy:
        if not a.ssh or a.ssh_cmd: sys.exit("--deploy needs --ssh")
        deploy(a.ssh, a.ssh_dir, a.ssh_arch, ssh_opts)
    cmd = (a.ssh_cmd or f"exec ssh -tt -o BatchMode=yes -o ServerAliveInterval=5 {shlex.join(ssh_opts)} {shlex.quote(a.ssh)}") if a.ssh else a.qemu_cmd or f'source "{sdp}/qnxsdp-env.sh" >/dev/null 2>&1; cd "{vm}" && exec mkqnximage --run'
    diag = []; logs = [logf]; failures = []; MAX_RESTARTS = 6

    def stop(con):
        try:
            con.send("exit\r" if a.ssh else b"\x01x"); con.proc.wait(timeout=15)
        except Exception:
            try: con.proc.kill()
            except Exception: pass
        con.log.close()

    def boot(k):
        """Open the target. Over SSH a connection that does not come up (the Wi-Fi is gone for a while) is retried with a growing wait;
        everything else (a stale image, a missing file) is not retried."""
        tries = max(1, a.reconnect_tries) if a.ssh else 1
        for j in range(tries):
            try:
                return boot_once(k, j)
            except (TimeoutError, OSError) as e:
                if j + 1 >= tries: raise
                wait = min(60.0, a.reconnect_wait * 2 ** j)
                print(f"connection attempt {j + 1}/{tries} failed ({type(e).__name__}); next attempt in {wait:g} s", flush=True)
                time.sleep(wait)

    def boot_once(k, j=0):
        lf = logf if k == 0 else logf.with_name(f"{logf.stem}_boot{k}.log")
        if j: lf = lf.with_name(f"{lf.stem}_try{j}.log")
        if k or j: logs.append(lf)
        con = Console(cmd, lf)
        try:
            if a.ssh:
                print(f"connecting to {a.ssh} ..." if k == 0 and j == 0 else f"connecting again (retry {k}, attempt {j + 1}) ...", flush=True)
                time.sleep(1); con.send("\r"); con.sync(30, "the target shell")
                con.send(f"cd {shlex.quote(a.ssh_dir)}\r"); con.sync(20, "prompt after cd")
                if not a.ssh_cmd:   # a retry must not meet processes left over from the failed job
                    con.send("slay -f -s SIGKILL motiond safetyd actuatord riskd telemetryd drive_sim sensor_replayd loadgen 2>/dev/null\r"); con.sync(20, "slay")
            else:
                print("booting QNX ..." if k == 0 else f"booting QNX again (restart {k}) ...", flush=True)
                con.expect(r"Startup complete", 180, "'Startup complete' (is the image built? run with --build)")
                time.sleep(1); con.send("\r"); con.sync(30, "the QNX shell")
                con.send("cd /data/home/root\r"); con.sync(20, "prompt after cd")
            con.send("ls\r"); out = con.sync(20, "ls output")
            for need in ("qnx_capture.sh", "stack_run.sh"):
                if need not in out: raise RuntimeError(f"{need} is not on the target. Re-run with " + ("--deploy." if a.ssh else "--build (the image is stale)."))
        except BaseException:
            stop(con); raise
        return con

    if any(j[0].startswith("esp32:") for j in jobs):
        if not a.esp32 and not a.ssh: sys.exit("esp32 jobs need --esp32 DEV")
        if a.ssh and not a.esp32: sys.exit("esp32 jobs over --ssh need --esp32 DEV (the target's device, e.g. /dev/ser1)")
        if not all(j[0].startswith("esp32:") for j in jobs): sys.exit("run esp32 jobs on their own")
    if a.esp32 and not a.ssh:
        if not os.access(a.esp32, os.R_OK | os.W_OK): sys.exit(f"--esp32: {a.esp32} is not readable and writable (attached with usbipd? user in the dialout group?)")
        qopt = Path(vm) / "local" / "qemu-options"
        if qopt.exists(): sys.exit(f"{qopt} already exists; not overwriting it")
        qopt.write_text(f"-serial {a.esp32}\n"); atexit.register(qopt.unlink)
    def qemu_line():
        return subprocess.run(["pgrep", "-a", "-f", r"^(\S*/)?qemu-system"], capture_output=True, text=True).stdout.strip()

    def save_esp32():
        """After every esp32 run: write the report over the runs so far (same file names, overwritten), so a run set that stops early keeps
        what it measured. It works on scrubbed COPIES; the open console logs are not touched."""
        with tempfile.TemporaryDirectory() as td:
            copies = [shutil.copy(f, td) for f in logs if f.suffix == ".log"]
            subprocess.run([sys.executable, str(ROOT / "scripts" / "scrub_ssh_log.py"), *copies], cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "qnx_esp32_report.py"), *copies, stamp], cwd=ROOT, capture_output=True, text=True,
                               env={**os.environ, "ESP_TARGET": a.target_label})
        if r.returncode: print(f"intermediate save failed: {r.stderr.strip()[-300:]}", flush=True); return None
        found = list(ROOT.glob(f"docs/results/esp32/esp32_{stamp}.csv"))
        if not found: return None
        with found[0].open(newline="") as f: return list(csv.DictReader(f))

    con = boot(0); restarts = 0; idx = 0
    target_info = ""
    if a.ssh:   # what the target says about itself, kept with the results
        con.send("uname -a; pidin info\r"); target_info = con.sync(30, "target info")
    qline = "" if a.ssh else qemu_line()   # read while the guest is certainly up: a lost last job leaves no QEMU to ask
    try:
        while idx < len(jobs):
            key, name, cmdline, tmo = jobs[idx]
            t0 = time.time(); print(f"[{key}] running ... ({idx + 1}/{len(jobs)})", flush=True)
            hogcase = key.startswith("esp32:") and key[6:] in HOG_CASES
            reader = os.environ.get("ESP_READER_LOG"); usb_from = os.path.getsize(reader) if hogcase and os.path.exists(reader) else 0
            try:
                con.send(cmdline + "\r")
                if key.startswith("esp32:"):
                    esp32_prompts(con, key[6:], f"{idx + 1}/{len(jobs)}", tmo)
                if key == "esp32:guest_stop":
                    got = con.expect(r"@@ESP-STOP-NOW[\r\n]|ESP-ARMED-WAIT armed=0|ESP32-NO-PORT", tmo, "the stop marker")
                    if "@@ESP-STOP-NOW" in got:   # freeze the whole guest from outside, through the QEMU monitor
                        time.sleep(0.5)
                        for text, pause in (("\x01c", 0.3), ("stop\r", 0.2), ("info status\r", 3.0), ("cont\r", 0.3), ("\x01c", 0.3)):
                            con.send(text); time.sleep(pause)
                con.expect(rf"@@EDGERT-CAPTURE-END name={name}", tmo, f"end of capture {name}")
                con.sync(30, "prompt after the capture")
                if hogcase:
                    time.sleep(1)
                    con.log.write(("\n@@USB-BEGIN\n" + "".join(f"USB {x}\n" for x in usb_lines(reader, usb_from)) + "@@USB-END\n").encode()); con.log.flush()
            except (TimeoutError, OSError) as e:
                if hogcase:   # no reconnect, no next run: the person has to look at the Pi
                    seen = [x for x in usb_lines(reader, usb_from) if " ESP status " not in x]
                    say(f"STOP - the Pi stopped answering in run {idx + 1}/{len(jobs)} ({key[6:]}). Nothing is retried. Please power-cycle the Pi.\a")
                    print("board lines read over USB during that run:\n" + ("\n".join(seen) or "(none)"), flush=True)
                    raise RuntimeError(f"the Pi stopped answering during {key} ({type(e).__name__}); {idx} earlier run(s) are saved (stamp {stamp}); host reader log {reader}")
                # the guest hung or its kernel shut down: record it, reboot, go on with the next job (the failed one is NOT retried or hidden)
                failures.append(f"job {idx + 1}/{len(jobs)} {key}: {type(e).__name__}: {str(e)[-700:]}")
                print(f"[{key}] FAILED ({type(e).__name__}); restart {restarts + 1}/{MAX_RESTARTS}", flush=True)
                stop(con); idx += 1
                if key.startswith("esp32:"):
                    say(f"RESULT {idx}/{len(jobs)} {key[6:]}: RUN LOST (connection or target failure) - WAIT - do not press\a")
                    if a.ssh: save_esp32()
                if restarts >= MAX_RESTARTS: raise RuntimeError("too many guest failures; giving up")
                restarts += 1
                if idx < len(jobs): con = boot(restarts)
                continue
            print(f"[{key}] done in {time.time() - t0:.0f} s", flush=True); idx += 1
            if key.startswith("esp32:") and a.ssh:
                rows = save_esp32()
                say(f"RESULT {idx}/{len(jobs)} {key[6:]}: " + (esp32_result(rows[-1]) if rows else "saved result not readable"))
                say("WAIT - do not press" if idx < len(jobs) else "ALL RUNS DONE - nothing more to press")
            if key in ("soak", "soakdisk"):
                ld = "/data/home/root/stack" if key == "soakdisk" else "/dev/shmem/edgert"
                for c in DIAG:
                    c = c.replace("$LD", ld)
                    if a.ssh and c == "cd /data/home/root": c = f"cd {shlex.quote(a.ssh_dir)}"
                    con.send(c + "\r"); diag.append("$ " + c + "\n" + con.sync(30, c).split("\n", 1)[-1])
        if a.ssh:
            os.environ["EDGERT_ACCEL"] = a.target_label
            os.environ["ESP_TARGET"] = a.target_label
            print("target over SSH, label:", a.target_label, flush=True)
        else:
            accel = "kvm" if re.search(r"(^|\s)--?enable-kvm(\s|$)", qline) else "tcg (no --enable-kvm on the QEMU command line)"
            print("QEMU acceleration:", accel, flush=True)
            os.environ["EDGERT_ACCEL"] = accel.split()[0]   # the repeat report keeps KVM statistics apart from TCG ones
            if a.kvm and accel.split()[0] != "kvm": failures.append("--kvm requested but the QEMU command line has no --enable-kvm: results are NOT KVM results")
            if (a.kvm or (a.esp32 and not a.ssh) or any(j[0].startswith("soak") for j in jobs)) and not (a.esp32 or "").startswith("/dev/pts/"):   # a pty = rehearsal: nothing under docs/
                (ROOT / "docs" / "results" / "runtime" / f"qnx_accel_{stamp}.txt").write_text(f"# QEMU command line of the run {stamp} (pgrep -a, host side)\naccel={accel.split()[0]}\n{qline}\n")
        print("closing the SSH session ..." if a.ssh else "shutting QEMU down ...", flush=True)
    finally:
        stop(con)
    if failures:
        ff = Path.home() / f"qnx_autorun_{stamp}_failures.txt"; ff.write_text("\n\n".join(failures) + "\n"); logs.append(ff)
        print(f"{len(failures)} job(s) failed (guest hang or kernel shutdown); details in {ff}", flush=True)
    if diag:
        p = ROOT / "docs" / "results" / (a.target_label if a.ssh else "runtime") / f"qnx_soak_diag_{stamp}.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# QNX soak diagnostics, grep of the target's telemetry.jsonl after the soak run\n" + "\n".join(diag)); print("wrote", p.relative_to(ROOT))
    if a.ssh:   # before anything copies them into the results: the login banner of a real target can print credentials
        subprocess.run([sys.executable, str(ROOT / "scripts" / "scrub_ssh_log.py"), *a.resume_log, *map(str, logs)], cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
    print("console log:", logf)
    if a.ssh and not a.ssh_cmd:   # runs on a real target are not imported over the virtual-machine records; they get their own directory
        out = ROOT / "docs" / "results" / a.target_label; out.mkdir(parents=True, exist_ok=True)
        text = "".join(f.read_text(errors="replace") for f in logs if f.suffix == ".log").replace("\r", "")
        keep = re.findall(r"^(?:@@EDGERT-CAPTURE-BEGIN.*|@@INFO scenario.*|MOTION summary.*|STATS .*|THREADS .*|SAFETYD trip.*|ACT SUPERVISOR_LOST.*|sensor_replayd: done.*|drive_sim: .*)$", text, re.M)
        head = [f"# run {stamp} on {a.target_desc or a.target_label}: jobs {' '.join(dict.fromkeys(j[0] for j in jobs))}. source: run_{stamp}_console.log.gz", "# target: " + " | ".join(l.strip() for l in target_info.split("\n") if re.match(r"\s*(QNX |CPU:|Processor)", l))]
        if not any(j[0].startswith(("repro:", "fault:", "combo:", "stress:")) for j in jobs) or len(jobs) == 1:
            with gzip.open(out / f"run_{stamp}_console.log.gz", "wt") as g: g.write(text)
            (out / f"run_{stamp}_summary.txt").write_text("\n".join(head + keep) + "\n"); print("wrote", (out / f"run_{stamp}_summary.txt").relative_to(ROOT))
    if any(j[0].startswith("repro:") for j in jobs):
        where = (a.target_desc or f"SSH target '{a.target_label}'") if a.ssh else f"QEMU x86_64 virtual machine ({os.environ['EDGERT_ACCEL']})"
        sys.exit(subprocess.run([sys.executable, str(ROOT / "scripts" / "qnx_repro_report.py"), stamp, where, *map(str, logs)], cwd=ROOT).returncode)
    if jobs[0][0].startswith("esp32:"):
        sys.exit(subprocess.run([sys.executable, str(ROOT / "scripts" / "qnx_esp32_report.py"), *map(str, logs), stamp], cwd=ROOT).returncode)
    if not a.no_import and (a.repeat > 1 or a.resume_log):
        if a.run_note: os.environ["EDGERT_RUN_NOTE"] = a.run_note
        rstamp = Path(a.resume_log[0]).stem.replace("qnx_autorun_", "") if a.resume_log else stamp   # a resumed run is one result: it keeps the first run's stamp
        sys.exit(subprocess.run([sys.executable, str(ROOT / "scripts" / "qnx_repeat_report.py"), *a.resume_log, *map(str, logs), rstamp], cwd=ROOT).returncode)
    if not a.no_import:
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "import_qnx_capture.py"), str(logf)], cwd=ROOT)
        for extra in logs[1:]:
            if extra.suffix == ".log": subprocess.run([sys.executable, str(ROOT / "scripts" / "import_qnx_capture.py"), str(extra)], cwd=ROOT)
        if any(j[0].startswith("fault:") or j[0].startswith("csv:") for j in jobs):
            subprocess.run([sys.executable, str(ROOT / "scripts" / "qnx_fault_report.py")], cwd=ROOT)
        sys.exit(r.returncode)


if __name__ == "__main__":
    try:
        main()
    except (TimeoutError, RuntimeError) as e:
        sys.exit(f"qnx_autorun: {e}")
