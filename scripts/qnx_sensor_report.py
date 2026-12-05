#!/usr/bin/env python3
"""min/median/max reaction times for the four sensor-fault scenarios, from captured QNX console logs.
Usage: PYTHONPATH=host python3 scripts/qnx_sensor_report.py LABEL console.log[.gz] [...]
Writes docs/results/repeats/sensor_<LABEL>.csv (one row per capture) and sensor_<LABEL>_summary.txt.

Times are ms of target clock (1 ms resolution) after the FAULT ONSET:
  - stale, invalid and low-confidence frames arrive and are rejected: onset = the first risk_rejected event. anchor_error_ms is that event's offset from
    the scripted time (first state_change of the capture, i.e. motiond handling scenario t=0, plus the fault start in scenarios/<name>.yaml).
  - dropout sends nothing: onset = the scripted time itself, so it carries an error of that same size (see anchor_error_ms of the other scenarios).
Only events before the scenario's end count: when the replay stops, the missing frames latch SAFE STOP, which is not the fault under test.
  leave_normal_ms : first state_change away from NORMAL        safe_stop_ms : first state_change to SAFE STOP
  zero_applied_ms : first actuator_applied with speed 0        back_normal_ms : return to NORMAL after leaving it
A capture that was not NORMAL when the fault began is listed in the CSV and left out of the statistics.
Only the first fault of a scenario is measured (dropout_recovery's later low-confidence window starts after SAFE STOP has latched)."""
import csv, gzip, os, statistics, sys
from pathlib import Path
import yaml
from edgert import qnxcap

ROOT = Path(__file__).resolve().parent.parent
NAMES = ("sensor_stale", "dropout_recovery", "invalid_frame", "low_confidence")
FIELDS = ("leave_normal_ms", "safe_stop_ms", "zero_applied_ms", "back_normal_ms", "anchor_error_ms")
SPEC = {n: yaml.safe_load((ROOT / "scenarios" / f"{n}.yaml").read_text()) for n in NAMES}

label, *logs = sys.argv[1:]
rows = []
for lg in logs:
    text = (gzip.open if lg.endswith(".gz") else open)(lg, "rt", errors="replace").read()
    for cap in qnxcap.parse_console(text):
        name = cap["name"]
        if name not in NAMES: continue
        events, problems = qnxcap.verify_and_split(cap)
        states = [e for e in events if e["ev"] == "state_change"]
        row = {"case": name, "run": cap["run"], "log": Path(lg).name, "problems": "; ".join(problems)}
        if states and not problems:
            start = states[0]["t_ms"]
            sched = start + min(f["from"] for f in SPEC[name]["faults"])
            end = start + SPEC[name]["duration_ms"] - 20
            t0 = sched
            if name != "dropout_recovery":
                first = next((e["t_ms"] for e in events if e["ev"] == "risk_rejected" and e["t_ms"] >= sched - 50), None)
                if first is None: row["problems"] = "no risk_rejected near the scripted time"
                else: t0, row["anchor_error_ms"] = first, first - sched
            before = [e for e in states if e["t_ms"] < t0 - (15 if name == "dropout_recovery" else 0)]
            if not row["problems"] and (not before or before[-1]["v0"] != 0): row["problems"] = "not NORMAL when the fault began"
            if not row["problems"]:
                win = [e for e in events if t0 - (15 if name == "dropout_recovery" else 0) <= e["t_ms"] < end]
                sc = [e for e in win if e["ev"] == "state_change"]
                left = next((e["t_ms"] for e in sc if e["v0"] != 0), None)
                pick = lambda seq: next((e["t_ms"] - t0 for e in seq), "")
                row.update(leave_normal_ms="" if left is None else left - t0, safe_stop_ms=pick(e for e in sc if e["v0"] == 2),
                           zero_applied_ms=pick(e for e in win if e["ev"] == "actuator_applied" and e["v0"] == 0),
                           back_normal_ms=pick(e for e in sc if left is not None and e["v0"] == 0 and e["t_ms"] > left))
        rows.append(row)
if not rows: sys.exit("no sensor-scenario captures in those logs")

out = ROOT / "docs" / "results" / "repeats"
with open(out / f"sensor_{label}.csv", "w", newline="") as f:
    w = csv.DictWriter(f, ["case", "run", "log", *FIELDS, "problems"], lineterminator="\n"); w.writeheader(); w.writerows(rows)
lines = [f"# QNX sensor-fault reaction times, set '{label}'. ms after the scripted fault onset, target clock ({os.environ.get('EDGERT_TARGET_DESC', 'virtual machine')}). source: sensor_{label}.csv",
         "# logs: " + ", ".join(dict.fromkeys(r["log"] for r in rows))]
for name in NAMES:
    all_rs = [r for r in rows if r["case"] == name]
    if not all_rs: continue
    rs = [r for r in all_rs if not r["problems"]]
    parts = [f"{name}: n={len(rs)} of {len(all_rs)} captures"]
    for k in FIELDS:
        v = [r[k] for r in rs if r.get(k, "") != ""]
        if v: parts.append(f"{k} n={len(v)} min={min(v)} median={statistics.median(v):g} max={max(v)}")
        elif k != "anchor_error_ms": parts.append(f"{k} none")
    for r in all_rs:
        if r["problems"]: parts.append(f"excluded run {r['run']}: {r['problems']}")
    lines.append(" | ".join(parts))
(out / f"sensor_{label}_summary.txt").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
