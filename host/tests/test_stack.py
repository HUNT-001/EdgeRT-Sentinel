"""Full pipeline on the host (Unix-socket transport): sensor_replayd -> motiond -> riskd -> actuatord,
with safetyd watching. Checks behaviour and fault reactions. Logic only: real-time numbers come from QNX."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from edgert import scenario as sc

ROOT = sc.repo_root()
BIN = ROOT / "qnx" / "build" / "host"
pytestmark = pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")

ACT = re.compile(r"ACT t_ms=(\d+) applied=(-?\d+) src=(\w+) reason=(\d+)")
MOT = re.compile(r"MOTION t_ms=(\d+) cycle=(\d+) state=(\d) reason=(\d+) speed=(\d+)")
FAULT = re.compile(r"MOTION FAULT (\w+) t_ms=(\d+) cycle=(\d+)")
TRIP = re.compile(r"SAFETYD trip t_ms=(\d+) gap_ms=(\d+) reason=(\d+)")
SUMMARY = re.compile(r"MOTION summary cycles=(\d+) misses=(\d+) late=(\d+) max_late_us=(\d+) max_exec_us=(\d+) "
                     r"riskd_err=(\d+) act_err=(\d+)")


@pytest.fixture(scope="module", autouse=True)
def built():
    subprocess.run(["make", "-s", "-C", str(ROOT / "qnx" / "runtime"), "HOST=1"], check=True)


def run_stack(tmp_path, scenario, *motiond_args):
    csv = tmp_path / f"{scenario}.csv"
    csv.write_text("\n".join(sc.to_csv_lines(sc.expand(sc.load(ROOT / "scenarios" / f"{scenario}.yaml")))) + "\n")
    env = {"LOGDIR": str(tmp_path / "logs"), "TAIL_MS": "600", "PATH": "/usr/bin:/bin"}
    r = subprocess.run(["sh", str(ROOT / "scripts" / "stack_run.sh"), str(BIN), str(csv), *motiond_args],
                       env=env, capture_output=True, text=True, timeout=60)
    logs = {n: (tmp_path / "logs" / f"{n}.log").read_text() for n in ("actuatord", "safetyd", "motiond", "sensor")}
    return r.returncode, {
        "act": [(int(t), int(a), s, int(rs)) for t, a, s, rs in ACT.findall(logs["actuatord"])],
        "mot": [tuple(map(int, m)) for m in MOT.findall(logs["motiond"])],
        "fault": FAULT.findall(logs["motiond"]),
        "trip": [tuple(map(int, m)) for m in TRIP.findall(logs["safetyd"])],
        "summary": SUMMARY.search(logs["motiond"]),
        "raw": logs,
    }


def test_blip_degrades_recovers_then_stops_only_when_sensor_dies(tmp_path):
    rc, r = run_stack(tmp_path, "invalid_frame")
    assert rc == 0, r["raw"]["sensor"]
    states = [(s, reason) for _, _, s, reason, _ in r["mot"]]
    assert (1, 3) in states                                   # DEGRADED / RISK_INVALID during the blip
    blip = states.index((1, 3))
    assert (0, 0) in states[blip:]                            # recovered to NORMAL afterwards
    stops = [x for x in states if x[0] == 2]
    assert stops == [(2, 1)]                                  # only stop: sensor silent after the scenario ended
    assert not r["trip"]                                      # watchdog never fired: motiond stayed alive
    s = r["summary"]
    assert s and int(s.group(1)) > 50 and int(s.group(7)) == 0  # act_err == 0


def test_stale_sensor_stops_and_actuator_follows(tmp_path):
    rc, r = run_stack(tmp_path, "sensor_stale")
    assert rc == 0
    stop = next(m for m in r["mot"] if m[2] == 2)
    assert stop[3] == 1                                       # reason SENSOR_STALE
    assert r["act"][-1][1] == 0                               # actuator ended at 0
    zero_t = next(t for t, a, src, _ in r["act"] if a == 0 and t >= stop[0] - 5)
    assert zero_t - stop[0] <= 100
    assert not any(a > 0 for t, a, _, _ in r["act"] if t > zero_t)   # nothing re-applied after stop


@pytest.mark.parametrize("fault,n", [("crash", 40), ("wedge", 40)])
def test_motiond_failure_is_caught_by_independent_watchdog(tmp_path, fault, n):
    # Setup: the injection must hit a live stack. On a starved CI runner motiond can miss its 60 ms heartbeat before it
    # reaches the injected cycle; safetyd then (correctly) trips and zeroes the actuator before the fault line is logged, and
    # the run no longer tests the injected fault. Such a run is repeated (3 attempts); the assertions below are unchanged.
    # A pre-fault trip is the watchdog reacting to a starved process (fail-safe), not a runtime bug.
    for attempt in range(3):
        (tmp_path / f"try{attempt}").mkdir()
        rc, r = run_stack(tmp_path / f"try{attempt}", "invalid_frame", f"--{fault}-after", str(n))
        f = next(x for x in r["fault"] if x[0] == fault)
        fault_t = int(f[1])
        if not r["trip"] or r["trip"][0][0] >= fault_t:
            break
    assert r["trip"], r["raw"]["safetyd"]
    t, gap, reason = r["trip"][0]
    assert reason == 6 and gap <= 150
    # actuator forced to zero by safetyd or by its own command timeout, soon after the fault
    zero = next((t_ for t_, a, src, _ in r["act"] if a == 0 and src in ("safetyd", "timeout") and t_ >= fault_t), None)
    assert zero is not None
    assert zero - fault_t <= 400
    assert not any(a > 0 for t_, a, _, _ in r["act"] if t_ > zero)


# ---- operator reset + telemetry -------------------------------------------------------------------------

import json
import os
import time


def _launch(tmp_path, scenario, extra_motiond=()):
    csv = tmp_path / f"{scenario}.csv"
    csv.write_text("\n".join(sc.to_csv_lines(sc.expand(sc.load(ROOT / "scenarios" / f"{scenario}.yaml")))) + "\n")
    env = {**os.environ, "LOGDIR": str(tmp_path / "logs"), "TAIL_MS": "800"}
    return subprocess.Popen(["sh", str(ROOT / "scripts" / "stack_run.sh"), str(BIN), str(csv), *extra_motiond],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _wait_log(path, pattern, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.exists() and re.search(pattern, path.read_text()):
            return True
        time.sleep(0.05)
    return False


def _opctl():
    return subprocess.run([str(BIN / "opctl"), "reset"], capture_output=True, text=True, timeout=10)


def _events(tmp_path):
    return [json.loads(x) for x in (tmp_path / "logs" / "telemetry.jsonl").read_text().splitlines() if x.strip()]


def test_operator_reset_recovers_after_fault_clears(tmp_path):
    p = _launch(tmp_path, "sensor_stale")                      # stale 1.5-2.5 s -> SAFE_STOP, data healthy after
    mlog = tmp_path / "logs" / "motiond.log"
    assert _wait_log(mlog, r"state=2 reason=1")
    time.sleep(1.4)                                           # stale window over, healthy frames flowing, still latched
    r = _opctl()
    assert r.returncode == 0, r.stdout + r.stderr
    out, _ = p.communicate(timeout=60)
    log = mlog.read_text()
    assert "MOTION RESET done" in log, log
    states = [(int(a), int(b)) for a, b in re.findall(r"state=(\d) reason=(\d+)", log)]
    stop = states.index((2, 1))
    assert (1, 0) in states[stop:] and (0, 0) in states[stop:]          # DEGRADED then NORMAL again
    ev = _events(tmp_path)
    assert any(e["ev"] == "operator_reset" and e["src"] == "safety" and e["v0"] == 0 for e in ev)
    assert any(e["ev"] == "operator_reset" and e["src"] == "motion" and e["v0"] == 10 for e in ev)
    assert not any(e["ev"] == "gap" for e in ev), "telemetry lost events"
    acts = [(int(t), int(a)) for t, a in re.findall(r"ACT t_ms=(\d+) applied=(-?\d+) src=motiond", (tmp_path / "logs" / "actuatord.log").read_text())]
    assert any(a > 0 for _, a in acts[len(acts) // 2:])                  # actuator moves again after the reset


def test_operator_reset_refused_while_fault_persists(tmp_path):
    p = _launch(tmp_path, "sensor_stale")
    mlog = tmp_path / "logs" / "motiond.log"
    assert _wait_log(mlog, r"state=2 reason=1")
    r = _opctl()                                              # still inside the stale window
    assert r.returncode == 0                                  # safetyd released the actuator, controller decides
    assert _wait_log(mlog, r"MOTION RESET (done|rejected)")
    log = mlog.read_text()
    assert "MOTION RESET rejected" in log, log                # controller refused: input still unhealthy
    assert "MOTION RESET done" not in log
    p.communicate(timeout=60)


def test_operator_reset_when_not_latched_is_a_noop(tmp_path):
    p = _launch(tmp_path, "approach_stop")
    assert _wait_log(tmp_path / "logs" / "motiond.log", r"state=0 reason=0")
    r = _opctl()
    assert r.returncode == 3 and "not latched" in r.stdout, r.stdout + r.stderr
    p.communicate(timeout=60)


def test_latch_release_path_with_fake_motiond(tmp_path):
    procs = [subprocess.Popen([str(BIN / n), *a], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
             for n, a in (("actuatord", []), ("safetyd", ["--grace-ms", "4000"]))]
    try:
        r = subprocess.run([str(BIN / "latch_test")], capture_output=True, text=True, timeout=30)
        assert "LATCH TEST: PASS" in r.stdout, r.stdout
    finally:
        for p in procs:
            p.terminate()
            p.wait(timeout=5)


def test_actuatord_answers_a_refused_release_explicitly(tmp_path):
    act = subprocess.Popen([str(BIN / "actuatord")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        r = subprocess.run([str(BIN / "latch_test"), "--refused"], capture_output=True, text=True, timeout=30)
        assert "LATCH TEST: PASS" in r.stdout, r.stdout
    finally:
        act.terminate()
        act.wait(timeout=5)


def test_safetyd_counts_only_a_matching_ack_as_released(tmp_path):
    fake = subprocess.Popen([str(BIN / "latch_test"), "--fake-actuatord"], stdout=subprocess.PIPE, text=True)
    safe = None
    try:
        assert "fake actuatord ready" in fake.stdout.readline()
        safe = subprocess.Popen([str(BIN / "safetyd"), "--grace-ms", "4000"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        out = fake.communicate(timeout=30)[0]
        assert "LATCH TEST: PASS" in out, out
        safe.terminate()
        log = safe.communicate(timeout=5)[0]
        assert [int(x) for x in re.findall(r"SAFETYD reset t_ms=\d+ result=(\d+)", log)] == [2, 2, 0], log
    finally:
        for p in (fake, safe):
            if p and p.poll() is None:
                p.kill()
                p.wait(timeout=5)


# ---- process faults injected into the running stack (logic on the host transport; QNX runs are separate) --------

import signal


def _pid(name):
    r = subprocess.run(["pgrep", "-f", f"{BIN}/{name}( |$)"], capture_output=True, text=True)
    pids = [int(x) for x in r.stdout.split()]
    assert pids, f"{name} not running"
    return pids[0]


def _fault_run(tmp_path, service, action, observe_s=1.5):
    """Start hold_far, wait until NORMAL, inject kill/freeze into `service`, observe, return the logs."""
    p = _launch(tmp_path, "hold_far")
    logs = tmp_path / "logs"
    pid = None
    try:
        assert _wait_log(logs / "motiond.log", r"state=0 reason=0", timeout=30), "stack never reached NORMAL"
        time.sleep(0.5)
        pid = _pid(service)
        os.kill(pid, signal.SIGKILL if action == "kill" else signal.SIGSTOP)
        t_fault = time.monotonic()
        time.sleep(observe_s)
        return p, logs, pid, t_fault
    except BaseException:
        if pid:
            os.kill(pid, signal.SIGKILL)
        p.kill()
        raise


def _finish(p, pid):
    try:
        os.kill(pid, signal.SIGKILL)  # a frozen process would otherwise outlive the run
    except ProcessLookupError:
        pass
    p.communicate(timeout=60)


@pytest.mark.parametrize("action", ["kill", "freeze"])
def test_safetyd_loss_latches_the_actuator(tmp_path, action):
    p, logs, pid, _ = _fault_run(tmp_path, "safetyd", action)
    try:
        act = (logs / "actuatord.log").read_text()
        assert re.search(r"ACT SUPERVISOR_LOST t_ms=\d+ gap_ms=\d+", act), act
        gap = int(re.search(r"ACT SUPERVISOR_LOST t_ms=\d+ gap_ms=(\d+)", act).group(1))
        assert 100 < gap <= 200
        acts = ACT.findall(act)
        assert acts[-1][1] == "0" and acts[-1][3] == "9"
        mot = (logs / "motiond.log").read_text()
        assert "state=2 reason=9" in mot, mot                           # motiond follows the actuator override
        assert re.search(r"ACT t_ms=\d+ applied=0 src=supervisor reason=9", act)
        # operator reset must be refused while safetyd is absent
        r = _opctl()
        assert r.returncode != 0, r.stdout
        time.sleep(0.3)
        assert "MOTION RESET rejected" in (logs / "motiond.log").read_text()
        assert ACT.findall((logs / "actuatord.log").read_text())[-1][1] == "0"
        assert any(e["ev"] == "supervisor_lost" for e in _events(tmp_path))
    finally:
        _finish(p, pid)


def test_frozen_actuatord_is_a_motiond_fault_not_a_stall(tmp_path):
    p, logs, pid, _ = _fault_run(tmp_path, "actuatord", "freeze")
    try:
        mot = (logs / "motiond.log").read_text()
        assert re.search(r"MOTION FAULT actuator t_ms=\d+ cycle=\d+", mot), mot
        assert "state=2 reason=7" in mot
        assert "SAFETYD trip" not in (logs / "safetyd.log").read_text()   # motiond kept heartbeating throughout
    finally:
        _finish(p, pid)


def test_frozen_riskd_stops_motiond_itself(tmp_path):
    p, logs, pid, _ = _fault_run(tmp_path, "riskd", "freeze", observe_s=2.0)
    try:
        mot = (logs / "motiond.log").read_text()
        assert re.search(r"state=2 reason=[13]", mot), mot               # motiond reached SAFE_STOP on its own
        assert "SAFETYD trip" not in (logs / "safetyd.log").read_text()  # and never stopped heartbeating
    finally:
        _finish(p, pid)


def test_telemetryd_loss_is_counted_not_fatal(tmp_path):
    p, logs, pid, _ = _fault_run(tmp_path, "telemetryd", "kill", observe_s=1.0)
    try:
        out, _ = p.communicate(timeout=60)
        mot = (logs / "motiond.log").read_text()
        m = re.search(r"MOTION summary .*tele_dropped=(\d+) tele_failed=(\d+)", mot)
        assert m, mot
        assert int(m.group(2)) > 0                                       # events that could not be delivered are counted
        assert not re.search(r"state=2 reason=[^1]", mot), mot           # no control impact (only the end-of-scenario sensor stop)
        assert "SAFETYD trip" not in (logs / "safetyd.log").read_text()
    finally:
        _finish(p, pid)


DRIVE = re.compile(r"DRIVE t_ms=(\d+) output=(-?\d+) src=(\w+)")


@pytest.mark.parametrize("action", ["kill", "freeze"])
def test_drive_sim_zeroes_output_when_actuatord_dies(tmp_path, action):
    """drive_sim is a SOFTWARE MODEL of a hardware deadman: with actuatord killed or frozen, its output goes to 0 within
    about 100 ms and without any command from actuatord (no ACT line after the injection)."""
    p, logs, pid, t_fault = _fault_run(tmp_path, "actuatord", action, observe_s=1.0)
    t_inj_ms = t_fault * 1000                    # CLOCK_MONOTONIC ms at the injection (the wall clock can step, e.g. on WSL)
    try:
        drv = [(int(a), int(b), c) for a, b, c in DRIVE.findall((logs / "drive_sim.log").read_text())]
        assert any(o > 0 and src == "actuatord" for _, o, src in drv), drv      # it followed actuatord before the fault
        zero = [t for t, o, src in drv if o == 0 and src == "deadman" and t >= t_inj_ms - 50]
        assert zero, drv
        assert zero[0] - t_inj_ms <= 200, zero[0] - t_inj_ms                  # deadline 100 ms + poll + scheduling
        assert drv[-1][1] == 0
        last_act_ms = int(re.findall(r"ACT t_ms=(\d+)", (logs / "actuatord.log").read_text())[-1])
        assert last_act_ms < zero[0]                                           # actuatord said nothing at or after the lapse
    finally:
        _finish(p, pid)


def test_drive_sim_follows_actuatord_in_a_healthy_run(tmp_path):
    rc, r = run_stack(tmp_path, "approach_stop")
    text = (tmp_path / "logs" / "drive_sim.log").read_text()
    drv = [(int(a), int(b), c) for a, b, c in DRIVE.findall(text)]
    applied = {a for _, a, _, _ in r["act"]}
    assert drv and max(o for _, o, _ in drv) > 0
    assert {o for _, o, _ in drv} <= applied | {0}   # every drive output was an applied speed (or 0)
    assert "src=deadman" not in text                 # the deadman never lapsed while actuatord was alive


# ---- REARM_PENDING (item 9): a restarted process cannot clear SAFE_STOP by itself --------------------------------------
def _spawn(logs, name, *args, log=None, out=None):
    f = open(out or (logs / f"{log or name}.log"), "w")
    return subprocess.Popen([str(BIN / name), *args], stdout=f, stderr=subprocess.STDOUT)


@pytest.mark.parametrize("rearm", [False, True])
def test_restart_pair_after_safetyd_trip(tmp_path, rearm):
    """motiond dies (safetyd trips and latches actuatord), then actuatord, safetyd AND motiond are restarted and the sensor replay starts again
    (all three latch holders: the running clients have no reconnect logic, so a lone restarted server would not be used at all).
    Without --state-dir (the old behaviour) the restarted pair has lost every latch and drives again with no operator reset: that is the hole.
    With --state-dir both come up in REARM_PENDING, stay at 0 however long healthy inputs flow, and only the operator reset re-arms them."""
    logs = tmp_path / "logs"; logs.mkdir()
    csv = tmp_path / "hold_far.csv"
    csv.write_text("\n".join(sc.to_csv_lines(sc.expand(sc.load(ROOT / "scenarios" / "hold_far.yaml")))) + "\n")
    sd = ["--state-dir", str(logs / "state")] if rearm else []
    if rearm:
        (logs / "state").mkdir()
    procs = []

    def start(name, *args, **kw):
        p = _spawn(logs, name, *args, **kw); procs.append(p); return p
    try:
        start("telemetryd", out=logs / "telemetry.jsonl"); time.sleep(0.3)
        start("drive_sim"); time.sleep(0.3)
        act = start("actuatord", "--drive", *sd)
        saf = start("safetyd", *sd, "--grace-ms", "4000")
        start("riskd", "--persist"); time.sleep(0.8)
        mot = start("motiond", *sd); time.sleep(0.8)
        sens = start("sensor_replayd", "--csv", str(csv), "--tail-ms", "600")
        assert _wait_log(logs / "motiond.log", r"state=0 reason=0", timeout=30), "stack never reached NORMAL"
        mot.kill(); mot.wait()
        assert _wait_log(logs / "safetyd.log", r"SAFETYD trip", timeout=5)
        sens.kill(); act.kill(); saf.kill(); act.wait(); saf.wait()
        time.sleep(0.2)
        start("actuatord", "--drive", *sd, log="actuatord2")
        start("safetyd", *sd, "--grace-ms", "4000", log="safetyd2")
        start("motiond", *sd, log="motiond2"); time.sleep(0.8)
        start("sensor_replayd", "--csv", str(csv), "--tail-ms", "600", log="sensor2")
        time.sleep(3.0)                                           # far more than the 25 healthy cycles + ramp the old behaviour needs
        applied = [int(a) for _, a, _, _ in ACT.findall((logs / "actuatord2.log").read_text())]
        m2 = (logs / "motiond2.log").read_text()
        if not rearm:
            assert max(applied) > 0, (applied, m2)               # the hole: the restarted pair drives with no operator reset
            return
        a2 = (logs / "actuatord2.log").read_text()
        assert "ACT REARM_PENDING" in a2 and "MOTION REARM_PENDING" in m2, (a2, m2)
        assert "state=3 reason=10" in m2
        assert "SAFETYD trip" in (logs / "safetyd2.log").read_text()   # the restarted safetyd starts tripped (reason REARM_PENDING)
        assert max(applied) == 0, applied                          # stayed stopped through 3 s of healthy inputs
        r = _opctl()                                               # the guarded path: operator -> motiond -> safetyd (fresh heartbeat) -> actuatord
        assert r.returncode == 0, r.stdout + r.stderr
        assert _wait_log(logs / "motiond2.log", r"MOTION RESET done", timeout=5), (logs / "motiond2.log").read_text()
        time.sleep(1.0)
        applied = [int(a) for _, a, _, _ in ACT.findall((logs / "actuatord2.log").read_text())]
        assert max(applied) > 0                                    # re-armed: ramps up under its own policy
    finally:
        for p in procs:
            p.kill()
        for p in procs:
            p.wait()


@pytest.mark.parametrize("rearm", [None, "0"])
def test_stack_run_enables_rearm_by_default(tmp_path, rearm):
    """scripts: REARM_PENDING is on unless REARM=0, and markers of an earlier run in the same LOGDIR never carry over."""
    csv = tmp_path / "invalid_frame.csv"
    csv.write_text("\n".join(sc.to_csv_lines(sc.expand(sc.load(ROOT / "scenarios" / "invalid_frame.yaml")))) + "\n")
    state = tmp_path / "logs" / "state"
    state.mkdir(parents=True)
    for n in ("actuatord", "safetyd", "motiond"):
        (state / f"{n}.started").write_text("stale\n")       # left over from an earlier run
    env = {"LOGDIR": str(tmp_path / "logs"), "TAIL_MS": "300", "PATH": "/usr/bin:/bin"}
    if rearm is not None:
        env["REARM"] = rearm
    r = subprocess.run(["sh", str(ROOT / "scripts" / "stack_run.sh"), str(BIN), str(csv)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-2000:]
    assert "REARM_PENDING" not in r.stdout                    # a first start, not a restart
    markers = [(state / f"{n}.started").exists() for n in ("actuatord", "safetyd", "motiond")]
    assert markers == ([True] * 3 if rearm is None else [False] * 3), markers


# ---- external deadman link: drive_sim's keepalives (the board itself is not in this test; a pseudo-terminal stands in) ----
def test_drive_sim_sends_keepalives_only_while_its_deadman_is_healthy(tmp_path):
    import pty
    logs = tmp_path / "logs"; logs.mkdir()
    master, slave = pty.openpty()
    os.set_blocking(master, False)
    got = bytearray()

    def drain(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                got.extend(os.read(master, 4096))
            except BlockingIOError:
                time.sleep(0.005)
        return len(got) // 14

    procs = []
    try:
        procs.append(_spawn(logs, "drive_sim", "--esp32", os.ttyname(slave))); time.sleep(0.3)
        assert drain(0.3) == 0                                   # never refreshed: no keepalive at all
        act = _spawn(logs, "actuatord", "--drive"); procs.append(act)
        time.sleep(0.5); drain(0.1)
        before = drain(1.0)
        got.clear()
        n = drain(1.0)
        assert 25 <= n <= 55, (before, n)                        # about one per 20 ms
        frames = [bytes(got[i:i + 14]) for i in range(0, len(got) - 13, 14)]
        assert all(f[0] == 0xA5 and f[1] == 0x5A and f[2] == 1 and f[3] == 1 for f in frames)
        seqs = [int.from_bytes(f[4:8], "little") for f in frames]
        assert all(b == a + 1 for a, b in zip(seqs, seqs[1:]))
        os.write(master, b"ESP status t_us=1 state=LATCHED\n")
        act.kill(); act.wait()
        drain(0.4); got.clear()
        assert drain(0.5) == 0                                   # actuatord gone: drive_sim's own deadman lapsed, keepalives stop
        assert re.search(r"ESPRX t_ms=\d+ ESP status t_us=1 state=LATCHED", (logs / "drive_sim.log").read_text())
    finally:
        for p in procs:
            p.kill(); p.wait()
        os.close(master); os.close(slave)
