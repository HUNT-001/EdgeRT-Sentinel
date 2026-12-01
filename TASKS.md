# Open runtime limitations: fix, verify on QNX, then update evidence

Work in this WSL repo. Loop for every item: edit -> `bash scripts/run_tests.sh` (host) -> `bash scripts/qnx_autorun.sh --build <jobs>` (real QNX under QEMU) -> read `docs/results/runtime/qnx_*_stack.txt` -> update `docs/results/evidence.json` (source + exact match string), `fault_coverage.json`, `docs/safety_policy.md`. Never claim a result that is not in a captured log. Keep the old runs; cite the new ones.
mkqnximage runs `sudo .../qemu/net.sh` (QEMU bridge setup) on every boot, and sudo credentials are not shared between terminals. Without the NOPASSWD rule in `/etc/sudoers.d/qnx-qemu` (digest-pinned to that one script; regenerate it after an SDP update) autorun stops at the sudo prompt: ask the maintainer to install the rule or to run the jobs from his own terminal. Never try to supply a password.

## 1. motiond blocks on a frozen server (actuatord, riskd)
Evidence: `qnx_fault_freeze_actuatord_20261122-183350_stack.txt` has `MOTION DIAG actuator call blocked 40 ms` and no failure return, although client_call uses TimerTimeout 10 ms. Freeze riskd shows the same pattern (safetyd trips because motiond stops heartbeating).
Likely cause (confirm in the QNX docs/headers): name_attach() creates its channel with _NTO_CHF_UNBLOCK, so a REPLY-blocked client's timeout only sends an unblock pulse to the server and the client stays blocked until the server replies. A SIGSTOP'd server never replies.
Fix options, pick one and justify in the commit:
 a. Server side: create the channel yourself without _NTO_CHF_UNBLOCK and register the name another way (check what QNX 8 allows), or have servers handle _PULSE_CODE_UNBLOCK (does not help a frozen server).
 b. Client side (portable, host-testable): run each riskd/actuatord call on a dedicated I/O thread; the control loop posts the request, reads the result with a deadline, and counts a missed deadline as a failure. Keep the existing 5-failure ACTUATOR_TIMEOUT latch and the RISK_INVALID path.
Done when: freeze actuatord shows `MOTION FAULT actuator` and freeze riskd shows motiond itself reaching SAFE_STOP (not only the safetyd trip), and motiond keeps heartbeating. Remove the MOTION DIAG prints afterwards (or keep the first-failure line only).

## 2. safetyd is a single point of failure
Evidence: kill/freeze safetyd -> 60 cycles stay NORMAL (`qnx_fault_*_safetyd_20261122-1803*`).
Fix: safetyd sends a periodic heartbeat pulse to actuatord; actuatord forces 0 and latches (new reason, e.g. SUPERVISOR_LOST = 9, plus a telemetry event) when it is missing for > N ms after its grace period. Add the reason to edgert_protocol.h, the host transport, the workbench reason names and unit tests. Operator reset must be refused while safetyd is absent.
Done when: kill and freeze safetyd both end with actuator applied=0 and a latched stop in the QNX logs.

## 3. Frozen actuatord itself
Software cannot command a frozen actuator. After 1 and 2, state this as the one remaining hardware requirement (deadman / watchdog relay at the drive) in safety_policy.md. Optional: QNX HAM restart policy for actuatord, only if it can be shown working on the QEMU image.

## 4. telemetryd loss
No control impact is intended (telemetry is not safety-related). Add a dropped-event counter to the MOTION summary so the loss is visible, then document it as by design.

## 5. Evidence gaps
 - Low-confidence sensor case has no QNX scenario: add a CSV scenario and run it as `csv:<file>`.
 - RAM soak is n=1: run `bash scripts/qnx_autorun.sh soak` once more (about 12 min) and add it.
 - Re-run the full fault set at the end: `bash scripts/qnx_autorun.sh --build faults` (about 9 min).

## Finish
Run `bash scripts/run_tests.sh`, update the "NN passed in" match in evidence.json if the count changed, update CLAUDE.md "Fault coverage" note, commit in the maintainer's voice (no AI attribution).
