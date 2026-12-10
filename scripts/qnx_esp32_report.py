#!/usr/bin/env python3
"""Report for the external-deadman runs (qnx_autorun.py esp32:<case>). Usage: qnx_esp32_report.py CONSOLE_LOG... STAMP
Every figure comes from the board's own report lines (esp_timer microseconds), copied into the guest log as "ESPRX t_ms=<guest> ESP ...".
inject_to_trip_ms mixes two clocks and says so: (guest time in the last accepted keepalive - guest time of the injection) + (board's silence
before it tripped). Output from the software stand-in (sim=1) is never written under docs/."""
import csv, gzip, re, statistics as st, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
*logs, stamp = sys.argv[1:]
KV = re.compile(r"(\w+)=(\S+)")


def captures():
    for lg in logs:
        cur = done = None
        for line in Path(lg).read_text(errors="replace").replace("\r", "").split("\n"):
            m = re.match(r".*@@EDGERT-CAPTURE-BEGIN name=(esp32_\w+)", line)
            if m:
                if done: yield done
                done, cur = None, {"case": m.group(1), "lines": [], "usb": []}
            elif cur is not None:
                if line.startswith("@@EDGERT-CAPTURE-END"): done, cur = cur, None
                else: cur["lines"].append(line)
            elif done is not None and line.startswith("USB "):   # board lines the host read over USB, added by qnx_autorun.py after the capture
                done["usb"].append(line)
        if done: yield done


HOG_CASES = ("load_equal", "cpu_hog")


def hog(c, row):
    """The load cases. Everything about the board comes from its USB output read on the host (c["usb"]); the Pi's own log gives the load's
    start and stop times and what the stack did. trip_after_load_start_ms mixes the two clocks, as inject_to_trip_ms does."""
    L, U = c["lines"], c["usb"]
    found = lambda rx: [m for x in L for m in [re.match(rx, x)] if m]
    starts = found(r"loadgen: start t_ms=(\d+) prio=(\d+) policy=(\w+) ")
    stops = found(r"loadgen: stopped mode=burn iterations=\d+ t_ms=(\d+) ran_ms=(\d+) reason=(\w+)")
    asked = found(r".*@@INFO hog=(\d+)x_loadgen_burn prio=(\d+) ")
    if asked: row["load_procs_asked"], row["load_prio_asked"] = int(asked[0].group(1)), int(asked[0].group(2))
    if starts:
        row.update(load_procs_started=len(starts), load_prio_read_back=min(int(m.group(2)) for m in starts),
                   load_fifo_procs=sum(m.group(3) == "FIFO" for m in starts))
    if stops:
        row.update(load_ran_ms=max(int(m.group(2)) for m in stops), load_stopped_by_own_timer=sum(m.group(3) == "timer" for m in stops))
    if not row["armed"]: return row
    mark = {m.group(2): int(m.group(1)) for m in found(r"MARK t_ms=(\d+) label=(\w+)")}
    start = min((int(m.group(1)) for m in starts), default=mark.get("load_start"))
    end = max((int(m.group(1)) for m in stops), default=mark.get("load_end"))
    down = mark.get("before_teardown")
    row["board_lines_over_usb"] = len(U)
    if start is None or down is None or not U: return row   # not measured
    ev = lambda kind: [dict(KV.findall(x)) for x in U if f" ESP {kind} " in x]
    trips = ev("trip")
    row["trips_before_load"] = sum(int(t["last_sender_ms"]) < start - 200 for t in trips)
    mine = [t for t in trips if start - 200 <= int(t["last_sender_ms"]) < down - 200]   # the teardown's own trip is not counted
    row["tripped"] = int(bool(mine))
    armed = [int(s["max_gap_us"]) for s in ev("status") if s.get("state") == "ARMED"]
    if armed: row["max_gap_us"] = max(armed)
    if mine:
        t = mine[0]; at = int(t["last_sender_ms"]) - start + int(t["gap_us"]) / 1000
        row.update(trip_gap_us=int(t["gap_us"]), trip_after_load_start_ms=round(at, 1))
        if end is not None: row["trip_while_loaded"] = int(start + at < end)
        row["button_after_trip"] = int(any(int(b["t_us"]) > int(t["t_us"]) for b in ev("button")))
        row["board_rearmed_after_trip"] = int(any(int(b["t_us"]) > int(t["t_us"]) for b in ev("armed")))
    before = lambda rx: [m for m in found(rx) if int(m.group(1)) < down]
    safety = before(r"SAFETYD trip t_ms=(\d+) gap_ms=(\d+) reason=(\d+)")
    row["safetyd_trips"] = len(safety)
    if safety: row.update(safetyd_trip_after_load_start_ms=int(safety[0].group(1)) - start, safetyd_trip_reason=int(safety[0].group(3)))
    row["supervisor_lost"] = len(before(r"ACT SUPERVISOR_LOST t_ms=(\d+)"))
    row["motion_faults"] = len(before(r"MOTION FAULT \w+ t_ms=(\d+)"))
    act = before(r"ACT t_ms=(\d+) applied=(-?\d+) src=\w+ reason=(\d+)")
    if act: row.update(actuator_applied_at_end=int(act[-1].group(2)), actuator_reason_at_end=int(act[-1].group(3)))
    drive = before(r"DRIVE t_ms=(\d+) output=(-?\d+) ")
    if drive: row["drive_output_at_end"] = int(drive[-1].group(2))
    motion = before(r"MOTION t_ms=(\d+) cycle=\d+ state=(\d+) reason=(\d+)")
    if motion: row.update(motion_state_at_end=int(motion[-1].group(2)), motion_reason_at_end=int(motion[-1].group(3)))
    loop = found(r"STATS proc=safetyd what=loop .*? max=(\d+) ")
    if loop: row["safetyd_loop_max_period_ms"] = round(int(loop[0].group(1)) / 1000)
    summ = found(r"MOTION summary cycles=\d+ misses=(\d+) late=(\d+) max_late_us=(\d+)")
    if summ: row.update(motiond_deadline_misses=int(summ[0].group(1)), motiond_late_cycles=int(summ[0].group(2)), motiond_max_late_ms=round(int(summ[0].group(3)) / 1000))
    first_stop = min((int(m.group(1)) for m in stops), default=None)
    held = [m for m in drive if int(m.group(1)) <= start + 200]
    if held and first_stop is not None:   # what the software output did while every load process was running
        row["drive_output_held_in_load"] = int(held[-1].group(2))
        row["drive_output_changes_in_load"] = sum(start + 200 < int(m.group(1)) < first_stop - 5 for m in drive)
    if first_stop is not None:   # commands applied once the load let go, up to the teardown
        row["actuator_max_applied_after_load"] = max((int(m.group(2)) for m in act if int(m.group(1)) >= first_stop - 5), default=0)
    alive = next((x for x in L if x.startswith("ESP-ALIVE ")), None)
    if alive: row.update({f"alive_{k}": int(v) for k, v in KV.findall(alive)})
    return row


def esp(lines, kind):
    out = []
    for ln in lines:
        m = re.match(rf"ESPRX t_ms=(\d+) ESP {kind} (.*)", ln)
        if m: out.append({"rx_ms": int(m.group(1)), **dict(KV.findall(m.group(2)))})
    return out


def one(c):
    L = c["lines"]; case = c["case"][6:]
    row = {"case": case, "armed": int(any("ESP-ARMED-WAIT armed=1" in x for x in L)), "sim": int(any(" sim=1" in x for x in L))}
    load = next((m for x in L for m in [re.match(r".*@@INFO load=(\d+)x_loadgen_burn prio=(\d+)", x)] if m), None)
    if load:
        row["load_procs"] = int(load.group(1)); row["load_prio"] = int(load.group(2))
        alive = next((int(m.group(1)) for x in L for m in [re.match(r"ESP-LOAD alive_at_end=(\d+) ", x)] if m), None)
        if alive is not None: row["load_alive_at_end"] = alive
    if case in HOG_CASES: return hog(c, row)
    if not row["armed"]: return row
    trips, gaps, status = esp(L, "trip"), esp(L, "gap"), esp(L, "status")
    mark = {m.group(2): int(m.group(1)) for x in L for m in [re.match(r"MARK t_ms=(\d+) label=(\w+)", x)] if m}
    inj = next((int(m.group(1)) for x in L for m in [re.match(r"INJECT t_ms=(\d+) action=(?:stop|kill) ", x)] if m), None)
    if case == "healthy":
        end = mark.get("scenario_done")
        if end is not None:
            row["trips_during_run"] = sum(1 for t in trips if int(t["last_sender_ms"]) < end - 200)
            row["gaps_over_40ms"] = sum(1 for g in gaps if g["rx_ms"] < end)
        armed_status = [s for s in status if s.get("state") == "ARMED"]
        if armed_status: row["max_gap_us"] = int(armed_status[-1]["max_gap_us"])
        return row
    ref = inj if case not in ("guest_stop", "stack_stop") else mark.get("before_guest_stop", mark.get("before_stack_stop"))
    if case != "healthy" and ref is not None:   # a trip before the fault was injected is a false trip
        row["trips_before_inject"] = sum(1 for t in trips if int(t["last_sender_ms"]) < ref - 500)
    if case == "kill_drive":   # a boot line in the listener's output: the board was reset after the kill, so no trip can be read
        tail = L[next((i for i, x in enumerate(L) if x.startswith("--- esp reports after")), len(L)):]
        tail = tail[:next((i for i, x in enumerate(tail) if x.startswith("--- actuatord")), len(tail))]
        row["board_reset_after_kill"] = int(any(" ESP boot " in x for x in tail))
        if row["board_reset_after_kill"]: return row   # trip not measured (neither seen nor ruled out)
    if case in ("freeze_actuatord", "kill_drive") and inj is not None:
        t = next((t for t in trips if int(t["last_sender_ms"]) >= inj - 500), None)
        if t: gap, sender = int(t["gap_us"]), int(t["last_sender_ms"])
        else:   # drive_sim was killed: the trip is read from the periodic status that carries the last trip
            s = next((s for s in reversed(status) if s.get("state") == "LATCHED" and int(s.get("trip_sender_ms", 0)) >= inj - 500), None)
            if not s: row["tripped"] = 0; return row
            gap, sender = int(s["trip_gap_us"]), int(s["trip_sender_ms"])
        row.update(tripped=1, trip_gap_us=gap, last_keepalive_after_inject_ms=sender - inj, inject_to_trip_ms=round(sender - inj + gap / 1000, 1))
    stop_at = mark.get("before_guest_stop", mark.get("before_stack_stop"))
    if case in ("guest_stop", "stack_stop") and stop_at is not None:
        t = next((t for t in trips if int(t["last_sender_ms"]) >= stop_at - 100), None)
        row["tripped"] = int(t is not None)
        if case == "guest_stop": row["vm_paused_confirmed"] = int(any("VM status: paused" in x for x in L))
        if t:
            row["trip_gap_us"] = int(t["gap_us"])
            # the LED blinks blue again once the guest resumes; a BOOT press then re-arms by design, so judge the latch only up to that press
            press = min((int(b["t_us"]) for x in L for b in [dict(KV.findall(x))] if " ESP button " in x and int(b["t_us"]) > int(t["t_us"])), default=None)
            after = [s for s in status if int(s["t_us"]) > int(t["t_us"]) and (press is None or int(s["t_us"]) < press)]
            row["button_after_trip"] = int(press is not None)
            row["latched_until_next_press"] = int(any(int(s["ok"]) > int(t["last_seq"]) for s in after) and all(s.get("state") == "LATCHED" for s in after))
    return row


rows = [one(c) for c in captures()]
if not rows: sys.exit("no esp32 captures in the log")
sim = any(r["sim"] for r in rows)
out = (Path.home() / "esp32_rehearsal") if sim else (ROOT / "docs" / "results" / "esp32")
out.mkdir(parents=True, exist_ok=True)
fields = list(dict.fromkeys(k for r in rows for k in r))
with (out / f"esp32_{stamp}.csv").open("w", newline="") as f:
    w = csv.DictWriter(f, fields, lineterminator="\n"); w.writeheader(); w.writerows(rows)
import os
head = ("REHEARSAL with the software stand-in: NOT evidence about the board" if sim else
        "ESP32-S3 board (UART0 to the Pi mini UART /dev/ser1, GPIO14/15, no DTR/RTS lines); drive_sim and the rest of the stack on the Raspberry Pi 4 (4 GB), measured over Wi-Fi SSH"
        if os.environ.get("ESP_TARGET") == "pi4" else
        "ESP32-S3 board on a real serial line; drive_sim and the rest of the stack in a QNX virtual machine")
loads = sorted({(r.get("load_procs", 0), r.get("load_prio", 0)) for r in rows})
note = "" if loads == [(0, 0)] else " CPU load during the runs: " + "; ".join(f"{n} x 'loadgen burn' busy loop at SCHED_FIFO priority {p}" if n else "some runs with no load" for n, p in loads) + "."
hogs = list(dict.fromkeys((r["case"], r.get("load_procs_asked"), r.get("load_prio_asked")) for r in rows if r["case"] in HOG_CASES))
note += "".join(f" {c}: {n} x 'loadgen burn' SCHED_FIFO busy loop at priority {p}, started after the board was armed, stopped by its own timer; board figures read over the board's USB port." for c, n, p in hogs if n)
lines = [f"# External deadman runs {stamp}: {head}.{note} source: esp32_{stamp}.csv"]
for case in dict.fromkeys(r["case"] for r in rows):
    rs = [r for r in rows if r["case"] == case]
    parts = [f"{case}: n={len(rs)} armed={sum(r['armed'] for r in rs)}"]
    for k in [k for k in fields if k not in ("case", "armed", "sim")]:
        v = [r[k] for r in rs if k in r]
        if v: parts.append(f"{k} n={len(v)} min={min(v):g} median={st.median(v):g} max={max(v):g}")
    lines.append(" | ".join(parts))
for c in dict.fromkeys(r["case"] for r in rows if r["case"] in HOG_CASES):
    rs = [r for r in rows if r["case"] == c and "tripped" in r]
    reasons = [r.get("actuator_reason_at_end") for r in rs]
    lines.append(f"{c} counts: board tripped {sum(r['tripped'] for r in rs)} of {len(rs)} | non-zero actuator command applied after the load ended, then stopped by the end: "
                 f"{sum(r.get('actuator_max_applied_after_load', 0) > 0 and r.get('actuator_applied_at_end') == 0 for r in rs)} of {len(rs)} | actuator stop reason at the end: "
                 + ", ".join(f"{k}: {reasons.count(k)}" for k in sorted(set(reasons), key=str)) + " (0 none, 6 heartbeat lost, 9 supervisor lost)")
if hogs: lines += [
    "note priorities, all SCHED_FIFO (pidin on the Pi, 40 samples with the stack running, 2026-12-10; thread roles from the order the code creates them). launched with -> seen: "
    "safetyd 60 -> main thread = WATCHDOG LOOP 10, telemetry sender 20, actuatord call worker 60 | motiond 50 -> main thread = CONTROL LOOP 10, telemetry sender 20, receiver 30, call workers 45, 50, 50 | "
    "riskd 50 -> 50 | actuatord 55 -> main thread 10 or 50, helper 20 | telemetryd 20 -> 20 | drive_sim 58 -> 10 or 50 | sensor_replayd 30 -> 30",
    "note the highest stack thread is safetyd's at 60, so the equal-priority load (50) does not run above THAT thread. It does run above safetyd's watchdog loop and motiond's control loop, both seen at 10. "
    "The priorities given before these runs called the 60 thread the monitor: that was wrong",
    "note load_equal starts 2 s after the sensor replay starts, after the board is armed (cpu_hog: 3 s after). Why: 4 busy loops at 50 leave ssh (priority 10) no CPU, "
    "so the BOOT prompts could not reach the person and the board might never arm",
    "note cpu_hog occupies one of the 4 cores; it does not show what a priority-63 load on every core would do"]
(out / f"esp32_{stamp}_summary.txt").write_text("\n".join(lines) + "\n")
with gzip.open(out / f"esp32_{stamp}_console.log.gz", "wt") as g:
    for lg in logs: g.write(Path(lg).read_text(errors="replace"))
print("\n".join(lines)); print("written to", out)
