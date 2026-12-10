"""The launch priorities of the stack: every script that starts it uses the same values, the on-target check expects those values, and no
server runs below one of its callers (fixed-priority channels do not inherit the caller's priority; docs/proposal_priority_fix.md)."""

import re

import pytest

from edgert import scenario as sc

ROOT = sc.repo_root()
SCRIPTS = ("stack_run.sh", "qnx_capture.sh", "qnx_faultcase.sh", "qnx_combo.sh", "qnx_resetcase.sh", "qnx_esp32case.sh")
WANT = {"P_TELE": 20, "P_DRIVE": 62, "P_SAFE": 60, "P_ACT": 61, "P_RISK": 50, "P_MOT": 50, "P_SENS": 30}
RECEIVER = 45     # motiond's receiver thread: motiond's priority - 5
TELE_SENDER = 20  # the telemetry sender thread of safetyd, actuatord and motiond
SHELL = 10        # opctl, started from a shell
# (caller, its priority, server, its priority): every client/server pair of the stack
PAIRS = [
    ("safetyd call worker", WANT["P_SAFE"], "actuatord", WANT["P_ACT"]),
    ("safetyd watchdog", WANT["P_SAFE"], "actuatord", WANT["P_ACT"]),
    ("motiond control", WANT["P_MOT"], "safetyd", WANT["P_SAFE"]),
    ("motiond actuator worker", WANT["P_MOT"], "actuatord", WANT["P_ACT"]),
    ("motiond risk worker", WANT["P_MOT"], "riskd", WANT["P_RISK"]),
    ("actuatord", WANT["P_ACT"], "drive_sim", WANT["P_DRIVE"]),
    ("sensor_replayd", WANT["P_SENS"], "motiond receiver", RECEIVER),
    ("motiond receiver worker", RECEIVER, "safetyd", WANT["P_SAFE"]),
    ("opctl", SHELL, "motiond receiver", RECEIVER),
    ("telemetry senders", TELE_SENDER, "telemetryd", WANT["P_TELE"]),
]


@pytest.mark.parametrize("name", SCRIPTS)
def test_every_launch_script_uses_the_same_priorities(name):
    text = (ROOT / "scripts" / name).read_text()
    found = re.findall(r'\b(P_[A-Z]+)="--prio (\d+)"', text)
    for var, value in found:
        assert int(value) == WANT[var], f"{name}: {var}={value}, expected {WANT[var]}"
    if name != "qnx_capture.sh":   # that one starts the stack through stack_run.sh
        assert {v for v, _ in found} == set(WANT), name


def test_latch_case_uses_the_same_priorities():
    text = (ROOT / "scripts" / "qnx_latchcase.sh").read_text()
    assert f'PA_P="--prio {WANT["P_ACT"]}"' in text and f'PS_P="--prio {WANT["P_SAFE"]}"' in text


def test_the_on_target_check_expects_the_launch_priorities():
    text = (ROOT / "scripts" / "qnx_priocheck.sh").read_text()
    for proc, tid, var in (("safetyd", 1, "P_SAFE"), ("motiond", 1, "P_MOT"), ("actuatord", 1, "P_ACT"), ("drive_sim", 1, "P_DRIVE"),
                           ("riskd", 1, "P_RISK"), ("telemetryd", 1, "P_TELE"), ("sensor_replayd", 1, "P_SENS")):
        assert re.search(rf"^(EXPECT=\")?{proc} {tid} {WANT[var]} ", text, re.M), proc


@pytest.mark.parametrize("caller,cp,server,sp", PAIRS, ids=[f"{c} -> {s}" for c, _, s, _ in PAIRS])
def test_no_server_runs_below_its_caller(caller, cp, server, sp):
    assert sp >= cp, f"{caller} ({cp}) calls {server} ({sp})"
