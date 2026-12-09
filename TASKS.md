# Engineering plan until the Dec 12 engineering freeze (maintainer, 2026-12-04; freeze moved from Dec 10 to Dec 12 on 2026-12-09)

Rules: one commit per step; no push; no attribution lines; claims from captured logs, in evidence.json; after the freeze (Dec 12): no runtime or safety-logic changes; only doc wording, video, and fixes for anything the clean-clone test finds, each with a test and a CI run. Never force-push; tell the maintainer before any push.

1. Open work from the IPC tier: final-build reruns, TimedCaller growth check, docs/ipc_optimisation.md. DONE 2026-12-04.
2. ESP32-S3 external deadman, time-boxed to Dec 8. Software DONE (firmware compiles; guest side rehearsed with a software stand-in). WAITING FOR HARDWARE: attach with usbipd, flash, 4 x 10 runs
   (hw/esp32_deadman/README.md). If passthrough fails: WSL relay, labelled weaker evidence.
3. Pi readiness without hardware. DONE 2026-12-04 (aarch64le cross-build, SSH target mode smoke-tested against a local shell only, docs/rpi_bringup.md).
4. Runtime-assurance 'planner' demo: ONLY if 1-3 are done by Dec 9. NOT STARTED.

---

# Earlier: work plan after Tier B (replaces the old Tier C, which is not to be started)

Rules: one commit per change; call out safety-logic changes; no push; no attribution lines; every claim from a captured QNX log, in evidence.json with source and match.
Engineering freeze Dec 12 (moved from Dec 10 on 2026-12-09; earlier note said Dec 12 -> Dec 10 on 2026-12-04, now reverted).

In order:
- (a) REARM_PENDING default in all scripts (flag to disable), full fault set rerun, commit. DONE 2026-12-03.
- (b) After the maintainer confirms /dev/kvm is writable: two `--kvm` soaks, then the stress and concurrent sets under `--kvm` with the same counts; compare the unexplained-trip rate against TCG. DONE 2026-12-04: 2 soaks clean; 108/110 captures, 0 unexplained trips, 2 jobs lost (guest hang, kernel shutdown).
- (c) One stress variant with the burner at a priority just below motiond, 10 runs. DONE 2026-12-04: 40 captures, 0 lost, 0 unexplained trips.
- (d) IPC optimisation tier: baseline under KVM first; one-way actuator path via shared-memory slot + pulse; test a riskd channel without `_NTO_CHF_UNBLOCK`; batched telemetry ring; explicit priorities and runmask; mlockall.
  Keep a change only if median AND max cycle time improve, misses stay 0 and fault results match; otherwise revert and record. Document "no reconnect after a lone restart" as a limit.
  DONE 2026-12-04: kept batched telemetry (no demonstrated gain); other four reverted. See docs/safety_policy.md.

Tier A (items 1-5) and Tier B (items 6-10) are done; results in docs/safety_policy.md and docs/results/.
