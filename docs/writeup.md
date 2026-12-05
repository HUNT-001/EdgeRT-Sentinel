# EdgeRT Sentinel: write-up

Every number below is in `docs/results/evidence.json` with its source file, except the external-deadman board figures, which cite `docs/results/esp32/`. "QNX" means QNX 8.0 on x86_64 under QEMU
emulation or KVM: software behaviour in a virtual machine, not target-hardware timing.

## Problem

A robot's speed command must go to zero when something in the control path fails, including the part that is supposed
to notice failures. I built a small runtime where each of those failures has a named process that catches it, and
then injected them on QNX to see what actually happens.

## Design

```
sensor_replayd -> motiond (50 Hz) <-> riskd
                     |  \
                     |   heartbeat -> safetyd
                     v                  |  safe stop + supervisor pulse
                  actuatord <-----------+
                     |  refresh
                     v
                  drive_sim (software model of a hardware deadman)
motiond, actuatord, safetyd -> telemetryd (no control role)
```

- `motiond` decides speed; SAFE STOP is latched and needs an operator reset with healthy inputs.
- `safetyd` watches only motiond's heartbeat and commands actuatord directly.
- `actuatord` watches `safetyd` in turn and latches by itself if it disappears.
- Calls to servers that may be frozen are bounded by a worker thread with a deadline.
- Telemetry never blocks a sender.

Diagram: [architecture.md](architecture.md). Contracts and transition tables: [contracts.md](contracts.md). Failure modes:
[fmea.md](fmea.md).

## Why QNX

The control path is small processes joined by synchronous message passing and pulses, with SCHED_FIFO priorities.
One finding was specific to this model: a client blocked in REPLY state is not released by `TimerTimeout` while the
server is stopped, so a SIGSTOP'd `riskd` or `actuatord` stalled the control loop until I moved those calls to a worker
thread with a deadline.

## Fault results on QNX

At least 30 runs per case; 430 captures in total, including four sensor-fault scenarios not shown here. Times are ms from injection, min / median / max.

| Fault (kill ; freeze) | Caught by | Detection | Zero output |
|---|---|---|---|
| motiond | safetyd watchdog | 46/57/70 ; 48/57/66 | actuatord 47/59/72 ; 50/60/70 |
| safetyd | actuatord supervision | 83/97/111 ; 75/92/111 | actuatord 83/97/112 ; 75/92/111 |
| actuatord | motiond, drive_sim | controller 102/161/201 ; 102/165/211 | drive_sim 77/91/113 ; 81/97/110 |
| riskd | motiond | 3/38/97 ; 13/60/100 | actuatord 181/189/199 ; 181/194/200 |
| telemetryd | nothing needed | none | none |

An operator reset after `safetyd` is killed is refused (single run). These distributions were measured before
REARM_PENDING and batched telemetry were added and were not repeated at 30 runs afterwards. Smaller reruns on the final
configuration under KVM are in [ipc_optimisation.md](ipc_optimisation.md).

## A restart must not clear a stop (REARM_PENDING)

The latch lived only in process memory. After a `safetyd` trip I restarted `actuatord`, `safetyd` and `motiond`: the new
processes knew nothing, and the stack drove again with no operator reset in **10 of 10** runs (up to 1000 mm/s). With
REARM_PENDING each of the three leaves a start marker; a restarted one comes up stopped and leaves only through the
operator reset with healthy inputs. Same test: drove before the reset in **0 of 10** runs. It is on by default in the
stack scripts, off in the bare binaries and in the workbench. The marker is a file in RAM, not a non-volatile latch.

## External deadman on a real board

An ESP32-S3 holds an enable output only while keepalives arrive, and latches after 100 ms of silence. 40 runs, with the board real and the rest of the stack in a QNX virtual machine under KVM
([summary](results/esp32/esp32_20261206-034903_summary.txt)):

- Frozen `actuatord`: tripped in 10 of 10; injection to trip 144 / 163 / 183 ms (min / median / max, guest and board clocks mixed).
- Whole guest stopped: tripped in 10 of 10 after 100.0 ms of board-clock silence, latched until a button press.
- Healthy runs: no trip in 10, but the largest keepalive gap was **87.9 ms against the 100 ms timeout**.
- **One false trip in the 40 armed runs**, about 1.6 s before anything was injected. Cause unknown.
- Killed `drive_sim`: **not measured**. The board reset in 10 of 10 and came up latched.
- A test without button presses shows the board resets when the last descriptor on the serial port closes (normal exit or `SIGKILL`) and not while another holds it open
  ([reset test](results/esp32/reset_test_20261206-041716_summary.txt)). The suspected path, DTR/RTS auto-reset, is **unverified**.

Nothing was wired to the output, so this shows what the board decides, not that anything stops.

## Timing on QNX

10-minute soaks with logs in RAM:

| Run | cycles | deadline misses | late cycles | max release lateness |
|---|---|---|---|---|
| TCG, 2026-11-22 (older runtime) | 30127 | 0 | 0 | 3382 µs |
| TCG, 2026-12-01 | 30076 | 0 | 3 | 8793 µs |
| TCG, 2026-12-03 | 30076 | 0 | 3 | 9243 µs |
| KVM 1 | 30075 | 0 | 1 | 9382 µs |
| KVM 2 | 30075 | 0 | 0 | 3720 µs |
| KVM, final configuration | 30075 | 0 | 1 | 5554 µs |

- Maximum lateness varies from run to run; a margin cannot be read off one run.
- With logs on the emulated disk the whole stack stalled and `safetyd` tripped (heartbeat gap 168 ms). The stop worked,
  the run did not complete cleanly.
- IPC round trip to `riskd` (TCG): p50 82.4 µs, p99 193.2 µs, max 882.2 µs.

## IPC optimisation: what I kept

Rule fixed before measuring (KVM, 20 `approach` runs): keep a change only if both the median and the worst `motiond`
execution time improve, deadline misses stay 0 and fault results match. Baseline: 78.5 / 3436 µs.

| Change | median / worst (µs) | Fault detection | Decision |
|---|---|---|---|
| One-way actuator path (shared-memory slot + pulse) | 43 / 1049 | kill actuatord 90 -> 113 ms, freeze 85 -> 105 ms (medians) | reverted |
| `riskd` channel without `_NTO_CHF_UNBLOCK`, direct call | 67.5 / 2051 | freeze riskd 85 -> 95 ms (median) | reverted |
| Batched telemetry | 74 / 3316; replication 76 / 795 | same final states | kept, **no demonstrated gain** |
| Explicit priorities and CPU runmask (compared with 74 / 3316) | 176 / 2858 | not run | reverted |
| `mlockall` (compared with 74 / 3316) | 74 / 2948 | not run | reverted |

The two larger gains were given up because faults were detected later. Details are in
[ipc_optimisation.md](ipc_optimisation.md).

## Risk engine and FPGA

One fixed-point specification, three implementations (Python, C++, HLS) required to agree bit for bit: 10,096
equivalence vectors with 0 errors, and 1125 frames over QNX IPC with 0 mismatches. C synthesis for an Artix-7
xc7a100t: II = 1, 21,213 LUT (33%), 20 DSP, estimated clock 6.603 ns against an 8 ns target. These are synthesis
estimates; nothing has run on a board.

## Limits

- **Virtual machine only.** QEMU (TCG, later KVM) on a Windows/WSL2 host. No target hardware and no real-time claim
  beyond the captures. This is a research prototype and claims compliance with no standard.
- **8 unexplained safety trips in about 580 captures** (4 of 430, 2 of 80, 2 of 70, all TCG, all in the fail-safe
  direction). A stall of the whole guest is suspected, not proven. The later KVM stress and concurrent sets had 0 in 108.
  That difference is too small to show that KVM removes them.
- **QNX kernel shutdown on SIGSTOP (open, serious).** Five kernel shutdowns so far (1 TCG, 4 KVM), all at the same
  instruction in `nto_process`, each right after the injector sent SIGSTOP, which is how the freeze faults are made. No
  cause found and no minimal reproduction. Silent guest hangs have also cost jobs, mostly around SIGSTOP. Nothing inside
  the guest can act once the kernel is gone.
- **No reconnect after a lone restart.** Clients connect once at start; a restarted `riskd`, `actuatord` or `safetyd`
  is never used again until the stack is restarted.
- A frozen or dead `actuatord` cannot apply a stop. Real hardware needs a deadman at the drive; `drive_sim` only models
  it, and would not catch a loop that keeps pulsing while wedged. An external ESP32-S3 deadman has run on a board (above), with one false trip,
  a small timing margin, a reset when its serial port closes, and nothing wired to its output.
- `safetyd` is one process and actuatord does not authenticate who releases its latch.
- Thresholds are engineering choices, not derived from a standard or validated on a plant.
- Load was tested with CPU burners and a telemetry flood, not with an overload of both CPUs above the stack priorities.
- The HLS reports that `evidence.json` cites are not in git, so a clean clone lists those entries as not verified.

## Future work

- **Raspberry Pi 4 run (pending):** the same fault set on QNX on real hardware, to replace emulated timing with measured
  timing. The binaries cross-compile for AArch64; nothing has run on a Pi ([rpi_bringup.md](rpi_bringup.md)).
- **ESP32-S3 external deadman:** redo the killed-sender case on the Raspberry Pi UART wiring, find the cause of the false trip, and wire the output to something that stops.
- **Runtime assurance under ROS 2 or AI planners:** keep this stack as the independent layer that bounds and stops the
  speed command, with the planner as an untrusted source above it. Nothing of this is built or tested.
- Reconnect logic, so a lone restarted service can rejoin without a stack restart.
- Authentication of the latch release and of operator commands.

## Screenshots, demo and team

A workbench screenshot (host processes with a simulated plant, not QNX):

![interactive](results/workbench/interactive_dark.png)

- Demo video: not recorded yet.
- Team: solo entry by [your name] (HUNT-001).
