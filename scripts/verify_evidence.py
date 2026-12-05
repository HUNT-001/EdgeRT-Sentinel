#!/usr/bin/env python3
"""Check every citation in docs/results/evidence.json against the file it names. Exit 1 on any failure.
Sources that are not in git (edgert.evidence.UNVERSIONED) are listed as NOT VERIFIED when absent.
Usage: PYTHONPATH=host python3 scripts/verify_evidence.py"""
import sys
from pathlib import Path

from edgert import evidence as ev

ROOT = Path(__file__).resolve().parent.parent
doc = ev.evidence_doc(ROOT, ROOT / "docs/results/evidence.json")
failed, skipped = ev.failures(doc)
for s in skipped:
    print("NOT VERIFIED (source not in git) " + s)
for f in failed:
    print("FAIL " + f)
print(f"evidence: {doc.get('tally', {}).get('verified', 0)} verified, {len(skipped)} not verified, {len(failed)} failed")
sys.exit(1 if failed else 0)
