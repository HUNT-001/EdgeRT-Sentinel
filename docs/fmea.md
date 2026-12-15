# Failure modes and effects

Scope and labels. There is no severity or likelihood scoring and no compliance claim.

- **Virtual machine (QEMU/KVM, x86_64):** most rows. Times are from a virtual machine, not target-hardware timing.
- **Raspberry Pi 4 (4 GB), measured over Wi-Fi SSH:** n = 10 per fault case, a small sample and not a distribution (section below).
- **ESP32-S3 external deadman:** a real board, in two sets of runs (sections below).
- **`drive_sim` is a software model** of a hardware deadman, not hardware. Its "drive" times are the model's output.

Times are ms from injection, **min / median / max**, from [evidence.json](results/evidence.json). The generated table
below is from the fixed build (9cd0c37): [VM](results/repeats/faults_20261211-044646_summary.txt) (420 captures, none lost)
and [Pi 4](results/repeats/faults_20261214-184845_summary.txt) (139 captures, one job lost to a power cut). The detailed
rows further down, the input, concurrent and restart rows and ESP32 sets 1 and 2 were measured before the priority fix (builds older than 9cd0c37).

## Fault times, fixed build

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

## Process faults (KVM, n = 30; measured before the priority fix (builds older than 9cd0c37))

| Failure mode | Effect | Detecting mechanism | Measured (ms) | Evidence | Residual risk |
|---|---|---|---|---|---|
| motiond killed | no new commands; SAFE STOP latched | safetyd heartbeat watchdog (60 ms) | trip 44 / 56 / 67; zero applied 44 / 56 / 67; drive 44 / 56 / 67 | [final30](results/repeats/faults_20261205-final30_summary.txt) | depends on safetyd and actuatord being alive; no restart or reconnect |
| motiond frozen | same | same | trip 47 / 51 / 60; zero applied 47 / 51 / 60; drive 47 / 51 / 60 (n = 29) | [final30](results/repeats/faults_20261205-final30_summary.txt) | same; one capture had a trip 5.5 s before its injection and is not counted |
| safetyd killed | watchdog gone; actuatord latches, motiond follows; operator reset refused | actuatord supervisor pulse timeout (100 ms) | detect 82 / 94.5 / 106; zero applied 82 / 94.5 / 106; drive 82 / 94.5 / 106; controller leaves NORMAL 176 / 185 / 196 | [final30](results/repeats/faults_20261205-final30_summary.txt), [reset refused, 1 run](results/runtime/qnx_reset_refusal_20261203-021639_stack.txt) | no reconnect to a restarted safetyd; stack restart needed |
| safetyd frozen | same | same | detect 82 / 93.5 / 111; zero applied 82 / 93.5 / 111; drive 82 / 93.5 / 111; controller leaves NORMAL 163 / 185 / 196 | [final30](results/repeats/faults_20261205-final30_summary.txt) | same; refused reset with a frozen safetyd is host-tested only |
| actuatord killed | **no software can apply a new speed**; motiond latches SAFE STOP (ACTUATOR_TIMEOUT) | motiond (5 failed calls); drive deadman (100 ms) | controller 181 / 187 / 194; drive 77 / 88.5 / 111; no actuator command possible | [final30](results/repeats/faults_20261205-final30_summary.txt) | **needs a hardware deadman**; `drive_sim` is only a model |
| actuatord frozen | same | same | controller 181 / 186.5 / 204; drive 81 / 94 / 111; no actuator command possible | [final30](results/repeats/faults_20261205-final30_summary.txt) | same; a loop that keeps refreshing while wedged would not be caught |
| riskd killed | no risk result; SAFE STOP | motiond timed call (10 ms), then 10 unhealthy cycles | controller leaves NORMAL 80 / 84 / 94; zero applied 182 / 184 / 200; drive 182 / 184 / 200 | [final30](results/repeats/faults_20261205-final30_summary.txt) | up to about 200 ms before zero speed, by policy |
| riskd frozen | same | same (worker thread bounds the call) | controller leaves NORMAL 80 / 85 / 95; zero applied 180 / 186 / 200; drive 180 / 186 / 200 | [final30](results/repeats/faults_20261205-final30_summary.txt) | same; jobs have been lost right after SIGSTOP (see kernel shutdown) |
| telemetryd killed | events lost, no control effect | counted (`tele_failed` 120 in every run); not a safety fault | none (30 runs, no state change, 0 deadline misses) | [final30](results/repeats/faults_20261205-final30_summary.txt), [loss count, 1 run](results/runtime/qnx_fault_kill_telemetryd_20261202-015202_stack.txt) | loss of the record; batching can lose up to 20 ms of events at process exit |
| telemetryd frozen | same | same | none (30 runs, no state change, 0 deadline misses) | [final30](results/repeats/faults_20261205-final30_summary.txt), [loss count, 1 run](results/runtime/qnx_fault_freeze_telemetryd_20261202-015224_stack.txt) | same |

## Input faults (KVM, n = 30; measured before the priority fix (builds older than 9cd0c37))

Times are ms from the scripted fault onset ([summary](results/repeats/sensor_kvm_final30_summary.txt)).

| Failure mode | Effect | Detecting mechanism | Measured (ms) | Evidence | Residual risk |
|---|---|---|---|---|---|
| Sensor stale (old timestamp) | DEGRADED, then SAFE STOP | input age > 100 ms for 10 cycles (SENSOR_STALE) | SAFE STOP 180 / 180 / 181; zero applied 180 / 180 / 181 | [sensor set](results/repeats/sensor_kvm_final30_summary.txt) | a wrong but fresh timestamp is not detected |
| Sensor dropout, then recovery | DEGRADED, then SAFE STOP; no return to NORMAL recorded after frames resumed | input age | leaves NORMAL 79 / 80 / 81; SAFE STOP 259 / 260 / 261 (from the first missing frame) | [sensor set](results/repeats/sensor_kvm_final30_summary.txt) | a dropout shorter than the limits only degrades |
| Invalid frames, 100 ms burst (the scenario tested) | **DEGRADED only, no SAFE STOP**; back to NORMAL about 580 ms later | risk core rejects the frames (RISK_INVALID) | DEGRADED 0 / 0 / 1; NORMAL again 579 / 580 / 581 | [sensor set](results/repeats/sensor_kvm_final30_summary.txt) | a short burst only limits speed (DEGRADED limit, [safety_policy.md](safety_policy.md)). Invalid input lasting 10 control cycles latches SAFE STOP by the controller rule (unit-tested; no QNX capture of that case). The capture's final SAFE STOP is SENSOR_STALE after the replay ends. A plausible wrong value passes |
| Low confidence | SAFE STOP | risk response not usable (RISK_INVALID) | SAFE STOP 180 / 180 / 181; zero applied 179 / 180 / 180 | [sensor set](results/repeats/sensor_kvm_final30_summary.txt), [capture](results/runtime/qnx_low_confidence_20261201-125051_stack.txt) | depends on the sensor reporting its confidence honestly; one sensor, no cross-check |

## Concurrent faults (TCG emulation, 2026-12-03; measured before the priority fix (builds older than 9cd0c37))

10 runs each, [summary](results/repeats/faults_20261203-045716_summary.txt). Times are from the first injection. Not repeated on KVM.

| Failure mode | Effect | Detecting mechanism | Measured (ms) | Evidence | Residual risk |
|---|---|---|---|---|---|
| riskd killed + motiond delayed 80 ms | SAFE STOP | safetyd watchdog | trip 46 / 53.5 / 65; zero applied 48 / 56 / 67; drive 48 / 57 / 68 | [concurrent](results/repeats/faults_20261203-045716_summary.txt) | only this pairing and delay tested |
| safetyd + actuatord killed | no software left to apply a stop | drive deadman only | drive 142 / 155 / 159 (n = 9) | [concurrent](results/repeats/faults_20261203-045716_summary.txt) | **rests entirely on the deadman**; the 10th run had stopped earlier on an unexplained trip |
| safetyd + actuatord frozen | same | drive deadman only | drive 145 / 158 / 258 | [concurrent](results/repeats/faults_20261203-045716_summary.txt) | same |

## Restart

Rows here were measured before the priority fix (builds older than 9cd0c37).

| Failure mode | Effect | Detecting mechanism | Measured | Evidence | Residual risk |
|---|---|---|---|---|---|
| actuatord, safetyd and motiond restarted after a stop | restarted stack stays stopped until operator reset | start marker, REARM_PENDING | drove before reset: 10 / 10 without it, 0 / 10 with it (TCG) | [without](results/repeats/faults_20261203-053319_summary.txt), [with](results/repeats/faults_20261203-052446_summary.txt) | marker in RAM, not a non-volatile latch; off in the bare binaries and the workbench |
| operator reset while actuatord refuses the release | safetyd stays tripped; operator is told REJECTED (before the fix of 2026-12-06 it was told OK while the actuator stayed latched) | actuatord answers RELEASE_REFUSED; safetyd accepts only a matching ack | one QNX check on KVM; 60-capture regression | [latch check](results/runtime/qnx_latch_20261206-173115.txt), [safety_policy.md](safety_policy.md) | a refusal is only as good as the supervisor-pulse test behind it |
| one server restarted alone | clients never use it again | none; the dead connection acts as a failed server | not measured | [safety_policy.md](safety_policy.md) | no reconnect; recovery needs a stack restart |

## Guest and kernel

| Failure mode | Effect | Detecting mechanism | Measured | Evidence | Residual risk |
|---|---|---|---|---|---|
| Whole guest stalls briefly (suspected) | fail-safe trips with no injected cause | safetyd / actuatord timeouts | **10 unexplained trips in 2,769 captures** (TCG 8 of 630, KVM 2 of 1,776, Pi 0 of 363; basis: the `faults_*_summary.txt` headers of 36 sets, excluding soaks, sensor sets, ESP32 runs and standalone reproducers; [totals](results/repeats/faults_totals.txt)). Breakdown: TCG 4 of 430, 2 of 80, 2 of 70; KVM 1 of 420 and 1 of 60 (both a freeze-motiond run, before its injection); Pi 0 of 42 (n = 3), 0 of 140 (n = 10) and 0 of 139 (n = 10, fixed build; one job lost to a power cut, `freeze telemetryd` n = 9). The fixed-build KVM sets add 0 of 503 | [TCG 30-pass](results/repeats/faults_20261202-repeat30_summary.txt), [stress](results/repeats/faults_20261203-041521_summary.txt), [concurrent and recovery](results/repeats/faults_20261203-045716_summary.txt), [KVM final30](results/repeats/faults_20261205-final30_summary.txt), [KVM regression](results/repeats/faults_20261206-132710_summary.txt), [Pi n = 3](results/repeats/faults_20261206-234649_summary.txt), [Pi n = 10](results/repeats/faults_20261210-022043_summary.txt) | cause not proven; nuisance stops |
| CPU load on all cores below the stop path (4 busy loops, SCHED_FIFO 50 and 56, 10 s, Pi 4) | `motiond` starved | `safetyd` heartbeat watchdog; `actuatord` applies the stop | drive output 0 at 80 / 86.5 / 91 (priority 50) and 84 / 87.5 / 92 (priority 56) after load start, 10 / 10 each | [summary](results/esp32/esp32_20261211-042619_summary.txt) | keepalive gaps up to 54.5 ms of 100 in 10 of 20 runs, cause unknown. Before the 2026-12-11 priority fix `safetyd` did not run until the load ended ([summary](results/esp32/esp32_20261210-232640_summary.txt)) |
| CPU load at or above the stop path (SCHED_FIFO 62-63 on all cores) | no software layer runs during the load; drive output holds its last value | **only the external ESP32 deadman**, 10 / 10 at priority 63 | board trip 101 / 112 / 124 after load start | [summary](results/esp32/esp32_20261211-031613_summary.txt) | **open**: board output not connected; priorities 60-61 unmeasured |
| Guest freeze (virtual machine stopped) | every process stops, `drive_sim` included | **none inside the guest**; the external ESP32 deadman tripped 10 / 10 | board silence at trip 100.001 / 100.002 / 100.008 ms | [board runs, set 1](results/esp32/esp32_20261206-034903_summary.txt) | the board's output drives nothing yet; a **real OS freeze on the Pi was not tested** |
| QNX kernel shutdown | same | **none inside the guest** | 6 occurrences (1 TCG, 5 KVM, none on the Pi), same instruction, after SIGSTOP; a standalone program (no EdgeRT code) did not reproduce it in 120,000 SIGSTOP cycles | [first four](results/repeats/kernel_shutdowns_to_20261204.txt), [fifth](results/repeats/kernel_shutdown_20261204-192511.txt), [safety_policy.md](safety_policy.md) | **uncovered by anything inside the guest**; cause unknown; not tested with the board |

## ESP32-S3 external deadman

**Three batches on the fixed build (9cd0c37), Pi mini UART, 10 armed runs per case, 2026-12-14** ([1](results/esp32/esp32_20261214-222237_summary.txt), [2](results/esp32/esp32_20261214-224002_summary.txt), [3](results/esp32/esp32_20261214-225646_summary.txt)). Output pin not connected.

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

**Earlier sets 1 and 2, measured before the priority fix (builds older than 9cd0c37):**

A real ESP32-S3 holds an enable output (GPIO4) only while `drive_sim` keeps sending keepalives, and latches after 100 ms
without a valid one ([notes](../hw/esp32_deadman/README.md)). Two sets of 40 runs, 10 per case, 40 of 40 armed in each.
Common limits:

- **The enable output was not connected to anything.** The evidence is the board's own report lines, so these rows show
  what the board decides, not that anything stops.
- `drive_sim` is a software model. It sends keepalives only while its own deadman is healthy, so a frozen `actuatord`
  is seen in two steps (its 100 ms, then the board's 100 ms).
- "Injection to trip" mixes two clocks (target and board); the board-clock silence is the exact figure.
- One channel, no output feedback, no self-test: the board itself failing is **not covered**, and a lost serial link was
  not tested.

**Set 1, 2026-12-06: serial line through QEMU passthrough** (board on a USB-UART adapter; the rest of the stack in a QNX
virtual machine under KVM; [summary](results/esp32/esp32_20261206-034903_summary.txt)).

| Failure mode | Effect | Measured | Residual risk |
|---|---|---|---|
| Guest stopped (QEMU monitor) | board trips and stays latched until a BOOT press | 10 / 10 tripped after 100.001 / 100.002 / 100.008 ms of board-clock silence | a stopped virtual machine only |
| actuatord frozen | same, in two steps | 10 / 10 tripped; injection to trip 144 / 163 / 183 ms | actuatord killed was not tested with the board |
| drive_sim killed (serial port closes) | **board resets** and comes up latched | trip **not measured** (reset 10 / 10) | the trip record is lost; cause of the reset unverified (DTR/RTS auto-reset suspected, [reset test](results/esp32/reset_test_20261206-041716_summary.txt)) |
| Healthy run, late keepalives | **false trip** (stop with no fault) | no trip in 10 healthy runs; largest gap 52.5 / 61.8 / 87.9 ms against 100 ms; **1 false trip in the 40 armed runs**, about 1.6 s before its injection | margin about 12 ms; cause unknown |

**Set 2, 2026-12-07: Raspberry Pi 4 mini UART** (`/dev/ser1`, GPIO14/15, TX/RX/GND only, no DTR/RTS wire; the whole stack
on the Pi, measured over Wi-Fi SSH; [summary](results/esp32/esp32_20261207-045133_summary.txt)). Link test without a button
press: 1000 keepalives counted by the board, 0 bad, 25 of 25 report lines well-formed ([link test](results/esp32/link_test_20261207_summary.txt)).

| Failure mode | Effect | Measured | Residual risk |
|---|---|---|---|
| Healthy run | no stop | 0 / 10 false trips; largest gap 32.3 / 36.4 / 41.9 ms against 100 ms | no CPU load during the runs; the set-1 false trip did not recur, cause still unknown |
| actuatord frozen | board trips, latched | 10 / 10 tripped; injection to trip 169 / 179 / 190 ms; none before the injection in 30 armed fault runs | actuatord killed was not tested with the board |
| drive_sim killed | board trips, latched | 10 / 10 tripped; injection to trip 81 / 89 / 98 ms; board reset after the kill 0 / 10 | none of the set-1 reset seen on this wiring (0 / 7 resets when the Pi closed the port, [reset test](results/esp32/pi_reset_test_20261207_summary.txt)) |
| **stack_stop**: every process stopped with SIGSTOP for 8 s | board trips, latched | 10 / 10 tripped after 100.001 / 100.002 / 100.009 ms of board-clock silence; latched until the next press 10 / 10 | **not an OS freeze**: the kernel keeps running. Run 4: a BOOT press about 8.8 s after the trip re-armed the board, so its latch was judged only up to that press |

## Raspberry Pi 4 (4 GB), measured over Wi-Fi SSH

Fault times on the fixed build are in the table at the top. The rows below were measured before the priority fix (builds older than 9cd0c37).

QNX 8.0 on the board, controlled from the host over Wi-Fi SSH ([bring-up notes](rpi_bringup.md)). **n = 10 per fault case**:
a small sample, not a distribution. Times are ms from injection on the target clock, build with the latch-release fix,
140 captures, none lost, 0 unexplained trips ([summary](results/repeats/faults_20261210-022043_summary.txt)). The run was interrupted and resumed: the host-to-Pi Wi-Fi was interrupted when the phone hotspot turned off (the Pi stayed up) and repeat 10 ran in a second session on the same Pi boot (see the note in the summary). The earlier n = 3 set ([summary](results/repeats/faults_20261206-234649_summary.txt)) agrees in every final state. `drive_sim`
is a software model here too.

| Failure mode | Measured (ms, min / median / max) | Residual risk |
|---|---|---|
| motiond killed ; frozen | trip and zero applied 56 / 56 / 57 ; 51 / 58 / 60 | as on the virtual machine |
| safetyd killed ; frozen | supervisor lost, zero applied 91 / 102 / 104 ; 90 / 98 / 104 | as above |
| actuatord killed ; frozen | controller leaves NORMAL 150 / 152 / 153 ; 162 / 163 / 165; drive 88 / 89 / 100 ; 92 / 97 / 104 | **needs a hardware deadman**; `drive_sim` is only a model |
| riskd killed ; frozen | controller leaves NORMAL 51 / 52 / 53 ; 49 / 52 / 53; zero applied 191 / 192 / 193 ; 189 / 192 / 193 | up to about 200 ms before zero speed, by policy |
| telemetryd killed ; frozen | no state change, 0 deadline misses | loss of the record |
| Sensor stale ; low confidence | SAFE STOP 180 / 180 / 180 for each, from the scripted onset (earlier n = 3 sensor set; the n = 10 set confirms SAFE STOP in 10 of 10 but has no onset timing; [summary](results/repeats/sensor_pi4_20261206_fixed_summary.txt)) | as on the virtual machine |
| Sensor dropout | SAFE STOP 260 / 280 / 280 from the first missing frame (same earlier n = 3 sensor set) | event times are on the 20 ms control-cycle grid |
| Invalid frames, 100 ms burst | DEGRADED only, no SAFE STOP; back to NORMAL at 580 / 580 / 580 (same earlier n = 3 sensor set) | a short burst does not stop |
| Healthy runs | `approach`: 476 cycles, 0 deadline misses, max lateness 573 µs. That run and a 10-minute soak (30075 cycles, 0 misses, max lateness 565 µs) were on the build before the latch-release fix. A second 10-minute soak, on the fixed build: 30075 cycles, 0 misses, max lateness 993 µs ([summary](results/pi4/run_20261207-062608_summary.txt)) | one board; single runs, so no claim about the difference between the two soaks |
| Kernel shutdown on SIGSTOP | none in the 129 SIGSTOP (freeze) captures of the four Pi fault sets (15 + 15 + 50 + 49; `freeze telemetryd` n = 9 in the last, one job lost to a power cut; both Pi reboots of that day were power cuts reported by the operator, not kernel shutdowns). Standalone reproducer (no EdgeRT code): no shutdown in seven variant runs, about 125,000 cycles ([first](results/repro/kstop_20261207-063659_summary.txt), [rerun](results/repro/kstop_20261207-065821_summary.txt)) | says nothing about the rate; the x86_64 shutdowns were rare |
| Stopped process ignores SIGKILL (standalone reproducer, no EdgeRT code) | 1 of 7 variant runs, at cycle 5,291; the process stayed STOPPED and the kernel stayed up; the same variant completed on rerun ([process state](results/repro/kstop_20261207-063659_stuck_process.txt)) | cause unknown |
| Whole-OS freeze or kernel loss | **not tested on the Pi**; `stack_stop` above is not that | the board's trip on a real freeze is unshown |
| Board or power failure | a soak attempt was cut off by a power loss and produced no result | not covered |
