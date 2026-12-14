# Raspberry Pi bring-up

**Status (2026-12-14): the newest fault set (10 runs per case) and three ESP32 board batches ran on a Raspberry Pi 4 (4 GB) on the fixed build; see [writeup.md](writeup.md). `drive_sim` is a software model and the board's output is not connected.**

## Results: Raspberry Pi 4 (4 GB), measured over Wi-Fi SSH

The figures in this section were measured before the priority fix (builds older than 9cd0c37). Fixed-build fault and ESP32 tables: [writeup.md](writeup.md).

Single runs, no injected fault, logs in RAM, `drive_sim` (software model, no external deadman).

| Run | Cycles | Misses / late | Max lateness | Max execution | Source |
|---|---|---|---|---|---|
| `approach` | 476 | 0 / 0 | 573 us | 218 us | `docs/results/pi4/run_20261206-005453_summary.txt` |
| `soak` (10 min) | 30075 | 0 / 0 | 565 us | 185 us | `docs/results/pi4/run_20261206-031542_summary.txt` |

The soak ended with `safetyd: stopped beats=30134 tripped=0` and `drive_sim ... deadman_lapses=0`; its telemetry has no `deadline_miss`, gap or watchdog-trip line
(`docs/results/pi4/qnx_soak_diag_20261206-031542.txt`). The one `ACT SUPERVISOR_LOST` line in each run comes with the stack shutdown, which stops safetyd while actuatord is still running.
Fault set x10 (2026-12-10, Raspberry Pi 4 (4 GB), measured over Wi-Fi SSH): 140 complete captures (14 cases x 10), none lost, 0 unexplained trips, same build and binaries as the x3 set (`docs/results/repeats/faults_20261210-022043_summary.txt`). **The run was interrupted and resumed:** repeats 1-9 ran from 02:20:43 AEDT; at about 02:57:29 AEDT (15:57:29 UTC), during repeat 10, the host-to-Pi Wi-Fi was interrupted when the phone hotspot turned off and the driver lost its SSH session; the Pi stayed up (BootTime 2026-12-09 12:10:41 UTC, unchanged). The cut-off capture has no END marker and is not counted. Repeat 10 (all 14 cases) ran in a second session from 04:07:27 AEDT (17:07:27 UTC) on the same Pi boot. The driver now retries a lost connection (`--reconnect-tries`, `--reconnect-wait`) and can merge an earlier console log (`--resume-log`, `--run-note`).

Fault set x3: 42 captures, none lost, 0 unexplained trips, run twice: before the latch-release fix (`faults_20261206-042133`) and on the fixed build (`faults_20261206-234649`, in `docs/results/repeats/`).

External deadman link (ESP32-S3 on the Pi mini UART `/dev/ser1`, GPIO14/15): the QNX login console owns that port, so it is stopped with `bash scripts/pi_ser1_console.sh disable` (SLM component `console`, no file edited, lasts until the next reboot). Undo: `bash scripts/pi_ser1_console.sh enable`, or reboot. No-press link test 2026-12-07: 500 keepalives Pi to board, then 500 with both directions, board counters ok=1000 bad=0 stale=0, 25 of 25 report lines well-formed (`docs/results/esp32/link_test_20261207_summary.txt`).

An earlier soak attempt was cut off by a loss of power to the Pi and produced no result.

## What is ready

- `ARCH=aarch64le bash scripts/build_qnx.sh` cross-builds all QNX binaries into `qnx/build/qnx-aarch64le/` (`q++ -Vgcc_ntoaarch64le`). Built with no errors or warnings on 2026-12-04.
- `scripts/qnx_autorun.py --ssh USER@HOST` drives a running target over SSH instead of the QEMU console, with the same jobs, captures and reports. `--deploy` copies binaries, scripts and CSVs.
- The SSH driver has run the `approach`, `soak` and `faults` jobs against the Pi (`scripts/pi_run.sh`; results above).
- Code review for x86 assumptions: time comes only from `clock_gettime(CLOCK_MONOTONIC)` (no `ClockCycles` or cycle-frequency arithmetic); wire structures have compile-time size and offset
  checks that passed for AArch64; the keepalive frame to the external deadman is assembled byte by byte.

## Not checked

- Restart behaviour, concurrent and stress cases, and the IPC check on AArch64.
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
