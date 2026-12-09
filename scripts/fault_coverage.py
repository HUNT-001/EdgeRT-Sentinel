#!/usr/bin/env python3
"""Inject every supported fault into the host stack, one at a time, and record what the runtime telemetry shows.
Output: docs/results/workbench/fault_coverage.json. Host processes only: these are logic observations, not QNX or timing results.
Usage: PYTHONPATH=host python3 scripts/fault_coverage.py [out.json]"""
import http.client, json, sys, threading, time, urllib.request
from pathlib import Path
from edgert import workbench as wb

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/results/workbench/fault_coverage.json")
srv = wb.serve(0); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
EV: list = []; stop = False

def sse():
    c = http.client.HTTPConnection("127.0.0.1", port); c.request("GET", "/api/stream"); r = c.getresponse(); buf = b""
    while not stop:
        ch = r.read1(65536)
        if not ch: break
        buf += ch
        while b"\n\n" in buf:
            m, buf = buf.split(b"\n\n", 1)
            for l in m.split(b"\n"):
                if l.startswith(b"data:"):
                    for e in json.loads(l[5:]):
                        if e.get("k") == "tele": EV.append(e)
threading.Thread(target=sse, daemon=True).start()

def cmd(**b):
    rq = urllib.request.Request(f"http://127.0.0.1:{port}/api/cmd", json.dumps(b).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(rq).read()

def state_of(e): return (e["v2"] >> 20) & 15
STATE = {0: "NORMAL", 1: "DEGRADED", 2: "SAFE STOP", 3: "REARM PENDING"}
def last(pred):
    for e in reversed(EV):
        if pred(e): return e

CASES = [
 ("sensor", "stale", "Stale sensor data", "sensor frames keep arriving with an old timestamp", "motiond marks its input unhealthy: DEGRADED, then SAFE STOP after repeated unhealthy cycles"),
 ("sensor", "dropout", "Sensor dropout", "frames stop arriving", "motiond marks its input unhealthy: DEGRADED, then SAFE STOP"),
 ("sensor", "invalid", "Invalid sensor frame", "frames fail validation", "motiond rejects the reading: DEGRADED, then SAFE STOP"),
 ("sensor", "lowconf", "Low-confidence reading", "frames carry low confidence", "motiond treats the reading as degraded input"),
] + [("svc", n, f"{a.capitalize()} {n}", f"{a} the {n} process", exp)
     for n, exps in [("motiond", ("safetyd sees the heartbeat stop (kill) or the counter freeze (freeze) and latches SAFE STOP through actuatord", "")),
                     ("safetyd", ("actuatord loses safetyd's supervision pulses and latches SAFE STOP itself (SUPERVISOR_LOST) after 100 ms", "")),
                     ("actuatord", ("commands go unanswered; motiond latches SAFE STOP (ACTUATOR_TIMEOUT) but the plant is no longer driven by the runtime", "")),
                     ("riskd", ("motiond receives no usable risk result: DEGRADED, then SAFE STOP", "")),
                     ("telemetryd", ("workbench loses telemetry; control and safety are unaffected on the runtime side", ""))]
     for a, exp in [("kill", exps[0]), ("freeze", exps[0])]]

# shown beside the host result: the QNX column of the same row comes from a scripted scenario, not from this held fault
NOTES = {"invalid": "this host run holds the fault on for the whole 6 s (the QNX column is a 100 ms burst: a different experiment)"}

def run(kind, key, title, how, expected):
    if kind == "svc": key, act = key, how.split()[0]
    wb.WB.stack.stop(); time.sleep(1); EV.clear(); wb.WB.stack.start()
    ok = False; t = time.time()
    while time.time() - t < 12:
        c = last(lambda e: e["ev"] == "control_cycle")
        if c and state_of(c) == 0 and time.time() - t > 4: ok = True; break
        time.sleep(.2)
    cmd(c="obstacle", dist=12000, speed=0); time.sleep(2)
    spd_before = (last(lambda e: e["ev"] == "actuator_applied") or {}).get("v0")
    t0 = wb.mono_ms(); n0 = len(EV)
    if kind == "sensor": cmd(c="fault", kind=key, on=True)
    else: cmd(c="svc", name=key, action=how.split()[0])
    time.sleep(6)
    ev = [e for e in EV[n0:] if e["t_ms"] >= t0]
    cyc = [e for e in ev if e["ev"] == "control_cycle"]
    det = next((e for e in cyc if state_of(e) != 0), None)
    wd = next((e for e in ev if e["ev"] == "watchdog_trip"), None)
    zero = next((e for e in ev if e["ev"] == "actuator_applied" and e["v0"] == 0), None)
    alive = bool([e for e in EV if e["t_ms"] > t0 + 5000])
    fin = None
    if cyc: fin = STATE.get(state_of(cyc[-1]))
    sc = [e for e in ev if e["ev"] == "state_change"]
    if sc: fin = STATE.get(sc[-1]["v0"], fin)
    obs = {"final_state": fin, "detect_ms": round(det["t_ms"] - t0) if det else None, "watchdog_trip_ms": round(wd["t_ms"] - t0) if wd else None,
           "zero_speed_applied_ms": round(zero["t_ms"] - t0) if zero else None, "speed_before_mm_s": spd_before, "telemetry_alive_after_6s": alive,
           "events_seen": len(ev)}
    # restore, then ask for an operator reset
    if kind == "sensor": cmd(c="fault", kind=key, on=False)
    else: cmd(c="svc", name=key, action="restart")
    time.sleep(3); n1 = len(EV); cmd(c="reset"); time.sleep(5)
    after = EV[n1:]; cyc2 = [e for e in after if e["ev"] == "control_cycle"]
    app2 = [e for e in after if e["ev"] == "actuator_applied"]
    obs["after_restore_and_reset"] = {"state": STATE.get(state_of(cyc2[-1])) if cyc2 else None, "speed_applied_again": any(e["v0"] > 0 for e in app2),
                                       "reset_events": [(e["src"], e["v0"]) for e in after if e["ev"] == "operator_reset"]}
    return {"fault": title, "how": how, "expected": expected, "observed": obs, "baseline_normal": ok, **({"note": NOTES[key]} if key in NOTES else {})}

res = []
for kind, key, title, how, exp in CASES:
    r = run(kind, key, title, how if kind == "sensor" else how, exp); res.append(r); print(title, r["observed"], flush=True)
stop = True; wb.WB.stack.stop()
OUT.parent.mkdir(parents=True, exist_ok=True)
json.dump({"date": time.strftime("%Y-%m-%d"), "environment": "Linux host processes with simulated plant. Not QNX, not hardware timing.",
           "method": "each fault injected alone from a fresh NORMAL state; 6 s observed; then fault removed or service restarted, then operator reset requested; all values from runtime telemetry",
           "cases": res}, open(OUT, "w"), indent=1)
