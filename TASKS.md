# Work plan after Tier B (replaces the old Tier C, which is not to be started)

Rules: one commit per change; call out safety-logic changes; no push; no attribution lines; every claim from a captured QNX log, in evidence.json with source and match.
Feature freeze Dec 10 (maintainer's calendar, IST; corrected from Dec 12 on 2026-12-04).

In order:
- (a) REARM_PENDING default in all scripts (flag to disable), full fault set rerun, commit. DONE 2026-12-03.
- (b) After the maintainer confirms /dev/kvm is writable: two `--kvm` soaks, then the stress and concurrent sets under `--kvm` with the same counts; compare the unexplained-trip rate against TCG. DONE 2026-12-04: 2 soaks clean; 108/110 captures, 0 unexplained trips, 2 jobs lost (guest hang, kernel shutdown).
- (c) One stress variant with the burner at a priority just below motiond, 10 runs. DONE 2026-12-04: 40 captures, 0 lost, 0 unexplained trips.
- (d) IPC optimisation tier: baseline under KVM first; one-way actuator path via shared-memory slot + pulse; test a riskd channel without `_NTO_CHF_UNBLOCK`; batched telemetry ring; explicit priorities and runmask; mlockall.
  Keep a change only if median AND max cycle time improve, misses stay 0 and fault results match; otherwise revert and record. Document "no reconnect after a lone restart" as a limit.
  DONE 2026-12-04: kept batched telemetry (no demonstrated gain); other four reverted. See docs/safety_policy.md.

Tier A (items 1-5) and Tier B (items 6-10) are done; results in docs/safety_policy.md and docs/results/.
