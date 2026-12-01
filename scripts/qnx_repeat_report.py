#!/usr/bin/env python3
"""Summarise a repeated QNX fault run (qnx_autorun.py faults --repeat N) from its console log.
Writes docs/results/repeats/faults_<stamp>.csv (one row per run), faults_<stamp>_summary.txt (min/median/max per case and
metric) and faults_<stamp>_console.log.gz (the raw console log the numbers come from). Times are ms after the injection
(the INJECT line printed by faultinj; CLOCK_MONOTONIC on the target, QEMU, guest clock not verified).
Also merges the per-case statistics into the "qnx_repeats" key of docs/results/workbench/fault_coverage.json.
Usage: PYTHONPATH=host python3 scripts/qnx_repeat_report.py console.log [stamp]"""
import csv, gzip, json, re, shutil, statistics, sys
from pathlib import Path
from edgert import qnxcap

ROOT = Path(__file__).resolve().parent.parent
log = Path(sys.argv[1]); stamp = sys.argv[2] if len(sys.argv) > 2 else log.stem.replace("qnx_autorun_", "")
OUT = ROOT / "docs/results/repeats"; OUT.mkdir(parents=True, exist_ok=True)
STATE = {0: "NORMAL", 1: "DEGRADED", 2: "SAFE STOP"}
state_of = lambda e: (e["v2"] >> 20) & 15
METRICS = ("detect_ms", "watchdog_trip_ms", "supervisor_lost_ms", "zero_speed_ms", "drive_zero_ms", "drive_deadman_ms")
SENSOR = {"sensor_stale": "Stale sensor data", "dropout_recovery": "Sensor dropout", "invalid_frame": "Invalid sensor frame", "low_confidence": "Low-confidence reading"}


def one(cap):
    name = cap["name"]; events, problems = qnxcap.verify_and_split(cap)
    text = "\n".join(cap["stacklog"])
    row = {"case": name, "run": cap["run"], "problems": "; ".join(problems), "events": len(events)}
    m = re.search(r"INJECT t_ms=(\d+) action=\w+ target=\w+ pid=\d+ rc=(\d+)", text)
    if name.startswith("fault_"):
        if not m or m.group(2) != "0":
            row["problems"] = (row["problems"] + "; no successful INJECT line").strip("; "); return row
        t0 = int(m.group(1)); post = [e for e in events if e["t_ms"] >= t0]
        cyc = [e for e in post if e["ev"] == "control_cycle"]
        det = next((e for e in cyc if state_of(e) != 0), None)
        wd = next((e for e in post if e["ev"] == "watchdog_trip"), None)
        zero = next((e for e in post if e["ev"] == "actuator_applied" and e["v0"] == 0), None)
        sup = next((e for e in post if e["ev"] == "supervisor_lost"), None)
        sc = [e for e in post if e["ev"] == "state_change"]
        drv = [(int(a), int(b), c) for a, b, c in re.findall(r"^DRIVE t_ms=(\d+) output=(-?\d+) src=(\w+)", text, re.M)]
        dz = next((t for t, o, _ in drv if t >= t0 and o == 0), None)
        dd = next((t for t, o, src in drv if t >= t0 and o == 0 and src == "deadman"), None)
        row.update(inject_t_ms=t0, detect_ms=det["t_ms"] - t0 if det else "", watchdog_trip_ms=wd["t_ms"] - t0 if wd else "",
                   supervisor_lost_ms=sup["t_ms"] - t0 if sup else "", zero_speed_ms=zero["t_ms"] - t0 if zero else "",
                   drive_zero_ms=dz - t0 if dz is not None else "", drive_deadman_ms=dd - t0 if dd is not None else "",
                   final_state=STATE.get(sc[-1]["v0"]) if sc else (STATE.get(state_of(cyc[-1])) if cyc else ""))
    else:
        sc = [e for e in events if e["ev"] == "state_change"]
        row["state_sequence"] = ">".join(f"{STATE.get(e['v0'])}({e['v1']})" for e in sc)
        row["final_state"] = STATE.get(sc[-1]["v0"]) if sc else ""
    return row


caps = qnxcap.parse_console(log.read_text(errors="replace"))
rows = [one(c) for c in caps]
cols = ["case", "run", "inject_t_ms", *METRICS, "final_state", "state_sequence", "events", "problems"]
with open(OUT / f"faults_{stamp}.csv", "w", newline="") as f:
    w = csv.DictWriter(f, cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
with open(log, "rb") as src, gzip.open(OUT / f"faults_{stamp}_console.log.gz", "wb") as dst: shutil.copyfileobj(src, dst)

lines = [f"# QNX repeated fault run {stamp}: {len(rows)} captures. Times in ms after the injection; QEMU, guest clock. source: faults_{stamp}.csv"]
stats = {}
for case in dict.fromkeys(r["case"] for r in rows):
    rs = [r for r in rows if r["case"] == case]; bad = sum(1 for r in rs if r["problems"])
    d = {"n": len(rs), "runs_with_problems": bad}
    if case.startswith("fault_"):
        for k in METRICS:
            v = sorted(int(r[k]) for r in rs if r.get(k, "") != "")
            if v: d[k] = {"n": len(v), "min": v[0], "median": statistics.median(v), "max": v[-1]}
    d["final_states"] = {s: sum(1 for r in rs if r.get("final_state") == s) for s in sorted({r.get("final_state", "") for r in rs})}
    if not case.startswith("fault_"):
        d["distinct_state_sequences"] = len({r.get("state_sequence") for r in rs})
    stats[case] = d
    parts = [f"{case}: n={d['n']}"]
    for k in METRICS:
        if k in d: parts.append(f"{k} n={d[k]['n']} min={d[k]['min']} median={d[k]['median']:g} max={d[k]['max']}")
    parts.append("final=" + ",".join(f"{s or 'none'}:{n}" for s, n in d["final_states"].items()))
    if "distinct_state_sequences" in d: parts.append(f"distinct_state_sequences={d['distinct_state_sequences']}")
    if bad: parts.append(f"runs_with_import_problems={bad}")
    lines.append(" | ".join(parts))
(OUT / f"faults_{stamp}_summary.txt").write_text("\n".join(lines) + "\n")
fc = ROOT / "docs/results/workbench/fault_coverage.json"
if fc.exists():
    j = json.loads(fc.read_text()); j["qnx_repeats"] = {"stamp": stamp, "source": f"docs/results/repeats/faults_{stamp}_summary.txt", "cases": stats}
    fc.write_text(json.dumps(j, indent=1))
print("\n".join(lines))
