# Raspberry Pi bring-up (prepared without hardware)

**Status: nothing here has run on a Raspberry Pi or any AArch64 machine.** The binaries cross-compile; that is the only thing verified. No timing, fault or safety result in this repository applies
to a Pi.

## What is ready

- `ARCH=aarch64le bash scripts/build_qnx.sh` cross-builds all QNX binaries into `qnx/build/qnx-aarch64le/` (`q++ -Vgcc_ntoaarch64le`). Built with no errors or warnings on 2026-12-04.
- `scripts/qnx_autorun.py --ssh USER@HOST` drives a running target over SSH instead of the QEMU console, with the same jobs, captures and reports. `--deploy` copies binaries, scripts and CSVs.
- The SSH driver was smoke-tested once against a local Linux shell running the host binaries (one fault case, capture collected). That tests the job flow only: **no SSH connection, no scp
  (`--deploy`) and no QNX target** have been exercised.
- Code review for x86 assumptions: time comes only from `clock_gettime(CLOCK_MONOTONIC)` (no `ClockCycles` or cycle-frequency arithmetic); wire structures have compile-time size and offset
  checks that passed for AArch64; the keepalive frame to the external deadman is assembled byte by byte.

## Not checked

- Behaviour of anything at run time on AArch64.
- CPU count: priorities and the burner stress cases were chosen for 2 virtual CPUs. A Pi 4 or 5 has 4 cores, so `burnhi` (one burner) loads a quarter of the machine instead of half.
- The kernel shutdown seen after SIGSTOP on the x86_64 guest (docs/safety_policy.md): unknown on AArch64. Treat freeze cases as able to take the board down.
- `drive_sim` remains a software model on a Pi too. Only the external board (hw/esp32_deadman) is hardware, and its serial device name on a Pi must be found there.

## Steps

1. **Image.** Install the QNX 8.0 Raspberry Pi board support / quick-start image from the QNX Software Center, following QNX's own instructions for the board model you have (check there which models
   are supported). Boot it with a serial console or HDMI and give it network access.
2. **Access.** Set up SSH key login for a user that may use SCHED_FIFO priorities up to 60 (root on the quick-start images; check). Verify: `ssh USER@HOST uname -a` prints QNX and aarch64le with no
   password prompt.
3. **Build.** `source .venv/bin/activate && ARCH=aarch64le bash scripts/build_qnx.sh`
4. **Smoke test on the target** (no faults first):
   `bash scripts/qnx_autorun.sh --ssh USER@HOST --deploy --ssh-dir /data/home/root/edgert --target-label pi4 approach`
   A single run keeps only the console log (`~/qnx_autorun_*.log`); it is not imported over the QEMU recordings. Check in it: `MOTION summary` with `misses=0`, no `set priority` errors.
5. **IPC check:** on the target, `./ipc_test` against `./riskd` for each CSV (as `scripts/ipc_test_host.sh` does on the host).
6. **Measurements,** each with `--repeat` so a CSV and summary are written under `docs/results/repeats/` with the label in the header:
   `... --target-label pi4 approach --repeat 20`, then `faults --repeat 3`, then `soak`.
7. **Evidence rules** are the same as for QEMU: a Pi number needs a captured log, a `source` and a `match` string in `docs/results/evidence.json`, and a provenance line saying which board.

## If something fails

- `... is not on the target`: add `--deploy`.
- `set priority: Operation not permitted`: the SSH user lacks the privilege; use root or grant the ability.
- A job times out: the driver reconnects and stops leftover processes with `slay`. If the board itself is gone, power-cycle it and rerun; the lost job is recorded, not retried.
- `/dev/shmem/edgert` is the default log directory (logs on slow storage stalled the stack in QEMU; keep them in RAM).
