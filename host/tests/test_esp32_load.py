"""The CPU load option of the ESP32 deadman runs: the target script (run here with stand-in binaries) starts the burners and stops them on
every exit path, and the report states the load. Tooling only; no target, no board, no runtime."""

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from edgert import scenario as sc

ROOT = sc.repo_root()


def target(tmp_path):
    tgt = tmp_path / "t"; tgt.mkdir()
    for n in ("telemetryd", "drive_sim", "actuatord", "safetyd", "riskd", "motiond", "sensor_replayd", "faultinj"):
        (tgt / n).write_text("#!/bin/sh\nexit 0\n"); (tgt / n).chmod(0o755)
    (tgt / "loadgen").write_text(f'#!/bin/sh\necho "$$ $*" >> {tmp_path}/load_pids\nexec sleep 60\n'); (tgt / "loadgen").chmod(0o755)
    (tgt / "approach_stop.csv").write_text("")
    (tgt / "dev").write_text("")
    return tgt


def env(tmp_path, tgt, **extra):
    return {**os.environ, "BIN": str(tgt), "ESPDEV": str(tgt / "dev"), "LOGDIR": str(tmp_path / "log"), "RT": "", **extra}


def started(tmp_path):
    f = tmp_path / "load_pids"
    return [line.split(" ", 1) for line in f.read_text().splitlines()] if f.exists() else []


def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except FileNotFoundError:
        return False


def test_load_runs_during_the_case_and_is_stopped_at_the_end(tmp_path):
    tgt = target(tmp_path)
    r = subprocess.run(["sh", str(ROOT / "scripts" / "qnx_esp32case.sh"), "healthy"], cwd=tgt, env=env(tmp_path, tgt, LOAD="3", ARM_WAIT_S="1"),
                       capture_output=True, text=True, timeout=60)
    assert "@@INFO load=3x_loadgen_burn prio=5" in r.stdout and "ESP-LOAD alive_at_end=3 of=3" in r.stdout, r.stdout + r.stderr
    assert [a for _, a in started(tmp_path)] == ["burn --prio 5"] * 3
    assert not any(alive(p) for p, _ in started(tmp_path))


@pytest.mark.parametrize("sig", [signal.SIGHUP, signal.SIGTERM, signal.SIGINT])
def test_load_is_stopped_when_the_case_is_interrupted(tmp_path, sig):
    tgt = target(tmp_path)
    p = subprocess.Popen(["sh", str(ROOT / "scripts" / "qnx_esp32case.sh"), "healthy"], cwd=tgt, env=env(tmp_path, tgt, LOAD="2", ARM_WAIT_S="60"),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
    end = time.time() + 30
    while len(started(tmp_path)) < 2 and time.time() < end:
        time.sleep(0.1)
    assert len(started(tmp_path)) == 2 and all(alive(pid) for pid, _ in started(tmp_path))
    p.send_signal(sig); p.wait(timeout=30)
    assert p.returncode != 0 and not any(alive(pid) for pid, _ in started(tmp_path))


def test_no_load_by_default(tmp_path):
    tgt = target(tmp_path)
    r = subprocess.run(["sh", str(ROOT / "scripts" / "qnx_esp32case.sh"), "healthy"], cwd=tgt, env=env(tmp_path, tgt, ARM_WAIT_S="1"),
                       capture_output=True, text=True, timeout=60)
    assert "load=" not in r.stdout and "ESP-LOAD" not in r.stdout and not started(tmp_path)


def test_driver_passes_the_load_and_saves_each_run_as_it_finishes(tmp_path):
    box = tmp_path / "repo"; (box / "scripts").mkdir(parents=True)
    for n in ("qnx_autorun.py", "scrub_ssh_log.py", "qnx_esp32_report.py"):
        shutil.copy(ROOT / "scripts" / n, box / "scripts" / n)
    (box / "host").symlink_to(ROOT / "host")
    tgt = tmp_path / "target"; tgt.mkdir()
    (tgt / "stack_run.sh").write_text(""); (tgt / "qnx_capture.sh").write_text("")
    out = box / "docs" / "results" / "esp32"
    # the second run records how many rows were already on disk when it started
    (tgt / "qnx_esp32case.sh").write_text(
        f"cat {out}/*.csv 2>/dev/null | wc -l >> {tmp_path}/rows_seen\n"
        "echo @@EDGERT-CAPTURE-BEGIN name=esp32_$1\n"
        'echo "@@INFO load=${LOAD}x_loadgen_burn prio=$LOAD_PRIO"\n'
        'echo "ESP-ARMED-WAIT armed=1 waited_s=1"\necho "ESP-LOAD alive_at_end=$LOAD of=$LOAD"\n'
        "echo @@EDGERT-CAPTURE-END name=esp32_$1\n")
    home = tmp_path / "home"; home.mkdir()
    r = subprocess.run([sys.executable, str(box / "scripts" / "qnx_autorun.py"), "--ssh", "x@y", "--ssh-cmd", "exec bash --noprofile --norc -i",
                        "--ssh-dir", str(tgt), "--target-label", "pi4", "--esp32", "/dev/x", "--repeat", "2", "esp32:healthy"],
                       env={**os.environ, "HOME": str(home), "PYTHONPATH": str(ROOT / "host"), "ESP_LOAD": "4", "ESP_LOAD_PRIO": "5"},
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "rows_seen").read_text().split() == ["0", "2"]   # header + run 1 saved before run 2 began
    summary = next(out.glob("*_summary.txt")).read_text()
    assert "CPU load during the runs: 4 x 'loadgen burn' busy loop at SCHED_FIFO priority 5." in summary
    assert "healthy: n=2 armed=2" in summary and "load_alive_at_end n=2 min=4" in summary


def test_prompts_follow_what_the_target_reports(tmp_path):
    box = tmp_path / "repo"; (box / "scripts").mkdir(parents=True)
    for n in ("qnx_autorun.py", "scrub_ssh_log.py", "qnx_esp32_report.py"):
        shutil.copy(ROOT / "scripts" / n, box / "scripts" / n)
    (box / "host").symlink_to(ROOT / "host")
    tgt = tmp_path / "target"; tgt.mkdir()
    (tgt / "stack_run.sh").write_text(""); (tgt / "qnx_capture.sh").write_text("")
    (tgt / "qnx_esp32case.sh").write_text(
        "echo @@EDGERT-CAPTURE-BEGIN name=esp32_$1\n"
        'sleep 1; echo "@@ESP-ARM-NOW case=$1 (press BOOT)"\n'
        'sleep 1; echo "ESP-ARMED-WAIT armed=1 waited_s=1"\n'
        'echo "MARK t_ms=1000 label=before_stack_stop"; sleep 1; echo "MARK t_ms=9000 label=after_stack_stop"\n'
        'echo "ESPRX t_ms=1200 ESP trip t_us=5 gap_us=100002 last_seq=7 last_sender_ms=1000"\n'
        "echo @@EDGERT-CAPTURE-END name=esp32_$1\n")
    home = tmp_path / "home"; home.mkdir()
    r = subprocess.run([sys.executable, str(box / "scripts" / "qnx_autorun.py"), "--ssh", "x@y", "--ssh-cmd", "exec bash --noprofile --norc -i",
                        "--ssh-dir", str(tgt), "--target-label", "pi4", "--esp32", "/dev/x", "--repeat", "2", "esp32:stack_stop"],
                       env={**os.environ, "HOME": str(home), "PYTHONPATH": str(ROOT / "host")}, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    said = [line[4:].rstrip("\a") for line in r.stdout.split("\n") if line.startswith(">>> ")]
    second = "stack_stop: a second blue blink is expected, DO NOT PRESS"
    one = lambda n: ["WAIT - do not press", second, f"RUN {n}/2, case stack_stop: PRESS BOOT NOW", "ARMED (green) - DO NOT PRESS ANYTHING",
                     second + " (it is happening now)", f"RESULT {n}/2 stack_stop: tripped, after 100.002 ms of silence"]
    assert said == one(1) + ["WAIT - do not press"] + one(2) + ["ALL RUNS DONE - nothing more to press"]
    assert "PRESS BOOT NOW\a" in r.stdout
