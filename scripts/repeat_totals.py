#!/usr/bin/env python3
"""Totals over docs/results/repeats/faults_*_summary.txt: captures, jobs lost and unexplained trips per platform.

Basis: the first line of each summary ("N complete captures, M jobs lost", platform) and its "unexpected safety trips:
X of Y" line. A header that names no (tcg)/(kvm) is a TCG run: KVM was first used on 2026-12-04. Excludes soaks, sensor
sets, ESP32 runs and standalone reproducers. Kernel shutdowns are not in the summaries; they are counted in
docs/safety_policy.md. Usage: repeat_totals.py [--write]  (writes docs/results/repeats/faults_totals.txt)
"""
import glob, os, re, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rep = os.path.join(ROOT, "docs/results/repeats")
cap = {}; trips = {}; lost = {}; sets = {}; outage = {}
for f in sorted(glob.glob(os.path.join(rep, "faults_*_summary.txt"))):
    txt = open(f).read(); head = txt.split("\n")[0]
    n = int(re.search(r"(\d+) complete captures", head).group(1)); l = int(re.search(r"(\d+) jobs lost", head).group(1))
    t = re.search(r"unexpected safety trips: (\d+) of (\d+) captures", txt)
    assert t and int(t.group(2)) == n, f
    p = "Raspberry Pi 4" if "Raspberry" in head else ("QEMU KVM" if "(kvm)" in head else "QEMU TCG")
    if "lost to a power outage" in head: outage[p] = outage.get(p, 0) + l; l = 0   # site power cut: not a hang or kernel shutdown
    for d, v in ((cap, n), (trips, int(t.group(1))), (lost, l), (sets, 1)): d[p] = d.get(p, 0) + v
order = ["QEMU TCG", "QEMU KVM", "Raspberry Pi 4"]
out = ["# Totals over faults_*_summary.txt headers and 'unexpected safety trips' lines (scripts/repeat_totals.py).",
       "# Excludes soaks, sensor sets, ESP32 runs and standalone reproducers. Platform: header; no (tcg)/(kvm) tag = TCG (KVM first used 2026-12-04)."]
for p in order: out.append(f"{p}: {sets[p]} sets, {cap[p]} captures, {trips[p]} unexplained trips, {lost[p]} jobs lost" + (f", {outage[p]} lost to a power outage" if outage.get(p) else ""))
out.append(f"TOTAL: {sum(sets.values())} sets, {sum(cap.values()):,} captures, {sum(trips.values())} unexplained trips, {sum(lost.values())} jobs lost" + (f", {sum(outage.values())} lost to a power outage" if outage else ""))
s = "\n".join(out) + "\n"; print(s, end="")
if "--write" in sys.argv: open(os.path.join(rep, "faults_totals.txt"), "w").write(s)
