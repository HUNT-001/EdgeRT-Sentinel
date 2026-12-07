# EdgeRT Sentinel: write-up

Every number below is in `docs/results/evidence.json` with its source file. Three kinds of result appear, and each is
labelled where it is used: **virtual machine** (QNX 8.0 on x86_64 under QEMU, TCG emulation or KVM; software
behaviour, not target-hardware timing), **Raspberry Pi 4 (4 GB), measured over Wi-Fi SSH**, and an **ESP32-S3 board**.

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
                     |  keepalive (serial)
                     v
                  ESP32-S3 external deadman
motiond, actuatord, safetyd -> telemetryd (no control role)
```

- `motiond` decides speed; SAFE STOP is latched and needs an operator reset with healthy inputs.
- `safetyd` watches only motiond's heartbeat and commands actuatord directly.
- `actuatord` watches `safetyd` in turn and latches by itself if it disappears.
- Calls to servers that may be frozen are bounded by a worker thread with a deadline.
- Telemetry never blocks a sender.
- `drive_sim` is a software model of a deadman, not hardware. The ESP32-S3 board is the one external, independent
  deadman; its enable output was not connected to anything in any run.

Diagram: [architecture.md](architecture.md). Contracts and transition tables: [contracts.md](contracts.md). Failure modes:
[fmea.md](fmea.md).

## Why QNX

The control path is small processes joined by synchronous message passing and pulses, with SCHED_FIFO priorities.
One finding was specific to this model: a client blocked in REPLY state is not released by `TimerTimeout` while the
server is stopped, so a SIGSTOP'd `riskd` or `actuatord` stalled the control loop until I moved those calls to a worker
thread with a deadline.

## Fault results

Virtual machine, QEMU with KVM, final build: 30 runs per case, 420 captures in total, none lost
([summary](results/repeats/faults_20261205-final30_summary.txt)). Times are ms from injection, min / median / max. The
Raspberry Pi 4 column is **n = 3 per case, measured over Wi-Fi SSH**, median with range, on the build with the
latch-release fix ([summary](results/repeats/faults_20261206-234649_summary.txt)); it is a first look, not a distribution.

| Fault (kill ; freeze) | Caught by | Detection (VM) | Zero output (VM) | Zero output (Pi 4, n = 3) |
|---|---|---|---|---|
| motiond | safetyd watchdog | 44/56/67 ; 47/51/60 | actuatord 44/56/67 ; 47/51/60 | 56 (56-56) ; 58 (58-59) |
| safetyd | actuatord supervision | 82/94.5/106 ; 82/93.5/111 | actuatord 82/94.5/106 ; 82/93.5/111 | 103 (102-105) ; 102 (92-102) |
| actuatord | motiond, drive_sim | controller 181/187/194 ; 181/186.5/204 | drive_sim 77/88.5/111 ; 81/94/111 | drive_sim 89 (89-99) ; 92 (92-102) |
| riskd | motiond | 80/84/94 ; 80/85/95 | actuatord 182/184/200 ; 180/186/200 | 192 (192-193) ; 192 (192-192) |
| telemetryd | nothing needed | none | none | none |

Input faults (VM, n = 30, ms from the scripted onset, [summary](results/repeats/sensor_kvm_final30_summary.txt)): stale
data reaches SAFE STOP at 180 / 180 / 181; a dropout at 259 / 260 / 261 from the first missing frame; low confidence at
180 / 180 / 181. A **100 ms burst of invalid frames only degrades** (0 / 0 / 1 ms) and the controller is back to NORMAL
about 580 ms later; it does not stop. Invalid input lasting 10 control cycles does latch SAFE STOP by the controller
rule (unit-tested; no QNX capture of that case).

The same four cases on the Raspberry Pi 4 (n = 3, over Wi-Fi SSH, [summary](results/repeats/sensor_pi4_20261206_fixed_summary.txt)):
stale and low confidence reach SAFE STOP at 180 ms, the dropout at 260 / 280 / 280 ms, and the invalid-frame burst only
degrades and is back to NORMAL at 580 ms.

An operator reset after `safetyd` is killed is refused (single run). I also found that a latch release `actuatord`
refused was answered like an accepted one, so `safetyd` told the operator OK while the actuator stayed latched. That is
fixed (explicit refusal reply, `safetyd` accepts only a matching ack), with a QNX check and a 60-capture regression
([safety_policy.md](safety_policy.md)). These distributions were taken before that fix; the regression is small (n = 3
per case) and not pooled with them. The older TCG 30-pass set of 2026-12-02 is superseded by the table above.

## A restart must not clear a stop (REARM_PENDING)

The latch lived only in process memory. After a `safetyd` trip I restarted `actuatord`, `safetyd` and `motiond`: the new
processes knew nothing, and the stack drove again with no operator reset in **10 of 10** runs (up to 1000 mm/s). With
REARM_PENDING each of the three leaves a start marker; a restarted one comes up stopped and leaves only through the
operator reset with healthy inputs. Same test: drove before the reset in **0 of 10** runs (virtual machine, TCG). It is on
by default in the stack scripts, off in the bare binaries and in the workbench. The marker is a file in RAM, not a
non-volatile latch.

## External deadman on a real board

An ESP32-S3 holds an enable output only while keepalives arrive from `drive_sim`, and latches after 100 ms of silence.
Two sets of 40 runs (10 per case, 40 of 40 armed each). **The board's output pin was not connected to anything**, so this
shows what the board decides, not that anything stops. "Injection to trip" mixes target and board clocks.

**Set 1, 2026-12-06: serial line through QEMU passthrough.** Board on a USB-UART adapter, the rest of the stack in a
QNX virtual machine under KVM ([summary](results/esp32/esp32_20261206-034903_summary.txt)):

- Frozen `actuatord`: tripped 10 of 10; injection to trip 144 / 163 / 183 ms.
- Whole virtual machine stopped from the QEMU monitor: tripped 10 of 10 after 100.0 ms of board-clock silence, latched
  until a button press.
- Healthy runs: no trip in 10, but the largest keepalive gap was **87.9 ms against the 100 ms timeout**.
- **One false trip in the 40 armed runs**, about 1.6 s before anything was injected. Cause unknown.
- Killed `drive_sim`: **not measured**. The board reset in 10 of 10 and came up latched. A test without button presses
  shows the board resets when the last descriptor on the serial port closes
  ([reset test](results/esp32/reset_test_20261206-041716_summary.txt)); the suspected path, DTR/RTS auto-reset, is
  **unverified**.

**Set 2, 2026-12-07: the Raspberry Pi 4's mini UART** (`/dev/ser1`, GPIO14/15, TX/RX/GND only, no DTR/RTS wire; the whole
stack on the Pi, measured over Wi-Fi SSH; [summary](results/esp32/esp32_20261207-045133_summary.txt)):

- Healthy: 0 of 10 false trips; the largest keepalive gap was 32.3 / 36.4 / 41.9 ms against 100 ms (set 1 reached 87.9 ms).
- Frozen `actuatord`: tripped 10 of 10; injection to trip 169 / 179 / 190 ms; no trip before an injection in 30 armed fault runs.
- Killed `drive_sim`: tripped 10 of 10; injection to trip 81 / 89 / 98 ms; board reset after the kill 0 of 10 (0 of 7
  resets when the Pi closed the port, [reset test](results/esp32/pi_reset_test_20261207_summary.txt)).
- `stack_stop`: every process stopped with SIGSTOP for 8 s. Tripped 10 of 10 after 100.001 / 100.002 / 100.009 ms of
  board-clock silence, latched until the next press 10 of 10. **This is not an OS freeze**: the kernel keeps running.
  In run 4 a BOOT press about 8.8 s after the trip re-armed the board, so that latch was judged only up to the press.
- Link test, no press: 1000 keepalives counted by the board, 0 bad, 25 of 25 report lines well-formed
  ([link test](results/esp32/link_test_20261207_summary.txt)). UART framing counters are not available.

Not measured: a real OS freeze or kernel loss on the Pi, a killed `actuatord` with the board, a lost serial link, CPU
load during the board runs, and the cause of the set-1 false trip (it did not recur in set 2).

## Timing on QNX

10-minute soaks with logs in RAM:

| Run | cycles | deadline misses | late cycles | max release lateness |
|---|---|---|---|---|
| VM, TCG, 2026-11-22 (older runtime) | 30127 | 0 | 0 | 3382 µs |
| VM, TCG, 2026-12-01 | 30076 | 0 | 3 | 8793 µs |
| VM, TCG, 2026-12-03 | 30076 | 0 | 3 | 9243 µs |
| VM, KVM 1 | 30075 | 0 | 1 | 9382 µs |
| VM, KVM 2 | 30075 | 0 | 0 | 3720 µs |
| VM, KVM, final configuration | 30075 | 0 | 1 | 5554 µs |
| Raspberry Pi 4, over Wi-Fi SSH, single run (build before the latch-release fix) | 30075 | 0 | 0 | 565 µs |
| Raspberry Pi 4, over Wi-Fi SSH, single run (build with the latch-release fix) | 30075 | 0 | 0 | 993 µs |

- Maximum lateness varies from run to run; a margin cannot be read off one run. The two Pi soaks are single runs on
  different builds; I make no claim about the difference, and they do not show the Pi's margin.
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
estimates; nothing has run on an FPGA board.

## Limits

- **Mostly a virtual machine.** Most results are QEMU (TCG, later KVM) on a Windows/WSL2 host. The Raspberry Pi 4
  results are n = 3 per fault case, one `approach` run and one soak on each of two builds, all over Wi-Fi SSH. No real-time claim
  beyond the captures. This is a research prototype and claims compliance with no standard.
- **`drive_sim` is a software model of a deadman**, and it would not catch a loop that keeps pulsing while wedged.
  The ESP32-S3 deadman is real hardware but its output was never connected to an actuator or relay.
- **The two board sets differ.** Set 1 went through QEMU serial passthrough, set 2 through the Pi's mini UART. The
  set-1 false trip, the 87.9 ms keepalive gap and the reset on port close did not appear in set 2, and the cause of
  the differences is not established. `stack_stop` is not an OS freeze; no real freeze or kernel loss was tested on the
  Pi. The board itself failing is not covered.
- **Unexplained safety trips.** 8 in about 580 TCG captures (4 of 430, 2 of 80, 2 of 70), all in the fail-safe
  direction. On KVM: 1 of 420 (final 30-pass set) and 1 of 60 (latch-fix regression), both a freeze-`motiond` run
  that tripped before its injection. On the Pi: 0 of 42. A stall of the whole guest is suspected, not proven.
- **QNX kernel shutdown on SIGSTOP (open, serious).** Five kernel shutdowns so far (1 TCG, 4 KVM), all at the same
  instruction in `nto_process`, each right after the injector sent SIGSTOP, which is how the freeze faults are made. A
  standalone program with no EdgeRT code did not reproduce it in 120,000 SIGSTOP cycles. No cause found. Silent guest
  hangs have also cost jobs, mostly around SIGSTOP. None occurred in the 30 freeze captures on the Pi or the 420 KVM
  captures of the final set, which does not show it cannot happen. Nothing inside the guest can act once the kernel is gone.
  The standalone program was also run on the Pi: no kernel shutdown in seven variant runs, about 125,000 cycles
  ([first](results/repro/kstop_20261207-063659_summary.txt), [rerun](results/repro/kstop_20261207-065821_summary.txt)).
- **One stopped process ignored SIGKILL (Pi, standalone program, no EdgeRT code).** In 1 of 7 variant runs, at cycle
  5,291, the process stayed STOPPED after SIGKILL. The kernel stayed up and the same variant completed on rerun. Cause
  unknown ([process state](results/repro/kstop_20261207-063659_stuck_process.txt)).
- **No reconnect after a lone restart.** Clients connect once at start; a restarted `riskd`, `actuatord` or `safetyd`
  is never used again until the stack is restarted.
- `safetyd` is one process and actuatord does not authenticate who releases its latch.
- Thresholds are engineering choices, not derived from a standard or validated on a plant.
- Load was tested with CPU burners and a telemetry flood, not with an overload of both CPUs above the stack priorities.
- The Pi has 4 cores and the stress cases were chosen for the virtual machine's 2.
- The HLS reports that `evidence.json` cites are not in git, so a clean clone lists those entries as not verified.

## Future work

- **Raspberry Pi 4:** the fault set at n = 30 per case instead of 3, a CPU-load run, and a real
  OS freeze or kernel-loss test with the board attached.
- **ESP32-S3 external deadman:** wire the output to something that stops, find the cause of the set-1 false trip, test a
  killed `actuatord` and a lost serial link with the board.
- **Runtime assurance under ROS 2 or AI planners:** keep this stack as the independent layer that bounds and stops the
  speed command, with the planner as an untrusted source above it. Nothing of this is built or tested.
- Reconnect logic, so a lone restarted service can rejoin without a stack restart.
- Authentication of the latch release and of operator commands.

## Screenshots, demo and team

A workbench screenshot (host processes with a simulated plant, not QNX):

![interactive](results/workbench/interactive_dark.png)

- Demo video: not recorded yet.
- Team: solo entry by Vakkalagadda Tanush Pavan (HUNT-001).
