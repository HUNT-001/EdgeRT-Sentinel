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
    if case in ("freeze_actuatord", "kill_drive") and inj is not None:
        t = next((t for t in trips if int(t["last_sender_ms"]) >= inj - 500), None)
        if t: gap, sender = int(t["gap_us"]), int(t["last_sender_ms"])
        else:   # drive_sim was killed: the trip is read from the periodic status that carries the last trip
            s = next((s for s in reversed(status) if s.get("state") == "LATCHED" and int(s.get("trip_sender_ms", 0)) >= inj - 500), None)
            if not s: row["tripped"] = 0; return row
            gap, sender = int(s["trip_gap_us"]), int(s["trip_sender_ms"])
        row.update(tripped=1, trip_gap_us=gap, last_keepalive_after_inject_ms=sender - inj, inject_to_trip_ms=round(sender - inj + gap / 1000, 1))
    if case == "guest_stop" and "before_guest_stop" in mark:
        t = next((t for t in trips if int(t["last_sender_ms"]) >= mark["before_guest_stop"] - 100), None)
        row["tripped"] = int(t is not None)
        row["vm_paused_confirmed"] = int(any("VM status: paused" in x for x in L))
        if t:
            row["trip_gap_us"] = int(t["gap_us"])
            after = [s for s in status if s["rx_ms"] > t["rx_ms"]]
            row["still_latched_after_resume"] = int(bool(after) and all(s.get("state") == "LATCHED" for s in after))
    return row


rows = [one(c) for c in captures()]
if not rows: sys.exit("no esp32 captures in the log")
sim = any(r["sim"] for r in rows)
out = (Path.home() / "esp32_rehearsal") if sim else (ROOT / "docs" / "results" / "esp32")
out.mkdir(parents=True, exist_ok=True)
fields = list(dict.fromkeys(k for r in rows for k in r))
with (out / f"esp32_{stamp}.csv").open("w", newline="") as f:
    w = csv.DictWriter(f, fields, lineterminator="\n"); w.writeheader(); w.writerows(rows)
head = ("REHEARSAL with the software stand-in: NOT evidence about the board" if sim else
        "ESP32-S3 board on a real serial line; drive_sim and the rest of the stack in a QNX virtual machine")
lines = [f"# External deadman runs {stamp}: {head}. source: esp32_{stamp}.csv"]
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
