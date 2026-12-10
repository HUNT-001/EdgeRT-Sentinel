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
        cur = None
        for line in Path(lg).read_text(errors="replace").replace("\r", "").split("\n"):
            m = re.match(r".*@@EDGERT-CAPTURE-BEGIN name=(esp32_\w+)", line)
            if m: cur = {"case": m.group(1), "lines": []}
            elif cur is not None:
                if line.startswith("@@EDGERT-CAPTURE-END"): yield cur; cur = None
                else: cur["lines"].append(line)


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
lines = [f"# External deadman runs {stamp}: {head}.{note} source: esp32_{stamp}.csv"]
for case in dict.fromkeys(r["case"] for r in rows):
    rs = [r for r in rows if r["case"] == case]
    parts = [f"{case}: n={len(rs)} armed={sum(r['armed'] for r in rs)}"]
    for k in [k for k in fields if k not in ("case", "armed", "sim")]:
        v = [r[k] for r in rs if k in r]
        if v: parts.append(f"{k} n={len(v)} min={min(v):g} median={st.median(v):g} max={max(v):g}")
    lines.append(" | ".join(parts))
(out / f"esp32_{stamp}_summary.txt").write_text("\n".join(lines) + "\n")
with gzip.open(out / f"esp32_{stamp}_console.log.gz", "wt") as g:
    for lg in logs: g.write(Path(lg).read_text(errors="replace"))
print("\n".join(lines)); print("written to", out)
