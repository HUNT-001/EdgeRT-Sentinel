# Work plan: Tier A, B, C (in this order)

Loop for every item: edit -> unit/host tests -> `bash scripts/qnx_autorun.sh --build <jobs>` (real QNX under QEMU) -> read the new `docs/results/runtime/qnx_*_stack.txt` -> add to `docs/results/evidence.json` (source + exact match string), `fault_coverage.json`, docs. mkqnximage needs the NOPASSWD rule in `/etc/sudoers.d/qnx-qemu` (digest-pinned to net.sh; regenerate after an SDP update); never supply a password.

Rules
- One small commit per item. No push. No Co-Authored-By, no "generated with", no session links.
- Every claim comes from a captured QNX log and goes into evidence.json with a source and a match string.
- Label emulated and modelled things as such: drive_sim is a software model of a hardware deadman; everything runs under QEMU.
- Any safety-logic change is called out in its commit message and in the report, with unit tests and a QNX rerun.
- After each tier: full host tests and the full fault set, then stop and report before starting the next tier.
- Feature freeze Dec 10 (maintainer's calendar, IST): after that only reruns and fixes.
- If time runs short, drop in this order: 12, 11, 10, 9.

## TIER A (done 2026-12-02; item 5 part 3, the KVM soaks, waits for /dev/kvm access)
1. drive_sim: a separate process that owns the motor output and forces it to 0 unless actuatord refreshes it within 100 ms. Wire it into stack_run.sh, qnx_faultcase.sh and bake_runtime.sh, with unit and host tests.
   Done when: freeze and kill actuatord on QNX show drive_sim output 0 within about 100 ms without any command from actuatord; docs say it models a hardware deadman.
2. docs/contracts.md: per-process contract table (inputs, max input age, execution budget, output deadline, failure action) for all five processes, plus the safety-state transition table with guards, fault priorities and reset rules, derived from the code. No behaviour change.
   Done when: every row is traceable to a code location or a logged result.
3. Fault repeats: add --repeat N to qnx_autorun.py faults, run 30 passes of all 12 cases.
   Done when: fault_coverage.json and evidence.json carry min, median and max detection and zero-output times per case.
4. Causal timeline in the workbench, generated from the captured timestamps of a fault run (injection, detection, state change, zero output), not hardcoded.
   Done when: the timeline renders for at least 3 recorded fault runs and is covered by a test.
5. Close the QNX gaps: add a reset_refusal job (kill safetyd, operator reset via opctl, confirm refused); capture the MOTION summary with tele_dropped and tele_failed in the telemetryd fault cases; check /dev/kvm and whether QEMU uses KVM, enable it behind a flag if available and rerun two soaks, recording both.
   Done when: all three are in logs and evidence.json.

## TIER B (done 2026-12-03: items 6-10; tier-end checks in docs/results/host/run_tests_2026-12-03_tierB.txt)
6. Stress variants: 4 fault cases run with a low-priority CPU burner and with telemetry overload, 10 runs each.
7. Concurrent faults: riskd killed while motiond is delayed, and safetyd plus actuatord together.
8. Recovery timing: detection, latch, operator reset and time-to-re-arm, measured from captured timestamps.
9. REARM_PENDING state with guards, so a restarted process cannot clear SAFE_STOP by itself.
10. Timing statistics: per-process period, jitter and max execution time, with distributions across repeated runs.
   Done when (6-10): each has captured QNX logs, evidence entries and a short section in the docs; item 9 has unit tests and a QNX rerun.

## TIER C (only if A and B are green by Dec 10)
11. Expose drive_sim as a QNX resource manager at /dev/robot/motor0.
12. Check whether HAM exists in QNX 8.0 and capture one trace of a run.
