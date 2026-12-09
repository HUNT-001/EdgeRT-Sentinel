#!/usr/bin/env python3
"""Summarise imported QNX fault runs into the "qnx" section of docs/results/workbench/fault_coverage.json.
Reads docs/results/recordings/qnx_fault_<kill|freeze>_<service>_*.jsonl (+ its stack log for the INJECT line) and the sensor-fault
scenario captures qnx_sensor_stale_*, qnx_dropout_recovery_*, qnx_invalid_frame_*, qnx_low_confidence_*. Latest run per case wins. Nothing is inferred beyond the
telemetry: a case with no recording is simply absent (shown as not tested).
Usage: PYTHONPATH=host python3 scripts/qnx_fault_report.py [repo_root]"""
import glob, json, re, sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
REC, RUN = ROOT / "docs/results/recordings", ROOT / "docs/results/runtime"
OUT = ROOT / "docs/results/workbench/fault_coverage.json"
STATE = {0: "NORMAL", 1: "DEGRADED", 2: "SAFE STOP", 3: "REARM PENDING"}
REASON = {0: "none", 1: "sensor silent/stale", 2: "risk result stale", 3: "risk invalid", 5: "collision risk", 6: "heartbeat/watchdog", 7: "actuator timeout", 8: "command invalid", 9: "safetyd supervisor lost", 10: "restart, rearm pending"}
state_of = lambda e: (e["v2"] >> 20) & 15
# RISK_INVALID (3) covers a rejected frame and a low-confidence one; the scripted scenario says which
RISK_INVALID_CAUSE = {"invalid_frame": "risk invalid: rejected frame", "low_confidence": "low confidence"}


def latest(pattern):
    f = sorted(glob.glob(str(REC / pattern)))
    return Path(f[-1]) if f else None


def load(p):
    return [json.loads(l) for l in open(p) if l.strip()]


def svc_case(act, svc):
    rec = latest(f"qnx_fault_{act}_{svc}_*.jsonl")
    if not rec: return None
    log = RUN / (rec.stem + "_stack.txt")
    m = re.search(r"INJECT t_ms=(\d+) action=\w+ target=\w+ pid=\d+ rc=(\d+)", log.read_text()) if log.exists() else None
    if not m or m.group(2) != "0": return None
    t0 = int(m.group(1)); ev = load(rec); post = [e for e in ev if e["t_ms"] >= t0]
    cyc = [e for e in post if e["ev"] == "control_cycle"]
    det = next((e for e in cyc if state_of(e) != 0), None)
    wd = next((e for e in post if e["ev"] == "watchdog_trip"), None)
    zero = next((e for e in post if e["ev"] == "actuator_applied" and e["v0"] == 0), None)
    sup = next((e for e in post if e["ev"] == "supervisor_lost"), None)
    sc = [e for e in post if e["ev"] == "state_change"]
    fin = STATE.get(sc[-1]["v0"]) if sc else (STATE.get(state_of(cyc[-1])) if cyc else None)
    if sup and zero and fin: fin += " (actuatord latched itself: safetyd supervisor lost)"
    if wd and zero and not sc: fin = "SAFE STOP (latched by safetyd: watchdog trip, actuator forced to 0)"
    before = [e for e in ev if e["t_ms"] < t0 and e["ev"] == "actuator_applied"]
    drv = [(int(a), int(b), c) for a, b, c in re.findall(r"^DRIVE t_ms=(\d+) output=(-?\d+) src=(\w+)", log.read_text(), re.M)]
    dz = next((t for t, o, _ in drv if t0 <= t <= t0 + 3000 and o == 0), None)             # drive_sim (software model of a deadman) output first 0
    dd = next((t for t, o, src in drv if t0 <= t <= t0 + 3000 and o == 0 and src == "deadman"), None)
    obs = {"final_state": fin, "detect_ms": det["t_ms"] - t0 if det else None, "watchdog_trip_ms": wd["t_ms"] - t0 if wd else None,
           "supervisor_lost_ms": sup["t_ms"] - t0 if sup else None, "zero_speed_applied_ms": zero["t_ms"] - t0 if zero else None, "speed_before_mm_s": before[-1]["v0"] if before else None,
           "drive_zero_ms": dz - t0 if dz is not None else None, "drive_deadman_ms": dd - t0 if dd is not None else None,
           "events_after_5s": sum(1 for e in ev if e["t_ms"] > t0 + 5000), "events_after_fault": len(post)}
    return obs, rec, log


def describe(title, obs):
    p = []
    if obs["watchdog_trip_ms"] is not None: p.append(f"watchdog trip {obs['watchdog_trip_ms']} ms after the fault")
    if obs.get("supervisor_lost_ms") is not None: p.append(f"actuatord latched on supervisor loss {obs['supervisor_lost_ms']} ms after the fault")
    if obs["detect_ms"] is not None: p.append(f"controller left NORMAL after {obs['detect_ms']} ms")
    if obs["zero_speed_applied_ms"] is not None: p.append(f"zero speed applied after {obs['zero_speed_applied_ms']} ms")
    if obs.get("drive_zero_ms") is not None:
        p.append(f"drive_sim (software model of a deadman) output 0 after {obs['drive_zero_ms']} ms" + (" by deadman lapse, no actuatord command" if obs.get("drive_deadman_ms") is not None else ""))
    if not p: p.append("no trip, no state change and no zero-speed command within 6 s")
    if not obs["events_after_5s"]: p.append("no telemetry events after 5 s")
    return "; ".join(p) + f"; final state {obs['final_state'] or 'not visible in telemetry'} (single run, QNX under QEMU)"


def sensor_case(stem):
    rec = latest(f"qnx_{stem}_*.jsonl")
    if not rec: return None
    ev = load(rec); sc = [e for e in ev if e["ev"] == "state_change"]
    names = {**REASON, 3: RISK_INVALID_CAUSE.get(stem, REASON[3])}
    seq = " > ".join(f"{STATE.get(e['v0'], e['v0'])}({names.get(e['v1'], e['v1'])})" for e in sc)
    cyc = [e for e in ev if e["ev"] == "control_cycle"]
    obs = {"state_changes": [(e["t_ms"], STATE.get(e["v0"]), names.get(e["v1"], e["v1"])) for e in sc], "max_state_seen": max([state_of(e) for e in cyc] + [e["v0"] for e in sc] + [0])}
    lead = "QNX run: a 100 ms burst of invalid frames, not the held fault of the host run; " if stem == "invalid_frame" else ""
    return obs, rec, lead + f"state sequence: {seq or 'no state change'}; scenario run on QNX under QEMU (single run)"


j = json.loads(OUT.read_text()); qnx = {}
for act in ("kill", "freeze"):
    for svc in ("motiond", "safetyd", "actuatord", "riskd", "telemetryd"):
        r = svc_case(act, svc)
        if r:
            obs, rec, log = r; title = f"{act.capitalize()} {svc}"
            qnx[title] = {"text": describe(title, obs), "source": str(log.relative_to(ROOT)), "recording": str(rec.relative_to(ROOT)), "observed": obs}
for stem, title in (("sensor_stale", "Stale sensor data"), ("dropout_recovery", "Sensor dropout"), ("invalid_frame", "Invalid sensor frame"), ("low_confidence", "Low-confidence reading")):
    r = sensor_case(stem)
    if r:
        obs, rec, text = r
        qnx[title] = {"text": text, "source": str(rec.relative_to(ROOT)), "recording": str(rec.relative_to(ROOT)), "observed": obs}
old = j.get("qnx", {})
for k, v in old.items():  # keep older single-run notes only where no new run replaces them
    qnx.setdefault(k, v)
j["qnx"] = qnx
OUT.write_text(json.dumps(j, indent=1, ensure_ascii=False) + "\n")
print(f"{len(qnx)} cases with QNX observations:"); [print(" ", k, "->", v["text"]) for k, v in qnx.items()]
