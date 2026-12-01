#!/usr/bin/env python3
"""Import QNX console captures: PYTHONPATH=host python3 scripts/import_qnx_capture.py console.log [--force]
Writes docs/results/recordings/qnx_<name>_<run>.jsonl + .meta.json and docs/results/runtime/qnx_<name>_<run>_stack.txt."""
import sys
from pathlib import Path
from edgert import qnxcap

args = [a for a in sys.argv[1:] if not a.startswith("--")]
if not args:
    sys.exit(__doc__)
caps = qnxcap.parse_console(Path(args[0]).read_text(errors="replace"))
if not caps:
    sys.exit("no @@EDGERT-CAPTURE blocks found in the console log")
root = Path(__file__).resolve().parent.parent
bad = 0
for c in caps:
    r = qnxcap.write_capture(c, root, force="--force" in sys.argv)
    print(c["name"], "->", r.get("written") or "REFUSED", ("events=%s" % r.get("events")) if "events" in r else "")
    for p in r["problems"]:
        print("  problem:", p); bad += 1
sys.exit(1 if bad else 0)
