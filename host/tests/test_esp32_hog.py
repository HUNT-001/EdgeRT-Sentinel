"""The two ESP32 cases with a busy loop at or above the stack's priority: the load stops by itself (and is killed by its fallback if its own
timer fails), the report takes the board's figures from the lines read over USB, and a lost target ends the run set without a retry.
Tooling only: host build of loadgen, stand-in stack binaries; no target, no board."""

import csv
import os
import shutil
import signal
import subprocess
import sys
import time

import pytest

from edgert import scenario as sc

ROOT = sc.repo_root()


@pytest.fixture(scope="module")
def loadgen():
    subprocess.run(["make", "-C", str(ROOT / "qnx" / "runtime"), "HOST=1", "../build/host/loadgen"], check=True, capture_output=True)
    return str(ROOT / "qnx" / "build" / "host" / "loadgen")


def test_loadgen_stops_itself_after_the_given_seconds(loadgen):
    t0 = time.time()
    r = subprocess.run([loadgen, "burn", "--prio", "63", "--seconds", "1"], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0 and 0.9 < time.time() - t0 < 1.9, r.stdout + r.stderr
    assert "loadgen: start t_ms=" in r.stdout and "seconds=1 fallback_alarm_s=2" in r.stdout and "reason=timer" in r.stdout


def test_fallback_kills_a_loop_that_ignores_its_timer(loadgen):
    t0 = time.time()
    r = subprocess.run([loadgen, "burn", "--prio", "63", "--seconds", "1", "--test-ignore-timer"], capture_output=True, text=True, timeout=20)
    assert r.returncode == -signal.SIGALRM and 1.9 < time.time() - t0 < 3.5


@pytest.mark.parametrize("args", [["burn", "--prio", "50"], ["burn", "--prio", "63"], ["burn", "--seconds", "31"], ["burn", "--seconds", "0"]])
def test_loadgen_refuses_an_unbounded_high_priority_loop(loadgen, args):
    assert subprocess.run([loadgen, *args], capture_output=True, timeout=10).returncode == 2


def stack_stubs(tmp_path, loadgen):
    tgt = tmp_path / "target"; tgt.mkdir()
    for n in ("telemetryd", "drive_sim", "actuatord", "safetyd", "riskd", "motiond", "sensor_replayd"):
        (tgt / n).write_text("#!/bin/sh\nexec sleep 30\n"); (tgt / n).chmod(0o755)
    (tgt / "drive_sim").write_text('#!/bin/sh\necho "ESPRX t_ms=1 ESP status t_us=1 state=LATCHED ok=1"\necho "ESP armed"\nexec sleep 30\n')
    (tgt / "faultinj").write_text('#!/bin/sh\necho "MARK t_ms=$(awk \'{printf "%d", $1*1000}\' /proc/uptime) label=$2"\n'); (tgt / "faultinj").chmod(0o755)
    shutil.copy(loadgen, tgt / "loadgen")
    (tgt / "hold_far.csv").write_text(""); (tgt / "dev").write_text("")
    return tgt


@pytest.mark.parametrize("case,n,prio", [("load_equal", 4, 50), ("cpu_hog", 1, 63), ("cpu_hog_all", 4, 63), ("load_56", 4, 56)])
def test_case_script_runs_the_stated_load_and_reports_the_processes(tmp_path, loadgen, case, n, prio):
    tgt = stack_stubs(tmp_path, loadgen)
    r = subprocess.run(["sh", str(ROOT / "scripts" / "qnx_esp32case.sh"), case], cwd=tgt, capture_output=True, text=True, timeout=90,
                       env={**os.environ, "BIN": str(tgt), "ESPDEV": str(tgt / "dev"), "LOGDIR": str(tmp_path / "log"), "RT": "", "HOG_S": "1", "HOG_POST": "1"})
    assert f"@@INFO hog={n}x_loadgen_burn prio={prio} policy=SCHED_FIFO seconds=1" in r.stdout, r.stdout + r.stderr
    assert r.stdout.count("loadgen: start t_ms=") == n and r.stdout.count("reason=timer") == n
    assert "ESP-ALIVE telemetryd=1 drive_sim=1 actuatord=1 safetyd=1 riskd=1 motiond=1" in r.stdout and "label=before_teardown" in r.stdout


def sandbox(tmp_path, case_script):
    box = tmp_path / "repo"; (box / "scripts").mkdir(parents=True)
    for n in ("qnx_autorun.py", "scrub_ssh_log.py", "qnx_esp32_report.py"):
        shutil.copy(ROOT / "scripts" / n, box / "scripts" / n)
    (box / "host").symlink_to(ROOT / "host")
    tgt = tmp_path / "target"; tgt.mkdir()
    (tgt / "stack_run.sh").write_text(""); (tgt / "qnx_capture.sh").write_text("")
    (tgt / "qnx_esp32case.sh").write_text(case_script)
    (tmp_path / "home").mkdir(); (tmp_path / "usb.txt").write_text("1.0 ESP trip t_us=1 gap_us=100000 last_sender_ms=1 trips=1\n")
    return box, tgt


def drive(tmp_path, box, tgt, *jobs):
    return subprocess.run([sys.executable, str(box / "scripts" / "qnx_autorun.py"), "--ssh", "x@y", "--ssh-cmd", "exec bash --noprofile --norc -i",
                           "--ssh-dir", str(tgt), "--target-label", "pi4", "--esp32", "/dev/x", "--reconnect-tries", "1", *jobs],
                          env={**os.environ, "HOME": str(tmp_path / "home"), "PYTHONPATH": str(ROOT / "host"), "ESP_READER_LOG": str(tmp_path / "usb.txt")},
                          capture_output=True, text=True, timeout=120)


def test_board_figures_come_from_the_usb_lines(tmp_path):
    usb = tmp_path / "usb.txt"
    # load 10000..18000 on the target clock; the board trips after its last keepalive at 10040; a second trip belongs to the teardown
    script = (
        "echo @@EDGERT-CAPTURE-BEGIN name=esp32_$1\n"
        'echo "@@INFO hog=4x_loadgen_burn prio=50 policy=SCHED_FIFO seconds=8 start_after_sensor_s=2"\n'
        'echo "ESP-ARMED-WAIT armed=1 waited_s=1"\n'
        f'echo "2.0 ESP status t_us=900 state=ARMED ok=9 max_gap_us=31000" >> {usb}\n'
        f'echo "3.0 ESP trip t_us=1000 gap_us=100002 last_seq=7 last_sender_ms=10040 trips=1" >> {usb}\n'
        f'echo "4.0 ESP trip t_us=9000 gap_us=100001 last_seq=9 last_sender_ms=22000 trips=2" >> {usb}\n'
        'echo "MARK t_ms=10000 label=load_start"\necho "MARK t_ms=22100 label=before_teardown"\n'
        'echo "SAFETYD trip t_ms=10150 gap_ms=120 reason=6"\necho "ACT t_ms=10160 applied=0 src=safetyd reason=6"\n'
        'echo "loadgen: start t_ms=10000 prio=50 policy=FIFO seconds=8 fallback_alarm_s=9"\n'
        'echo "loadgen: stopped mode=burn iterations=5 t_ms=18000 ran_ms=8000 reason=timer"\n'
        'echo "ESP-ALIVE telemetryd=1 motiond=1"\n'
        "echo @@EDGERT-CAPTURE-END name=esp32_$1\n")
    box, tgt = sandbox(tmp_path, script)
    r = drive(tmp_path, box, tgt, "esp32:load_equal")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "board TRIPPED 140.0 ms after the load started; safetyd trips 1; actuator output at end 0; 2/2 processes alive" in r.stdout
    row = next(csv.DictReader(next((box / "docs" / "results" / "esp32").glob("*.csv")).open()))
    assert (row["tripped"], row["trips_before_load"], row["trip_while_loaded"], row["load_stopped_by_own_timer"]) == ("1", "0", "1", "1")
    assert row["max_gap_us"] == "31000" and row["safetyd_trip_after_load_start_ms"] == "150"   # the line from before the run is not counted


def test_a_target_that_stops_answering_ends_the_set_without_a_retry(tmp_path):
    box, tgt = sandbox(tmp_path, f"echo x >> {tmp_path}/runs\necho ESP-ARMED-WAIT armed=1\nexit_the_shell() {{ :; }}\nkill -9 $PPID\n")
    r = drive(tmp_path, box, tgt, "--repeat", "3", "esp32:cpu_hog")
    assert r.returncode != 0 and "STOP - the Pi stopped answering in run 1/3 (cpu_hog)" in r.stdout and "power-cycle" in r.stdout, r.stdout + r.stderr
    assert (tmp_path / "runs").read_text().count("x") == 1 and "connecting again" not in r.stdout
