#!/usr/bin/env python3
"""Terminal demo for screen recording: fault -> watchdog trip -> stop, on QNX 8.0 under QEMU.

    python3 scripts/qnx_demo.py [--build] [--fault kill|freeze] [--no-wait]

The image boots first, off screen. Then it waits for Enter: start the recorder, press Enter, about 19 s of output follow.
--build builds the binaries and the image first (needed once). Same environment as qnx_autorun.py (QNX_SDP, EDGERT_VM_DIR).
"""
import argparse, os, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qnx_autorun import ANSI, ROOT, Console


def stream(con, cmd, timeout=60):
    """Run cmd on the target and print its DEMO| lines as they arrive. Returns the script's exit code."""
    con.send(cmd + "\r")
    end = time.time() + timeout
    while time.time() < end:
        con._pump(0.2)
        *lines, con.buf = con.buf.split(b"\n")
        for raw in lines:
            line = ANSI.sub(b"", raw).decode(errors="replace").rstrip("\r")
            if line.startswith("DEMO| "):
                print(line[6:], flush=True)
            elif line.startswith("DEMO-END rc="):
                return int(line.split("=")[1])
    raise TimeoutError("the demo script did not finish")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build", action="store_true", help="build_qnx.sh + bake_runtime.sh first")
    ap.add_argument("--fault", choices=("kill", "freeze"), default="kill")
    ap.add_argument("--no-wait", action="store_true", help="do not wait for Enter")
    ap.add_argument("--qemu-cmd", help="override the boot command (testing only)")
    ap.add_argument("--dir", default="/data/home/root", help="directory on the target holding the binaries (testing only)")
    a = ap.parse_args()

    sdp = os.environ.get("QNX_SDP", str(Path.home() / "qnx800")); vm = os.environ.get("EDGERT_VM_DIR", str(Path.home() / "edgert-qnxvm"))
    if a.build:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "host")}
        if (ROOT / ".venv" / "bin").is_dir():   # bake_runtime.sh needs the packages of the repo venv, activated or not
            env["PATH"] = f"{ROOT / '.venv' / 'bin'}{os.pathsep}{env['PATH']}"
            for k in ("PYTHONHOME", "PYTHONEXECUTABLE", "PYTHONNOUSERSITE"):   # a tool suite's python3 wrapper leaves these behind
                env.pop(k, None)
        for s in ("build_qnx.sh", "bake_runtime.sh"):
            print("running", s, "...", flush=True)
            r = subprocess.run(["bash", str(ROOT / "scripts" / s)], cwd=ROOT, env=env, capture_output=True, text=True)
            if r.returncode: sys.exit((r.stdout + r.stderr)[-2000:] + f"\n{s} failed (exit {r.returncode})")
    if not a.qemu_cmd and subprocess.run(["pgrep", "-f", r"^(\S*/)?qemu-system"], capture_output=True).returncode == 0:
        sys.exit("QEMU is already running; quit it first")
    cmd = a.qemu_cmd or f'source "{sdp}/qnxsdp-env.sh" >/dev/null 2>&1; cd "{vm}" && exec mkqnximage --run'
    log = Path.home() / f"qnx_demo_{time.strftime('%Y%m%d-%H%M%S')}.log"
    print("booting QNX under QEMU ...", flush=True)
    con = Console(cmd, log)
    try:
        con.expect(r"Startup complete", 180, "'Startup complete' (is the image built? run with --build)")
        time.sleep(1); con.send("\r"); con.sync(30, "the QNX shell")
        con.send(f"cd {a.dir}\r"); con.sync(20, "prompt after cd")
        con.send("ls\r")
        if "qnx_demo.sh" not in con.sync(20, "ls output"):
            sys.exit("qnx_demo.sh is not in the image; run again with --build")
        if not a.no_wait:
            input("Ready. Start the screen recorder, then press Enter. ")
        print("\033[2J\033[H", end="", flush=True)
        rc = stream(con, f"sh ./qnx_demo.sh {a.fault}")
    finally:
        try:
            if not a.qemu_cmd: con.send(b"\x01x")
            else: con.send("exit\r")
            con.proc.wait(timeout=15)
        except Exception:
            con.proc.kill()
        con.log.close()
    sys.exit(rc)


if __name__ == "__main__":
    main()
