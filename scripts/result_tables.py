#!/usr/bin/env python3
"""Render the fixed-build result tables in the docs from docs/results/evidence.json.

Blocks between <!-- gen:NAME --> and <!-- /gen --> are replaced. --add-evidence first adds the drive-output-0 and
detection entries that the tables need, read from the fault summaries (existing entries are not changed).
"""
import json, os, re, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EV = os.path.join(ROOT, "docs/results/evidence.json")
KVM = "docs/results/repeats/faults_20261211-044646_summary.txt"
PI = "docs/results/repeats/faults_20261214-184845_summary.txt"
B1, B2, B3 = (f"docs/results/esp32/esp32_20261214-{t}_summary.txt" for t in ("222237", "224002", "225646"))
SVC = ("motiond", "safetyd", "actuatord", "riskd", "telemetryd")
CAUGHT = {"motiond": "`safetyd` watchdog", "safetyd": "`actuatord` supervision", "actuatord": "`motiond`; `drive_sim` deadman",
          "riskd": "`motiond`", "telemetryd": "nothing needed"}
DET = {"motiond": "watchdog_trip_ms", "safetyd": "supervisor_lost_ms", "actuatord": "detect_ms", "riskd": "detect_ms"}
OLD = "measured before the priority fix (builds older than 9cd0c37)"
NOTE = ("Times are ms after the injection, min / median / max, kill ; freeze. **Detected:** for `actuatord` and `riskd` "
        "faults, the first telemetry sample showing a non-NORMAL state, sampled every 100 ms, so it can read up to "
        "100 ms late; for `safetyd` faults, `actuatord`'s `SUPERVISOR_LOST` time; for `motiond` faults, `safetyd`'s "
        "watchdog trip.")


def metric(path, case, name):
    """(n, min, median, max) of one metric on a case line of a fault summary, plus the match string."""
    for line in open(os.path.join(ROOT, path)):
        if line.startswith(f"fault_{case}:"):
            m = re.search(rf"\| {name} n=(\d+) min=([\d.]+) median=([\d.]+) max=([\d.]+)", line)
            return (m.group(1), " / ".join(m.group(2, 3, 4)), line[:m.end()].rstrip()) if m else None
    raise SystemExit(f"no case {case} in {path}")


def wanted():
    for path, sec, plat in ((KVM, "A", "QEMU/KVM, n = 30"), (PI, "H", "Pi 4, n = 10")):
        for s in SVC[:4]:
            for a in ("kill", "freeze"):
                for col, name in (("drive", "drive_zero_ms"), ("detected", DET[s])):
                    yield sec, f"Table: {plat}, {a} {s}, {col}", path, metric(path, f"{a}_{s}", name)


def add_evidence():
    d = json.load(open(EV))
    have = {m["label"] for s in d["sections"] for m in s["metrics"]}
    for sec, label, path, (n, val, match) in wanted():
        if label not in have:
            metrics = next(s for s in d["sections"] if s["id"] == sec)["metrics"]
            extra = {}
            if sec == "H":   # hardware entries name the board and connection: copy them from an entry of the same run
                ref = next(m for m in metrics if m["source"] == path and "board" in m)
                extra = {k: ref[k] for k in ("board", "connection", "load", "prov") if k in ref}
            metrics.append({"label": label, "value": val, "unit": "ms", "source": path, "match": match,
                            "run": f"n = {n}; fixed build 9cd0c37; scripts/result_tables.py", "date": "2026-12-15", **extra})
    open(EV, "w").write(json.dumps(d, indent=1) + "\n")


def load():
    return [m for s in json.load(open(EV))["sections"] for m in s["metrics"]]


def get(ms, source, label_re):
    hit = [m for m in ms if m["source"] == source and re.search(label_re, m["label"])]
    if len(hit) != 1:
        raise SystemExit(f"{len(hit)} entries for {label_re!r} in {source}")
    return hit[0]["value"]


def cell(ms, path, plat, s, col):
    if s == "telemetryd":
        return "none"
    return " ; ".join(get(ms, path, rf"^Table: {plat}, {a} {s}, {col}$") for a in ("kill", "freeze"))


def table(ms, detected=True, plats="both"):
    cols = [("Time to drive output 0, VM (n = 30)", KVM, "QEMU/KVM, n = 30", "drive"),
            ("Time to drive output 0, Pi 4 (n = 10)", PI, r"Pi 4, n = 10", "drive")]
    if detected:
        cols += [("Detected, VM", KVM, "QEMU/KVM, n = 30", "detected"), ("Detected, Pi 4", PI, "Pi 4, n = 10", "detected")]
    if plats != "both":
        cols = [c for c in cols if c[1] == plats]
    out = ["| Fault (kill ; freeze) | Caught by | " + " | ".join(c[0] for c in cols) + " |", "|---" * (len(cols) + 2) + "|"]
    for s in SVC:
        out.append(f"| {s} | {CAUGHT[s]} | " + " | ".join(cell(ms, p, pl, s, col) for _, p, pl, col in cols) + " |")
    return "\n".join(out)


def esp32(ms):
    rows = []
    def row(batch, case, label, src, unit=""):
        rows.append(f"| {batch} | {case} | {get(ms, src, label)}{unit} |")
    for b, src, tag, cpu in (("1: no load", B1, "Pi UART, ", ""), ("2: 4 loops at priority 5", B2, "under CPU load, ", "")):
        p = "^ESP32 on the Pi UART" + (r", " if not src == B2 else r" under CPU load, ")
        row(b, "healthy: false trips", p + "healthy: false trips", src)
        row(b, "`actuatord` frozen: injection to board trip", p + "actuatord frozen", src, " ms")
        row(b, "`drive_sim` killed: injection to board trip", p + "drive_sim killed: injection", src, " ms")
        row(b, "all processes stopped (SIGSTOP): board silence at trip", p + "whole stack stopped", src, " µs")
        row(b, "all processes stopped: board stayed latched", p + "(whole stack stopped.*latched|stack_stop: board stayed latched)", src)
    for pr in ("50", "56"):
        b = f"3: 4 loops at priority {pr}"
        row(b, "`safetyd` trip after load start", rf"priority {pr}: safetyd trip", B3, " ms")
        row(b, "`actuatord` applies 0 after load start", rf"priority {pr}: actuatord applies 0", B3, " ms")
        row(b, "largest keepalive gap at the board (timeout 100 ms)", rf"priority {pr}: largest keepalive gap", B3, " µs")
    return "\n".join(["| Batch | Case | Result (min / median / max where three figures) |", "|---|---|---|"] + rows)


FILES = ("docs/writeup.md", "docs/demo_script.md", "docs/fmea.md", "docs/safety_policy.md")


def render():
    ms = load()
    blocks = {"faults": NOTE + "\n\n" + table(ms), "demo": table(ms, detected=False), "esp32": esp32(ms)}
    for f in FILES:
        p = os.path.join(ROOT, f); s = open(p).read()
        for name, body in blocks.items():
            s = re.sub(rf"(<!-- gen:{name} -->\n).*?(<!-- /gen -->)", lambda m: m.group(1) + body + "\n" + m.group(2), s, flags=re.S)
        open(p, "w").write(s)


if __name__ == "__main__":
    if "--add-evidence" in sys.argv:
        add_evidence()
    render()
