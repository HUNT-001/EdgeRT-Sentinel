#!/usr/bin/env python3
"""Summarise a repeated QNX fault run (qnx_autorun.py faults --repeat N) from its console log.
Writes docs/results/repeats/faults_<stamp>.csv (one row per run), faults_<stamp>_summary.txt (min/median/max per case and
metric) and faults_<stamp>_console.log.gz (the raw console log the numbers come from). Times are ms after the injection
(the INJECT line printed by faultinj; CLOCK_MONOTONIC on the target, QEMU, guest clock not verified).
Also merges the per-case statistics into the "qnx_repeats" key of docs/results/workbench/fault_coverage.json.
Usage: PYTHONPATH=host python3 scripts/qnx_repeat_report.py console.log [console2.log ...] [stamp]
Several console logs (e.g. a run that was interrupted and resumed in a second boot) are merged into one report; a capture that
has no END marker (interrupted run) is not counted."""
import csv, gzip, json, os, re, shutil, statistics, sys
from pathlib import Path
from edgert import qnxcap

ROOT = Path(__file__).resolve().parent.parent
args = sys.argv[1:]
allf = [Path(a) for a in args if Path(a).is_file()]
fails = [f for f in allf if f.name.endswith("_failures.txt")]
logs = [f for f in allf if f not in fails]
stamp = next((a for a in args if not Path(a).is_file()), logs[0].stem.replace("qnx_autorun_", ""))
# jobs that never produced a capture because the guest hung or its kernel shut down (autorun reboots and goes on)
failed = {}
for f in fails:
    for m in re.finditer(r"^job \d+/\d+ (\S+?): ", f.read_text(), re.M):
        k = m.group(1); k = k.replace("fault:", "fault_").replace(":", "_") if k.startswith("fault:") else k[4:].rsplit(".", 1)[0] if k.startswith("csv:") else k
        failed[k] = failed.get(k, 0) + 1
OUT = ROOT / "docs/results/repeats"; OUT.mkdir(parents=True, exist_ok=True)
STATE = {0: "NORMAL", 1: "DEGRADED", 2: "SAFE STOP", 3: "REARM PENDING"}
state_of = lambda e: (e["v2"] >> 20) & 15
RECOVERY = ("latch_ms", "restart_ms", "reset_request_ms", "reset_accepted_ms", "left_stop_ms", "moving_ms", "normal_ms", "rearm_ms", "normal_after_reset_ms", "reset_call_ms",
            "moved_before_reset", "max_applied_before_reset", "second_inject_ms")   # item 8/9: recovery timing (ms after the injection unless stated)
METRICS = ("detect_ms", "watchdog_trip_ms", "supervisor_lost_ms", "zero_speed_ms", "drive_zero_ms", "drive_deadman_ms") + RECOVERY
STAT = re.compile(r"^STATS proc=(\w+) what=(\w+) n=(\d+) period_us min=(\d+) mean=(\d+) max=(\d+) sd=(\d+) jitter_max=(\d+) exec_us mean=(\d+) max=(\d+)(?: median=(\d+) p99=(\d+))?", re.M)
STAT_FIELDS = ("n", "period_min_us", "period_mean_us", "period_max_us", "period_sd_us", "jitter_max_us", "exec_mean_us", "exec_max_us", "exec_median_us", "exec_p99_us")  # item 10; median/p99 added for the IPC tier
ACCEL = os.environ.get("EDGERT_ACCEL", "tcg")   # "kvm"/"tcg" from the QEMU command line, or the --target-label of an SSH target (qnx_autorun.py)
WHERE = f"QEMU ({ACCEL}), guest clock" if ACCEL in ("kvm", "tcg") else f"{os.environ.get('EDGERT_TARGET_DESC') or 'target over SSH, label ' + ACCEL}, target clock"
isfault = lambda n: n.startswith(("fault_", "recover_", "rearm_"))
EXTRA = ("misses", "late", "max_late_us", "max_exec_us", "tele_dropped", "tele_failed", "load_iterations")  # from the MOTION summary / loadgen line (only when the stack was stopped gracefully)
SENSOR = {"sensor_stale": "Stale sensor data", "dropout_recovery": "Sensor dropout", "invalid_frame": "Invalid sensor frame", "low_confidence": "Low-confidence reading"}


def unexpected(cap):
    """Safety trips that the injected fault does not explain (fail-safe direction, but they cost a run). Rules: scenario captures
    end by stopping safetyd before actuatord, which logs a SUPERVISOR_LOST with a gap of about 100-113 ms: only a gap > 150 ms counts there.
    Fault captures: SUPERVISOR_LOST is expected only for safetyd faults (after the injection) and is not evaluated for kill actuatord;
    a SAFETYD trip is expected only for motiond faults (after the injection)."""
    name = re.sub(r"_(burn|flood|burnhi)$", "", cap["name"])   # (_rearm/_norearm stay: they matter below)
    targets = set(re.findall(r"motiond|safetyd|actuatord|riskd|telemetryd", name)) | ({"motiond", "safetyd", "actuatord"} if name.startswith("rearm_") else set()) | ({"safetyd"} if name == "reset_refusal" else set()); text = "\n".join(cap["stacklog"]); out = []
    inj = re.search(r"INJECT t_ms=(\d+)", text); t0 = int(inj.group(1)) if inj else None
    sup = [(int(a), int(b)) for a, b in re.findall(r"ACT SUPERVISOR_LOST t_ms=(\d+) gap_ms=(\d+)", text)]
    trip = [(int(a), int(b)) for a, b in re.findall(r"SAFETYD trip t_ms=(\d+) gap_ms=(\d+)", text)]
    late = re.search(r"MOTION summary .* late=(\d+) max_late_us=(\d+)", text)
    sup = [(t, g) for t, g in sup if t0 is None or t - t0 < 5800]   # the script stops safetyd before actuatord at t0+6 s (graceful stop for the MOTION summary): shutdown noise, not a trip
    for t, g in sup:
        if t0 is None: bad = g > 150
        elif "safetyd" in targets: bad = t < t0
        else: bad = "actuatord" not in targets or t < t0   # a frozen-then-resumed actuatord/safetyd reports the whole freeze as a gap right after SIGCONT: that is the expected reaction, not a trip
        if bad: out.append(f"SUPERVISOR_LOST gap {g} ms at t_ms={t}" + (f" ({t - t0:+d} ms vs injection)" if t0 else ""))
    for t, g in trip:
        if t0 is None or not ("motiond" in targets or ("safetyd" in targets and (name.endswith("_rearm") or "freeze" in name))) or t < t0: out.append(f"SAFETYD trip gap {g} ms at t_ms={t}" + (f" ({t - t0:+d} ms vs injection)" if t0 else ""))
    if out and late: out.append(f"motiond late cycles {late.group(1)}, max lateness {int(late.group(2)) / 1000:.1f} ms")
    return out


def one(cap):
    name = cap["name"]; events, problems = qnxcap.verify_and_split(cap)
    text = "\n".join(cap["stacklog"])
    row = {"case": name, "run": cap["run"], "problems": "; ".join(problems), "events": len(events), "unexpected_trip": " | ".join(unexpected(cap))}
    m = re.search(r"INJECT t_ms=(\d+) action=\w+ target=\w+ pid=\d+ rc=(\d+)", text)
    for sm in STAT.finditer(text):   # per-process timing statistics (item 10), printed by each process at a graceful exit
        vals = [None if g is None else int(g) for g in sm.groups()[2:]]
        for fld, v in zip(STAT_FIELDS, vals):
            if v is None: continue
            if fld.startswith("exec") and sm.group(2) in ("drive_refresh", "heartbeat_rx", "supervisor_tx"): continue   # period-only series
            row[f"stat:{sm.group(1)}.{sm.group(2)}.{fld}"] = v
    ms = re.search(r"MOTION summary cycles=(\d+) misses=(\d+) late=(\d+) max_late_us=(\d+) max_exec_us=(\d+) .*tele_dropped=(\d+) tele_failed=(\d+)", text)
    if ms: row.update(cycles=int(ms.group(1)), misses=int(ms.group(2)), late=int(ms.group(3)), max_late_us=int(ms.group(4)), max_exec_us=int(ms.group(5)), tele_dropped=int(ms.group(6)), tele_failed=int(ms.group(7)))
    li = re.findall(r"loadgen: stopped mode=\w+ iterations=(\d+)", text)
    if li: row["load_iterations"] = sum(map(int, li))
    if isfault(name):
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
        dz = next((t for t, o, _ in drv if t0 <= t <= t0 + 3000 and o == 0), None)
        dd = next((t for t, o, src in drv if t0 <= t <= t0 + 3000 and o == 0 and src == "deadman"), None)
        row.update(inject_t_ms=t0, detect_ms=det["t_ms"] - t0 if det else "", watchdog_trip_ms=wd["t_ms"] - t0 if wd else "",
                   supervisor_lost_ms=sup["t_ms"] - t0 if sup else "", zero_speed_ms=zero["t_ms"] - t0 if zero else "",
                   drive_zero_ms=dz - t0 if dz is not None else "", drive_deadman_ms=dd - t0 if dd is not None else "",
                   final_state=STATE.get(sc[-1]["v0"]) if sc else (STATE.get(state_of(cyc[-1])) if cyc else ""))
        inj_all = [int(x) for x in re.findall(r"INJECT t_ms=(\d+) action=\w+ target=\w+ pid=\d+ rc=0", text)]
        if name.startswith("fault_combo_") and len(inj_all) >= 2: row["second_inject_ms"] = inj_all[1] - inj_all[0]   # two injections: t0 is the first one
        if name.startswith(("recover_", "rearm_")):
            mk = {l: int(t) for t, l in re.findall(r"^MARK t_ms=(\d+) label=(\w+)", text, re.M)}
            rr = mk.get("reset_request"); rs = next((k for k in mk if k.startswith("restart")), None); lat = next((e for e in sc if e["v0"] in (2, 3)), None)
            acc = next((int(t) for t, r in re.findall(r"^SAFETYD reset t_ms=(\d+) result=(\d+)", text, re.M) if rr and int(t) >= rr and r == "0"), None)
            row["latch_ms"] = lat["t_ms"] - t0 if lat else ""
            row["restart_ms"] = mk[rs] - t0 if rs else ""
            if rr is not None:
                app = [e for e in events if e["ev"] == "actuator_applied"]
                lo = max(mk[rs] if rs else 0, lat["t_ms"] if lat else t0)   # after the latch (and after a restart): motion before this is the pre-stop ramp-down
                pre = [e["v0"] for e in app if lo <= e["t_ms"] < rr]
                row["max_applied_before_reset"] = max(pre) if pre else 0; row["moved_before_reset"] = 1 if pre and max(pre) > 0 else 0
                mv = next((e for e in app if e["t_ms"] >= rr and e["v0"] > 0), None); ls = next((e for e in sc if e["t_ms"] >= rr and e["v0"] == 1), None)
                nm = next((e for e in sc if e["t_ms"] >= rr and e["v0"] == 0), None)
                row.update(reset_request_ms=rr - t0, reset_accepted_ms=acc - t0 if acc is not None else "", left_stop_ms=ls["t_ms"] - t0 if ls else "",
                           moving_ms=mv["t_ms"] - t0 if mv else "", normal_ms=nm["t_ms"] - t0 if nm else "",
                           rearm_ms=mv["t_ms"] - rr if mv else "", normal_after_reset_ms=nm["t_ms"] - rr if nm else "",
                           reset_call_ms=mk["reset_returned"] - rr if "reset_returned" in mk else "")
    else:
        sc = [e for e in events if e["ev"] == "state_change"]
        row["state_sequence"] = ">".join(f"{STATE.get(e['v0'])}({e['v1']})" for e in sc)
        row["final_state"] = STATE.get(sc[-1]["v0"]) if sc else ""
    return row


caps = [c for lg in logs for c in qnxcap.parse_console(lg.read_text(errors="replace"))]
rows = [one(c) for c in caps]
cols = ["case", "run", "inject_t_ms", *METRICS, "cycles", *EXTRA, "final_state", "state_sequence", "events", "problems", "unexpected_trip"] + sorted({k for r in rows for k in r if k.startswith("stat:")})
with open(OUT / f"faults_{stamp}.csv", "w", newline="") as f:
    w = csv.DictWriter(f, cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
with gzip.open(OUT / f"faults_{stamp}_console.log.gz", "wb") as dst:
    for lg in logs:
        with open(lg, "rb") as src: shutil.copyfileobj(src, dst)

lines = [f"# QNX repeated fault run {stamp}: {len(rows)} complete captures, {sum(failed.values())} jobs lost to a guest hang or kernel shutdown. Times in ms after the injection; {WHERE}. source: faults_{stamp}.csv"]
if os.environ.get("EDGERT_RUN_NOTE"): lines.append("# note: " + os.environ["EDGERT_RUN_NOTE"])
stats = {}
for case in dict.fromkeys(r["case"] for r in rows):
    rs = [r for r in rows if r["case"] == case]; bad = sum(1 for r in rs if r["problems"])
    d = {"n": len(rs), "runs_with_problems": bad, "guest_failures": failed.get(case, 0), "unexpected_trips": sum(1 for r in rs if r.get("unexpected_trip"))}
    if isfault(case):
        for k in METRICS:
            v = sorted(int(r[k]) for r in rs if r.get(k, "") != "")
            if v: d[k] = {"n": len(v), "min": v[0], "median": statistics.median(v), "max": v[-1]}
    for k in EXTRA:
        v = sorted(int(r[k]) for r in rs if r.get(k, "") != "")
        if v: d[k] = {"n": len(v), "min": v[0], "median": statistics.median(v), "max": v[-1]}
    tk = sorted({k for r in rs for k in r if k.startswith("stat:")})
    if tk: d["timing"] = {k[5:]: {"n": len(v), "min": v[0], "median": statistics.median(v), "max": v[-1]} for k in tk for v in [sorted(int(r[k]) for r in rs if r.get(k, "") != "")]}
    d["final_states"] = {s: sum(1 for r in rs if r.get("final_state") == s) for s in sorted({r.get("final_state", "") for r in rs})}
    if not isfault(case):
        d["distinct_state_sequences"] = len({r.get("state_sequence") for r in rs})
    stats[case] = d
    parts = [f"{case}: n={d['n']}"]
    for k in METRICS:
        if k in d: parts.append(f"{k} n={d[k]['n']} min={d[k]['min']} median={d[k]['median']:g} max={d[k]['max']}")
    for k in EXTRA:
        if k in d: parts.append(f"{k} n={d[k]['n']} min={d[k]['min']} median={d[k]['median']:g} max={d[k]['max']}")
    parts.append("final=" + ",".join(f"{s or 'none'}:{n}" for s, n in d["final_states"].items()))
    if "distinct_state_sequences" in d: parts.append(f"distinct_state_sequences={d['distinct_state_sequences']}")
    if d["unexpected_trips"]: parts.append(f"unexpected_safety_trips={d['unexpected_trips']}")
    if bad: parts.append(f"runs_with_import_problems={bad}")
    if failed.get(case): parts.append(f"guest_failures={failed[case]} (job hung or kernel shut down, no capture)")
    stops = [r.get("state_sequence", "") for r in rs if r.get("final_state") == "SAFE STOP"]
    # the final stop of this scenario is not caused by the invalid frames: say so only if every stopped run recovered first
    if case == "invalid_frame" and stops and all(q.endswith("NORMAL(0)>DEGRADED(1)>SAFE STOP(1)") for q in stops):
        parts.append("final_reason=SENSOR_STALE after replay ends")
    lines.append(" | ".join(parts))
    for k, v in d.get("timing", {}).items(): lines.append(f"  timing {case} {k}: n={v['n']} min={v['min']} median={v['median']:g} max={v['max']}")
for f in fails: shutil.copyfile(f, OUT / f"faults_{stamp}_failures.txt") if len(fails) == 1 else None
ux = [r for r in rows if r.get("unexpected_trip")]
lines.append(f"unexpected safety trips: {len(ux)} of {len(rows)} captures (fail-safe direction; the injected fault does not explain them)")
for r in ux: lines.append(f"  {r['case']} run {r['run']}: {r['unexpected_trip']}")
(OUT / f"faults_{stamp}_summary.txt").write_text("\n".join(lines) + "\n")
fc = ROOT / "docs/results/workbench/fault_coverage.json"
if fc.exists():
    j = json.loads(fc.read_text())
    group = lambda c: ("qnx_reset" if c == "reset_refusal" else "qnx_timing" if c in ("approach_rt", "soak_ram") else "qnx_stress_hiprio" if c.endswith("_burnhi") else "qnx_stress" if c.endswith(("_burn", "_flood")) else "qnx_rearm" if c.endswith(("_rearm", "_norearm")) or c.startswith("rearm_") else "qnx_recovery" if c.startswith("recover_")
                       else "qnx_concurrent" if c.startswith("fault_combo_") else "qnx_repeats")
    for g0 in dict.fromkeys(group(c) for c in stats):
        g = g0 + ("" if ACCEL == "tcg" else f"_{ACCEL}")
        old = j.get(g, {}) if g0 == "qnx_rearm" else {}   # item 9 is run twice (without and with --rearm): the two batches share one key
        srcs = old.get("sources", []) if old.get("stamp") != stamp else old.get("sources", [])
        src = f"docs/results/repeats/faults_{stamp}_summary.txt"
        j[g] = {"accel": ACCEL, "stamp": stamp, "source": src, "sources": srcs + ([src] if src not in srcs else []) if g0 == "qnx_rearm" else [src],
                "cases": {**old.get("cases", {}), **{c: v for c, v in stats.items() if group(c) == g0}}}
    fc.write_text(json.dumps(j, indent=1))
print("\n".join(lines))
