"""min/median/max reporting for repeated fault runs (scripts/qnx_repeat_report.py), checked on the committed QNX
repeat captures. The script runs unmodified from a temporary copy, so nothing under docs/results is written."""

import csv
import gzip
import json
import os
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REP = ROOT / "docs" / "results" / "repeats"
STAMP = "20261202-repeat30"
METRICS = ("detect_ms", "watchdog_trip_ms", "supervisor_lost_ms", "zero_speed_ms", "drive_zero_ms", "drive_deadman_ms")


@pytest.fixture(scope="module")
def rerun(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("repeat")
    (tmp / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "qnx_repeat_report.py", tmp / "scripts")
    log = tmp / "console.log"
    log.write_bytes(gzip.decompress((REP / f"faults_{STAMP}_console.log.gz").read_bytes()))
    failures = tmp / f"faults_{STAMP}_failures.txt"
    shutil.copy(REP / failures.name, failures)
    cov = tmp / "docs/results/workbench/fault_coverage.json"
    cov.parent.mkdir(parents=True)
    cov.write_text("{}")
    subprocess.run([sys.executable, str(tmp / "scripts/qnx_repeat_report.py"), str(log), str(failures), STAMP],
                   env={**os.environ, "PYTHONPATH": str(ROOT / "host")}, check=True, capture_output=True, timeout=300)
    return tmp


def test_rerun_reproduces_the_committed_report(rerun):
    out = rerun / "docs/results/repeats"
    for name in (f"faults_{STAMP}.csv", f"faults_{STAMP}_summary.txt"):
        assert (out / name).read_text().splitlines() == (REP / name).read_text().splitlines(), name


def test_rerun_reproduces_the_committed_coverage_statistics(rerun):
    got = json.loads((rerun / "docs/results/workbench/fault_coverage.json").read_text())["qnx_repeats"]
    want = json.loads((ROOT / "docs/results/workbench/fault_coverage.json").read_text())["qnx_repeats"]
    assert got == want


def test_statistics_match_an_independent_computation_from_the_rows():
    rows = list(csv.DictReader((REP / f"faults_{STAMP}.csv").open()))
    cases = json.loads((ROOT / "docs/results/workbench/fault_coverage.json").read_text())["qnx_repeats"]["cases"]
    assert set(cases) == {r["case"] for r in rows}
    checked = 0
    for case, d in cases.items():
        mine = [r for r in rows if r["case"] == case]
        assert d["n"] == len(mine), case
        if not case.startswith("fault_"):
            continue
        for k in METRICS:
            v = [int(r[k]) for r in mine if r[k] != ""]
            assert (k in d) == bool(v), (case, k)
            if v:
                assert d[k] == {"n": len(v), "min": min(v), "median": statistics.median(v), "max": max(v)}, (case, k)
                checked += 1
    assert checked > 0
