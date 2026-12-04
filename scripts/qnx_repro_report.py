#!/usr/bin/env python3
"""Record kernel-shutdown reproduction attempts (qnx_autorun.py repro:...). Usage: qnx_repro_report.py STAMP LABEL console.log [...]
Writes docs/results/repro/kstop_<stamp>_summary.txt (one line per attempt, plus the shutdown lines if the kernel died) and the raw console logs."""
import gzip, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
stamp, label, *logs = sys.argv[1:]
out = ROOT / "docs" / "results" / "repro"; out.mkdir(parents=True, exist_ok=True)
text = "\n".join(Path(f).read_text(errors="replace") for f in logs if not f.endswith("_failures.txt")).replace("\r", "")
lines = [f"# kernel-shutdown reproduction attempts {stamp} on {label}: qnx/repro/kstop.c, no EdgeRT code. source: kstop_{stamp}_console.log.gz"]
attempt = None
def close():
    if not attempt: return
    verdict = (f"completed {attempt['done']} iterations, no shutdown" if attempt["done"] else
               f"KERNEL SHUTDOWN after progress iter={attempt['iter']}" if attempt["shutdown"] else f"no completion (hang or lost console), last progress iter={attempt['iter']}")
    lines.append(f"{attempt['name']}: {verdict}")
    lines.extend("    " + s for s in attempt["shutdown"])
for ln in text.split("\n"):
    m = re.search(r"@@EDGERT-CAPTURE-BEGIN name=(repro_\w+)", ln)
    if m: close(); attempt = {"name": m.group(1), "iter": 0, "done": 0, "shutdown": []}; continue
    if not attempt: continue
    m = re.match(r"kstop: progress iter=(\d+)", ln)
    if m: attempt["iter"] = int(m.group(1))
    m = re.match(r"kstop: done .* iterations=(\d+)", ln)
    if m: attempt["done"] = int(m.group(1))
    if ln.startswith(("Shutdown[", "instruction[")) or "PID-TID=" in ln and attempt["shutdown"]: attempt["shutdown"].append(ln[:200])
    if "@@EDGERT-CAPTURE-END" in ln: close(); attempt = None
close()
(out / f"kstop_{stamp}_summary.txt").write_text("\n".join(lines) + "\n")
with gzip.open(out / f"kstop_{stamp}_console.log.gz", "wt") as g: g.write(text)
print("\n".join(lines))
