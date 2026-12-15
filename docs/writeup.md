# EdgeRT Sentinel: write-up

Every number below is in `docs/results/evidence.json` with its source file. Three kinds of result appear, and each is
labelled where it is used: **virtual machine** (QNX 8.0 on x86_64 under QEMU, TCG emulation or KVM; software
behaviour, not target-hardware timing), **Raspberry Pi 4 (4 GB), measured over Wi-Fi SSH**, and an **ESP32-S3 board**.

## Problem

A robot's speed command must go to zero when something in the control path fails, including the part that is supposed
to notice failures. I built a small runtime where each of those failures has a named process that catches it, and
then injected them on QNX to see what actually happens.

## An illustrative scenario

*Illustrative only: no such system was built, tested or assessed, and nothing here is a compliance claim.* Picture a
small warehouse cart that carries totes between shelves at walking pace. Its navigation software may crash, hang or be
restarted, and when it does the cart must not keep rolling on its last command. Here that maps to: `motiond` stands in
for the navigation software, `riskd` for the distance check, `actuatord` for the motor-controller interface, and
`safetyd`, the deadman model and the ESP32 board for the layers that stop the cart if any of them fails. The runtime
was only ever driven by replayed sensor files and a software motor model (see Limits).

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
- `safetyd` watches only motiond's heartbeat and commands actuatord directly. A load at priority 60 or above on every core
  stops it (see Limits).
- `actuatord` watches `safetyd` in turn and latches by itself if it disappears.
- Calls to servers that may be frozen are bounded by a worker thread with a deadline.
- Telemetry never blocks a sender.
- `drive_sim` is a software model of a deadman, not hardware. The ESP32-S3 board is the one external, independent
  deadman; its enable output was not connected to anything in any run.

Diagram: [architecture.md](architecture.md). Contracts and transition tables: [contracts.md](contracts.md). Failure modes:
[fmea.md](fmea.md).

## Why QNX

The control path is small processes joined by synchronous message passing and pulses, with SCHED_FIFO priorities,
which is the model QNX is built around. **No Linux baseline was run.** I did not build or measure the same stack on
Linux, so I make no claim that QNX is faster, more deterministic or safer than Linux for this job. What follows is what
each QNX mechanism gave this stack, and the file that shows it.

| QNX mechanism | What it gave us | Evidence |
|---|---|---|
| `name_attach` channels (`qnx/runtime/src/ipc_qnx.cpp`) | Each service is found by name and clients call it with synchronous message passing; no broker or ports. | Over a 10-minute soak `riskd_err=0 act_err=0` in 30076 control cycles: `docs/results/runtime/qnx_soak_ram_20261202-185059_stack.txt`. Round trip to `riskd`, p50 82.4 µs (TCG): `docs/results/runtime/ipc_test_qemu.txt`. |
| Pulses (`MsgSendPulse`, no reply, sender never blocks) | The 20 ms heartbeat to `safetyd`, the supervisor pulse to `actuatord` and the refresh pulse to `drive_sim`; each receiver turns silence into a stop. | Heartbeat: kill `motiond` gives zero speed 44/56/67 ms after the injection, n = 30 (`docs/results/repeats/faults_20261205-final30_summary.txt`). Supervisor: `actuatord: safetyd supervisor lost (gap 111 ms)` in `docs/results/runtime/qnx_fault_kill_safetyd_20261203-021258_stack.txt`. Refresh: `DRIVE ... output=0 src=deadman` 103 ms after the kill in `docs/results/runtime/qnx_fault_kill_actuatord_20261201-170511_stack.txt`. |
| Priority scheduling (`SCHED_FIFO`) | A fixed priority per process and helper thread. Until 2026-12-11 the control loop and the watchdog loop actually ran at 10 (fixed; see Limits); the soak figures here were measured then. | 30076 cycles, 0 deadline misses, 3 late cycles, max release lateness 9243 µs (TCG, logs in RAM): same soak file. Lateness varies between runs. Stress with CPU burners and a telemetry flood: `docs/results/repeats/faults_20261203-041521_summary.txt` (2 of 80 captures had a fail-safe trip the injection does not explain). |
| `_NTO_CHF_UNBLOCK` on `name_attach` channels, and `TimerTimeout` | **A cost, not a gain.** A client blocked in REPLY state on a SIGSTOP'd server is not released by `TimerTimeout`; the server only gets an unblock pulse. So calls to servers that may freeze run on a worker thread with a deadline (`TimedCaller`). | Freeze `riskd` before the change (2026-11-22): `safetyd` trips (heartbeat gap 66 ms), consistent with `motiond` being stuck: `docs/results/runtime/qnx_fault_freeze_riskd_20261122-174233_stack.txt`. After (2026-12-01): `motiond` itself latches SAFE STOP, no `safetyd` trip: `qnx_fault_freeze_riskd_20261201-124918_stack.txt`. A direct call without the flag detected the freeze about 10 ms later and was reverted: `docs/ipc_optimisation.md`. |
| Process isolation and signals | A killed or frozen service takes nothing else down; faults are injected with SIGKILL and SIGSTOP. | 30 captures per fault case, 420 in total, none lost: `faults_20261205-final30_summary.txt`. SIGSTOP is also the trigger of the 5 kernel shutdowns listed under Limits. |

Not shown by any file: that QNX scheduling is better than Linux's for this loop. The two Pi 4 soaks (565 and 993 µs
maximum lateness, single runs, over Wi-Fi SSH) are QNX on a different machine, not a Linux comparison.

## Fault results

Fixed build (9cd0c37), [VM summary](results/repeats/faults_20261211-044646_summary.txt): QEMU with KVM, 30 runs per case,
420 captures, none lost, 0 unexplained trips. [Pi 4 summary](results/repeats/faults_20261214-184845_summary.txt): n = 10 per
case over Wi-Fi SSH, 139 captures; one job (`freeze telemetryd`) was lost to a site power cut. The Pi figures are a
small sample, not a distribution. Tables are generated by `scripts/result_tables.py` from `evidence.json`.

<!-- gen:faults -->
Times are ms after the injection, min / median / max, kill ; freeze. **Detected:** for `actuatord` and `riskd` faults, the first telemetry sample showing a non-NORMAL state, sampled every 100 ms, so it can read up to 100 ms late; for `safetyd` faults, `actuatord`'s `SUPERVISOR_LOST` time; for `motiond` faults, `safetyd`'s watchdog trip.

| Fault (kill ; freeze) | Caught by | Time to drive output 0, VM (n = 30) | Time to drive output 0, Pi 4 (n = 10) | Detected, VM | Detected, Pi 4 |
|---|---|---|---|---|---|
| motiond | `safetyd` watchdog | 45 / 56 / 67 ; 48 / 53 / 67 | 56 / 56 / 57 ; 52 / 57 / 58 | 45 / 56 / 67 ; 48 / 53 / 66 | 56 / 56 / 57 ; 52 / 57 / 58 |
| safetyd | `actuatord` supervision | 81 / 88 / 109 ; 84 / 94 / 106 | 91 / 95.5 / 102 ; 91 / 101.5 / 107 | 81 / 88 / 109 ; 84 / 94 / 106 | 91 / 95.5 / 102 ; 91 / 101.5 / 107 |
| actuatord | `motiond`; `drive_sim` deadman | 77 / 89 / 102 ; 80 / 95 / 109 | 89 / 89 / 100 ; 92 / 96.5 / 104 | 183 / 187 / 193 ; 183 / 186 / 201 | 145 / 151 / 152 ; 143 / 162.5 / 163 |
| riskd | `motiond` | 183 / 186.5 / 192 ; 182 / 187 / 193 | 190 / 191 / 193 ; 190 / 191 / 192 | 83 / 86 / 92 ; 82 / 87 / 93 | 50 / 51 / 53 ; 50 / 51 / 52 |
| telemetryd | nothing needed | none | none | none | none |
<!-- /gen -->

Input faults (measured before the priority fix (builds older than 9cd0c37); VM, n = 30, ms from the scripted onset, [summary](results/repeats/sensor_kvm_final30_summary.txt)): stale
data reaches SAFE STOP at 180 / 180 / 181; a dropout at 259 / 260 / 261 from the first missing frame; low confidence at
180 / 180 / 181. A **100 ms burst of invalid frames only degrades** (0 / 0 / 1 ms) and the controller is back to NORMAL
about 580 ms later; it does not stop. Invalid input lasting 10 control cycles does latch SAFE STOP by the controller
rule (unit-tested; no QNX capture of that case).

The same four cases on the Raspberry Pi 4 (measured before the priority fix (builds older than 9cd0c37); n = 3, over Wi-Fi SSH, [summary](results/repeats/sensor_pi4_20261206_fixed_summary.txt)):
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

Three batches on the fixed build (9cd0c37), ESP32 on the Pi mini UART, 10 armed runs per case, 2026-12-14
([1](results/esp32/esp32_20261214-222237_summary.txt), [2](results/esp32/esp32_20261214-224002_summary.txt),
[3](results/esp32/esp32_20261214-225646_summary.txt)). The board's output pin was not connected.

<!-- gen:esp32 -->
| Batch | Case | Result (min / median / max where three figures) |
|---|---|---|
| 1: no load | healthy: false trips | 0 of 10 |
| 1: no load | `actuatord` frozen: injection to board trip | 169 / 184 / 198 ms |
| 1: no load | `drive_sim` killed: injection to board trip | 82 / 88 / 95 ms |
| 1: no load | all processes stopped (SIGSTOP): board silence at trip | 100001 / 100002 / 100009 µs |
| 1: no load | all processes stopped: board stayed latched | 10 of 10 |
| 2: 4 loops at priority 5 | healthy: false trips | 0 of 10 |
| 2: 4 loops at priority 5 | `actuatord` frozen: injection to board trip | 172 / 179.5 / 190 ms |
| 2: 4 loops at priority 5 | `drive_sim` killed: injection to board trip | 87 / 91 / 98 ms |
| 2: 4 loops at priority 5 | all processes stopped (SIGSTOP): board silence at trip | 100001 / 100002 / 100009 µs |
| 2: 4 loops at priority 5 | all processes stopped: board stayed latched | 10 of 10 |
| 3: 4 loops at priority 50 | `safetyd` trip after load start | 74 / 86.5 / 91 ms |
| 3: 4 loops at priority 50 | `actuatord` applies 0 after load start | 74 / 86.5 / 91 ms |
| 3: 4 loops at priority 50 | largest keepalive gap at the board (timeout 100 ms) | 41342 / 52377.5 / 54646 µs |
| 3: 4 loops at priority 56 | `safetyd` trip after load start | 75 / 83 / 92 ms |
| 3: 4 loops at priority 56 | `actuatord` applies 0 after load start | 75 / 83 / 92 ms |
| 3: 4 loops at priority 56 | largest keepalive gap at the board (timeout 100 ms) | 36430 / 46965 / 53260 µs |
<!-- /gen -->

The two sets below were measured before the priority fix (builds older than 9cd0c37).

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

10-minute soaks with logs in RAM, measured before the priority fix (builds older than 9cd0c37):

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

All figures in this section were measured before the priority fix (builds older than 9cd0c37).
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

## The risk engine (RACE)

RACE decides the speed limit from one obstacle measurement. It is a **physics-based stopping-distance and
time-to-collision model, not machine learning**: deterministic, fixed-point (no floating point), with no stored
weights, lookup tables or training. Every threshold is set by hand in the configuration, as an engineering choice, not
learned or validated on a plant. The full contract is [risk_spec.md](risk_spec.md).

- **Inputs:** distance, closing speed, ego speed, sensor age and confidence.
- **Checks first:** configuration, input ranges, sensor age, then confidence. Any failure returns the fail-safe output
  (risk 32767, level INVALID, speed limit `v_invalid`, or 0 for a bad configuration), so a rejected frame never looks safe.
- **Valid frames:** time-to-collision (capped at 60 s) and stopping distance (`ve^2 / 2a` plus the reaction distance).
  From them a distance risk and a time risk; `risk_q15` is the larger of the two. Four levels map to four speed limits.
- **Maximum safe speed:** from the free distance, using an integer square root and a rounding that stays conservative
  (the braking term is rounded up, so it never allows a stop that needs more distance than is available).
- **Three implementations must agree bit for bit:** the Python golden model, the C++ core shared by `riskd` and HLS, and
  the HLS kernel (evidence under Risk engine and FPGA below).
- **Limits of the model** (from risk_spec.md): one obstacle, straight-line approach, constant deceleration. A research
  prototype, not certified.

## Risk engine and FPGA

One fixed-point specification, three implementations (Python, C++, HLS) required to agree bit for bit: 10,096
equivalence vectors with 0 errors, and 1125 frames over QNX IPC with 0 mismatches. C synthesis for an Artix-7
xc7a100t: II = 1, 21,213 LUT (33%), 20 DSP, estimated clock 6.603 ns against an 8 ns target. These are synthesis
estimates; nothing has run on an FPGA board.

## Limits

- **Mostly a virtual machine.** Most results are QEMU (TCG, later KVM) on a Windows/WSL2 host. The Raspberry Pi 4
  results are n = 10 per fault case (140 captures; an earlier n = 3 set is kept as history), one `approach` run and one soak on each of two builds, all over Wi-Fi SSH. No real-time claim
  beyond the captures. This is a research prototype and claims compliance with no standard.
- **`drive_sim` is a software model of a deadman**, and it would not catch a loop that keeps pulsing while wedged.
  The ESP32-S3 deadman is real hardware but its output was never connected to an actuator or relay.
- **The two board sets differ.** Set 1 went through QEMU serial passthrough, set 2 through the Pi's mini UART. The
  set-1 false trip, the 87.9 ms keepalive gap and the reset on port close did not appear in set 2, and the cause of
  the differences is not established. `stack_stop` is not an OS freeze; no real freeze or kernel loss was tested on the
  Pi. The board itself failing is not covered.
- **Unexplained safety trips.** **10 in 2,769 captures**, all in the fail-safe direction: TCG 8 of 630, KVM 2 of 1,776,
  Pi 0 of 363. Basis: the `faults_*_summary.txt` headers (36 sets; excludes soaks, sensor sets, ESP32 runs and
  standalone reproducers; [totals](results/repeats/faults_totals.txt), `scripts/repeat_totals.py`). The TCG 8 are 4 of 430,
  2 of 80 and 2 of 70; the two KVM trips are 1 of 420 (final 30-pass set) and 1 of 60 (latch-fix regression), both a
  freeze-`motiond` run that tripped before its injection. A stall of the whole guest is suspected, not proven.
- **QNX kernel shutdown on SIGSTOP (open, serious).** Six kernel shutdowns so far (1 TCG, 5 KVM, none on the Pi), all at the same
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
- **CPU load.** Until 2026-12-11 four busy loops at SCHED_FIFO priority 50 stopped `safetyd` for the whole 10 s load, because pulses lowered its watchdog loop to priority 10. With fixed-priority channels the software stop now takes 80-92 ms under loads at 50 and 56 (10 runs each, Pi 4, [summary](results/esp32/esp32_20261211-042619_summary.txt)). Still open: gaps up to 54.5 ms in the keepalives to the board under load (timeout 100 ms, cause unknown); loads at 60-61 unmeasured; at 62-63 on every core only the external board acts ([summary](results/esp32/esp32_20261211-031613_summary.txt)), and its output pin is not connected.
- `motiond`'s deadline-miss counter measures from the actual wake time, so "0 misses" holds only for runs that were not stalled.
- The other load tests used CPU burners and a telemetry flood that left at least one CPU free or ran at low priority.
- The Pi has 4 cores and the stress cases were chosen for the virtual machine's 2.

## Limits and next steps

| Limit | What it means | Next step |
|---|---|---|
| `drive_sim` is a software model | The "output goes to zero" lines are a process, not a motor driver; it would not catch a loop that keeps pulsing while wedged. | Wire a real relay or drive and repeat the actuator-fault cases. |
| No real actuator | Nothing physical was ever moved or stopped. | Run against one real actuator on a bench, current-limited. |
| Replayed sensors | The risk engine saw recorded distance files, not a live sensor, and no real plant dynamics. | Feed one live range sensor and compare the response with the replay. |
| Unexplained kernel shutdowns | 6 QNX guest kernel shutdowns (1 TCG, 5 KVM, none on the Pi) right after SIGSTOP, same instruction; cause not found; a standalone reproducer did not reproduce them. | Collect a kernel dump and report it to QNX; until then treat freeze tests as able to lose the guest. |
| One stuck process | On the Pi, one stopped process in a standalone program ignored SIGKILL (1 of 7 variant runs). | Capture kernel state when it recurs; check with QNX whether it is expected. |
| No learned AI component | The risk engine is a fixed physics model with hand-set thresholds; nothing adapts to data, and it cannot recognise objects or classify anything. | Any learned planner or perception would sit above this layer as an untrusted source (see Future work); none is built. |
| Load at priority 62-63 on all cores | No software layer runs; only the unconnected ESP32 board tripped (10 of 10 at priority 63, 101 / 112 / 124 ms). Priorities 60-61 unmeasured. | Wire the board's output to the drive enable. |
| Deadline-miss counter | Counts from the actual wake time, so a stalled run can report 0 misses. | Count a release later than one period as a miss. |
| No Linux baseline | No comparison with a Linux (for example PREEMPT_RT) build of the same stack. | Build the stack on Linux and run the same fault set. |
| Pi results over Wi-Fi SSH, n = 10 | Pi fault figures are a small sample and the link is not a deterministic console. | Run n = 30 per case with a wired or serial console. |
| Pi timings taken over Wi-Fi | The host-to-Pi link was Wi-Fi; the Wi-Fi driver's interrupts may add jitter to the Pi timings (not measured separately). | Repeat with a wired or serial console. |
| ESP32 output pin not connected | The board decides to trip (10 of 10 in the runs), but its enable output drove nothing. | Connect the pin to a relay or the drive enable and measure the real stop. |

## Future work

- **Raspberry Pi 4:** the fault set at n = 30 per case instead of 10, a CPU-load run, and a real
  OS freeze or kernel-loss test with the board attached.
- **ESP32-S3 external deadman:** wire the output to something that stops, find the cause of the set-1 false trip, test a
  killed `actuatord` and a lost serial link with the board.
- **Runtime assurance under ROS 2 or AI planners:** keep this stack as the independent layer that bounds and stops the
  speed command, with the planner as an untrusted source above it. Nothing of this is built or tested.
- Reconnect logic, so a lone restarted service can rejoin without a stack restart.
- Authentication of the latch release and of operator commands.

## What real safety-standard work would need

This project makes no compliance claim and was not assessed against any standard. Work toward a standard for a real
robot would start with a hazard analysis and a safety requirements specification that the thresholds here are traced
back to (they are engineering choices today), a safety case with independent assessment, a development process with
requirements traceability, coverage and tool qualification, a qualified operating-system and hardware platform, and
validation on the real plant and sensors with measured, not emulated, timing. A certified runtime would also need the
open issues above (kernel shutdowns, the unexplained trips) explained, not just counted.

## Screenshots, demo and team

A workbench screenshot (host processes with a simulated plant, not QNX):

![interactive](results/workbench/interactive_dark.png)

- Demo video: not recorded yet.
- Team: solo entry by Vakkalagadda Tanush Pavan (HUNT-001).
