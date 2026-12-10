"""scripts/qnx_priocheck.sh against a stand-in pidin: it passes only when every listed thread is at its launch priority. The real check runs
on the QNX target; this only shows that the script can fail."""

import os
import subprocess

import pytest

from edgert import scenario as sc

ROOT = sc.repo_root()
GOOD = {("safetyd", 1): 60, ("safetyd", 3): 60, ("motiond", 1): 50, ("motiond", 3): 45, ("actuatord", 1): 61, ("drive_sim", 1): 62,
        ("riskd", 1): 50, ("telemetryd", 1): 20, ("sensor_replayd", 1): 30}


def run(tmp_path, threads):
    pidin = tmp_path / "pidin"
    pidin.write_text("#!/bin/sh\ncat <<'X'\n" + "".join(f" 100{i}   {tid} ./{name}   {p}f RECEIVE  1\n" for i, ((name, tid), p) in enumerate(threads.items())) + "X\n")
    pidin.chmod(0o755)
    return subprocess.run(["sh", str(ROOT / "scripts" / "qnx_priocheck.sh")], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "STACK": "true", "SETTLE_S": "0", "SAMPLES": "3"})


def test_passes_when_every_thread_has_its_launch_priority(tmp_path):
    r = run(tmp_path, GOOD)
    assert r.returncode == 0 and "PRIOCHECK PASS" in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("thread", [("safetyd", 1), ("motiond", 1), ("actuatord", 1)])
def test_fails_when_a_thread_has_dropped_to_the_starting_priority(tmp_path, thread):
    r = run(tmp_path, {**GOOD, thread: 10})
    assert r.returncode == 1 and "PRIOCHECK FAIL" in r.stdout and "WRONG in 3 of 3 samples (e.g. 10)" in r.stdout, r.stdout + r.stderr


def test_fails_when_a_thread_is_missing(tmp_path):
    r = run(tmp_path, {k: v for k, v in GOOD.items() if k != ("riskd", 1)})
    assert r.returncode == 1 and "NOT SEEN" in r.stdout
