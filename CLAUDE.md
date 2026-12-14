# EdgeRT Sentinel: notes for Claude Code

QNX 8.0 (x86_64, QEMU) multi-process safety runtime plus a host workbench. Hackathon deadline: Dec 15 2026 2:00 PM EST.
Work in this repo directly (WSL `~/EdgeRT-Sentinel`). There is no other copy that matters; do not sync from `/mnt/d/QNX/EdgeRT-Sentinel` (stale).

## Run things
- Venv: `source .venv/bin/activate`; host tests: `bash scripts/run_tests.sh` (about 2 min; `pkill -f build/host` first if a run crashed).
- Host runtime: `(cd qnx/runtime && make HOST=1)`; workbench: `edgert workbench` (127.0.0.1:8765).
- QNX build + image: `bash scripts/build_qnx.sh && bash scripts/bake_runtime.sh` (venv active). SDP: `~/qnx800`, VM dir: `~/edgert-qnxvm`.
- QNX runs, no typing on the target: `bash scripts/qnx_autorun.sh approach crash wedge` (about 3 min), `... soak` (about 13 min), add `--build` after any runtime change. Results go to `docs/results/{recordings,runtime}`.
- Fault coverage on QNX: `bash scripts/qnx_autorun.sh --build faults` (about 8 min), then `PYTHONPATH=host python3 -m pytest -q host/tests`.
- Do not run two QEMU instances; `mkqnximage --run` only works from `~/edgert-qnxvm`.

## Rules for this project
- Evidence honesty: never report a test as passed unless it was executed. Host-run numbers are not QNX numbers. Real-time claims come only from QNX captures (`docs/results/runtime`, `docs/results/recordings`), and every number in `docs/results/evidence.json` needs a `source` file and a `match` string that appears in it. Update the "NN passed in" match after each full test run.
- Do not change runtime safety logic just to make a test or a UI pass. Safety-logic changes need a test, a QNX re-run, and a note to the maintainer first.
- The stale `docs/results/runtime/qnx_*_20261119-1433xx_stack.txt` and `qnx_soak1_20261119-1434*` files come from older motiond/telemetryd builds; do not cite them.
- Soak finding: 10-minute runs with logs on the QEMU disk stall the whole stack (safetyd tripped twice, max lateness 150-330 ms); the same run with logs in RAM (`/dev/shmem/edgert`, the default in `qnx_capture.sh`) is clean. Three RAM runs: 2026-11-22 (30127 cycles, 0 misses, 3.4 ms max lateness, older runtime), 2026-12-01 (30076 cycles, 0 misses, 3 late cycles, 8.8 ms max lateness) and 2026-12-03 (30076 cycles, 0 misses, 3 late cycles, 9.2 ms max lateness, with per-process STATS lines); lateness varies, a margin cannot be read off one run.
- Fault coverage on QNX (2026-12-01, single runs, current runtime): kill/freeze of motiond or riskd is caught within 5-190 ms (freeze riskd now makes motiond itself latch SAFE STOP, no safetyd trip); kill/freeze of actuatord latches SAFE STOP via motiond (`MOTION FAULT actuator`, 104/206 ms, TimedCaller fix) but the frozen/dead actuator cannot apply the stop: a hardware deadman is required (docs/safety_policy.md); kill/freeze of safetyd is caught by actuatord (`SUPERVISOR_LOST`, 107/100 ms, applied=0); telemetryd loss has no control effect. Low-confidence scenario run on QNX (SAFE STOP, reason RISK_INVALID). The refused operator reset while safetyd is absent is host-tested only.
- Commits and PRs: written as the maintainer (first person). No AI attribution lines, no "generated with", no session links.
- Keep outputs concise.

Headline fault timings: the 30-pass set on the final build under KVM (docs/results/repeats/faults_20261205-final30_summary.txt, docs/safety_policy.md); the single-run figures above are history.

Tier B (2026-12-03): stress variants, concurrent faults, recovery timing, REARM_PENDING (`--state-dir`, on by default in the stack scripts, `REARM=0` disables; a safety-logic change) and per-process timing statistics are in docs/safety_policy.md; QNX data in docs/results/repeats/. Unexplained fail-safe trips (the injected fault does not explain them; guest stall suspected, not proven), per `docs/results/repeats/faults_totals.txt`: TCG 8 in 630, KVM 2 in 1,776, Pi 0 in 363, 10 in 2,769 overall (one Pi job lost to a site power cut, not a kernel shutdown). An unexplained trip is a fail-safe event to investigate and report, never to hide or filter out.

KVM (2026-12-04, `--kvm` works; still a VM): soaks, stress, concurrent and burnhi runs are in docs/safety_policy.md. Two jobs were lost right after SIGSTOP of riskd under load (one guest hang, one QNX kernel shutdown, cause unknown). IPC tier: only batched telemetry kept; the one-way actuator path and the direct riskd call were faster but detected faults 10-20 ms later and were reverted (git history has both).

QNX kernel shutdown (open): SIGSTOP injections have killed the guest kernel 6 times at one instruction address (docs/safety_policy.md); `freeze` runs can lose the guest. External deadman: hw/esp32_deadman/README.md (not yet run on hardware). Pi: docs/rpi_bringup.md (cross-build only).

Open work: see TASKS.md (runtime limitations to fix and verify on QNX).
