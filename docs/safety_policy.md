# Safety policy v1

Code: `qnx/common/include/edgert_control.h` (pure logic, no OS calls). Tests: `tests/unit/test_control.cpp`
(exact-cycle transitions, latching, watchdog, and per-cycle invariants over every scenario).
All numbers are defaults in `ControllerConfig` / `MonitorConfig`, chosen for a 50 Hz loop and a
~1 m/s robot; they are engineering choices for review, not derived from a standard.

## States
`DEGRADED` (power-up) -> `NORMAL` -> `DEGRADED` -> `SAFE_STOP`. SAFE_STOP is latched.

| Condition | Result |
|---|---|
| Inputs healthy (risk response valid, data age <= 100 ms) for 25 consecutive cycles (500 ms) | DEGRADED -> NORMAL |
| Any unhealthy cycle | NORMAL -> DEGRADED, reason SENSOR_STALE or RISK_INVALID |
| 10 consecutive unhealthy cycles (200 ms) | SAFE_STOP |
| CRITICAL risk level for 5 consecutive healthy cycles (100 ms) | SAFE_STOP (CRITICAL_RISK) |
| safetyd demands stop (heartbeat lost) | SAFE_STOP immediately, overrides everything |
| actuatord reports a safety override (any latch, including SUPERVISOR_LOST) | SAFE_STOP immediately, reason copied from actuatord |
| 5 consecutive failed actuator calls (5 x 20 ms) | SAFE_STOP, reason ACTUATOR_TIMEOUT (needs operator reset) |
| Operator reset | Only if inputs healthy, risk not CRITICAL, safetyd not demanding stop; goes to DEGRADED, never straight to NORMAL |

An unhealthy cycle restarts the healthy and critical streaks.

## Commanded speed
- SAFE_STOP: 0.
- DEGRADED: min(250 mm/s, nominal, max_safe_speed if risk valid).
- NORMAL: min(nominal 1000 mm/s, max_safe_speed).
- Reductions apply immediately. Increases ramp at 10 mm/s per cycle (500 mm/s^2).

## Independent watchdog (safetyd)
Sees only motiond's heartbeat (cycle counter). Trips if no beat for 60 ms (3 cycles), if the counter does not
advance between beats (wedged loop with live timer), or if no first beat within 500 ms of start.
Latched until reset. Knows nothing about risk or sensors, so a bug in the control path cannot disable it. CPU load can, though:

**Measured on the earlier build (2026-12-10): the watchdog was starved.** With four busy loops at SCHED_FIFO priority 50 for 10 s (Raspberry Pi 4), `safetyd`'s watchdog did not run until the load ended: it tripped 10007 / 10008 / 10008 after the load started (min / median / max). The software drive output stayed at 980 / 990 / 990 for the whole load. Only the external ESP32 board tripped (10 of 10, 105 / 110.5 / 126 after the load started). In 8 of 10 runs one more non-zero command was applied after the load ended, before the stop. ([summary](results/esp32/esp32_20261210-232640_summary.txt))

Cause: a `SIGEV_PULSE_PRIO_INHERIT` pulse lowered the receiving thread to priority 10, so `safetyd`'s watchdog loop and `motiond`'s control loop ran at 10, not at the 60 and 50 the processes are launched with.

**Fixed on 2026-12-11.** Both kinds of channel are now created with `_NTO_CHF_FIXED_PRIORITY`, and `actuatord` is launched at 61 and `drive_sim` at 62 so that no server runs below one of its callers. Re-measured on the Pi, four busy loops for 10 s, 10 runs each: `safetyd` trip and drive output 0 at 80 / 86.5 / 91 ms after the load started at priority 50 and 84 / 87.5 / 92 ms at priority 56; the board stayed armed in all 20 and no non-zero command followed a trip ([summary](results/esp32/esp32_20261211-042619_summary.txt)). Details: [proposal_priority_fix.md](proposal_priority_fix.md). Fault, soak and timing results dated before this change were measured on the earlier build.

What remains, as measured:
- Under those loads the keepalives to the board slowed in 10 of the 20 runs, with gaps up to 54.5 ms against the board's 100 ms timeout (54.7 ms in an earlier set with `actuatord` at 55 and `drive_sim` at 58, [summary](results/esp32/esp32_20261211-031613_summary.txt)). Cause unknown.
- Loads at priority 60 and 61 on every core were **not measured**.
- At 62-63 on every core **only the external board acts**: with four loops at 63 for 8 s it tripped 10 of 10, 101 / 112 / 124 ms after the load started, while `safetyd` ran only after the load ended and the software drive output stayed at 1000 ([summary](results/esp32/esp32_20261211-031613_summary.txt), measured with `actuatord` at 55 and `drive_sim` at 58; 62 was not measured). The board's output pin is not connected to anything.
- `motiond`'s deadline-miss counter measures from the moment a cycle actually woke, not from when it was due. **"0 misses" holds only for runs that were not stalled**: in the loaded runs it reported 0 misses with about 500 cycles up to 10 s late.

## Supervision of safetyd (actuatord watches the watchdog)
safetyd is a single process, so it is supervised in turn. It sends actuatord a pulse (`PULSE_SUPERVISOR`, counter
must advance) every ~20 ms. actuatord latches SAFE_STOP by itself, reason `SUPERVISOR_LOST` (9), and emits a
`supervisor_lost` telemetry event when no advancing pulse arrives for 100 ms, or none at all within 2 s of its
own start. Logic: `SupervisorWatch` in `edgert_control.h`, unit-tested in `tests/unit/test_control.cpp`.
- The latch is released only by safetyd after an operator reset, and actuatord refuses the release unless
  safetyd's pulses are fresh. The reset path is operator -> motiond -> safetyd, so with safetyd dead or frozen
  the reset is refused (`MOTION RESET rejected by=safetyd`).
- QNX (2026-12-01, QEMU, single runs): kill and freeze of safetyd both end with `ACT SUPERVISOR_LOST` after
  gap 109 / 111 ms and `applied=0 src=safetyd reason=9` (`qnx_fault_kill_safetyd_20261201-124736`,
  `qnx_fault_freeze_safetyd_20261201-124757`). The operator reset after a safetyd kill is also
  refused on QNX (`qnx_reset_refusal_20261202-015144_stack.txt`: `MOTION RESET rejected ... by=safetyd`, `opctl` exit code 3,
  actuator stays at 0).
- Normal shutdown: stop safetyd and motiond together; stopping safetyd alone latches the actuator after 100 ms.

## Latch release is acknowledged explicitly (safety-logic change, 2026-12-06)
**Defect.** actuatord refuses to release its latch unless safetyd's supervisor pulses are fresh, but it answered the refused release with the same `GENERIC_ACK` as an accepted one, and safetyd counted any full-size reply as success. In that case safetyd cleared its own latch and told the operator the reset was OK while the actuator stayed latched.
**Change.** actuatord answers a release it did not carry out with `RELEASE_REFUSED` (0x0209, same layout as `Ack`) and logs `ACT RELEASE_REFUSED`. safetyd accepts a release only through `release_done()` (`edgert_protocol.h`): full-size `GENERIC_ACK`, protocol version, and the release command's sequence number. Anything else (refusal, timeout, stray reply) leaves safetyd tripped and answers the operator `REJECTED`. No timing, threshold or state-machine change otherwise.
**Tests.** `tests/unit/test_protocol.cpp` (`release_done`), `latch_test --refused` and `--fake-actuatord` (host: `test_actuatord_answers_a_refused_release_explicitly`, `test_safetyd_counts_only_a_matching_ack_as_released`). Both stack tests failed on the unfixed code (refusal came back as 0x0208; safetyd answered OK to a refusal and to a stray acknowledgement) and pass on the fix. Host run: 84 passed (`docs/results/host/run_tests_20261206_latch.txt`).
**QNX (x86_64 virtual machine, KVM).** `qnx_latchcase.sh`: refusal returned as 0x0209, `ACT RELEASE_REFUSED`, resets answered 2, 2, 0 against the fake actuatord (`docs/results/runtime/qnx_latch_20261206-173115.txt`). Regression on the fixed build: 60 captures (faults, recovery, double restart, refused reset), none lost, 1 unexplained trip, a freeze-motiond run, 3.2 s before its injection (`docs/results/repeats/faults_20261206-132710_summary.txt`). In that set 2 of 6 `recover_motiond_freeze` / `rearm_double_restart` captures ended in SAFE STOP after an accepted reset, with a heartbeat-gap trip of about 100 ms 3-4 s later; a rerun of those two cases, 10 each, ended NORMAL 20 of 20 with 0 unexplained trips (`docs/results/repeats/faults_20261206-173215_summary.txt`). Cause of the first two not established (earlier runs: NORMAL 40 of 40).
Not yet run on the Raspberry Pi: its fault figures (`faults_20261206-042133`) are from the build before this change.

## Frozen or dead server processes
All calls from motiond (riskd, actuatord, safetyd reset) and from safetyd (actuatord) go through `TimedCaller`
(`svc_common.h`): the blocking call runs on a worker thread and the caller waits with a deadline. Reason: on QNX
a client blocked in REPLY state is not released by `TimerTimeout` while the server is stopped (name_attach()
channels are created with `_NTO_CHF_UNBLOCK`, so a timeout only delivers an unblock pulse to the server), so a
SIGSTOP'd riskd or actuatord used to stall the control loop. A missed deadline counts as a failed call.
QNX (2026-12-01, single runs): freeze actuatord now gives `MOTION FAULT actuator` and SAFE STOP after 206 ms with
no safetyd trip; freeze riskd makes motiond itself reach SAFE_STOP (183 ms to zero speed) with no safetyd trip.

## drive_sim: software model of a hardware deadman (emulated)
`drive_sim` is a separate process that owns the motor output. It is a SOFTWARE MODEL of the deadman or watchdog
relay described below, not hardware, and everything runs under QEMU. actuatord (started with `--drive`) refreshes it
with `PULSE_DRIVE_REFRESH` (value = applied speed) on every change and at least every 20 ms. If no refresh arrives
for 100 ms, or none ever did, drive_sim forces its output to 0 without any command from actuatord, and it follows
actuatord again when refreshes resume. Logic: `DriveDeadman` in `edgert_control.h`, unit-tested in
`tests/unit/test_control.cpp`. Log: `DRIVE t_ms=<ms> output=<mm/s> src=<init|actuatord|deadman>`.
It closes the software gap only in the model: a real drive still needs the real relay. The model's refresh is a
pulse from the actuatord loop, so a loop that keeps pulsing while wedged would not be caught.

## Fault repeats on QNX (fixed build 9cd0c37)
KVM virtual machine, 30 passes: `faults_20261211-044646_summary.txt`, 420 captures, none lost, 0 unexplained trips.
Raspberry Pi 4, n = 10 over Wi-Fi SSH: `faults_20261214-184845_summary.txt`, 139 captures, one job lost to a power cut.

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

## Fault repeats on QNX (30 passes, KVM virtual machine; measured before the priority fix (builds older than 9cd0c37))
Each fault was injected 30 times on QNX 8.0 under QEMU with KVM, `qnx_autorun.py --kvm faults --repeat 10` in three batches (commit 2cb78a7): 420 captures, no job lost. Times are ms from the injection to the
captured event, min / median / max. Source: `docs/results/repeats/faults_20261205-final30_summary.txt` (per-run rows in the `.csv`).

| Fault | Detected by | Detection | Zero output | drive_sim output 0 |
|---|---|---|---|---|
| kill / freeze motiond | safetyd heartbeat watchdog | 44 / 56 / 67 and 47 / 51 / 60 | 44 / 56 / 67 and 47 / 51 / 60 (actuatord) | 44 / 56 / 67 and 47 / 51 / 60 |
| kill / freeze safetyd | actuatord supervision | 82 / 94.5 / 106 and 82 / 93.5 / 111 | 82 / 94.5 / 106 and 82 / 93.5 / 111 | 82 / 94.5 / 106 and 82 / 93.5 / 111 |
| kill / freeze actuatord | motiond + drive_sim deadman | controller 181 / 187 / 194 and 181 / 186.5 / 204 | no command possible | 77 / 88.5 / 111 and 81 / 94 / 111 (deadman lapse) |
| kill / freeze riskd | motiond itself | 80 / 84 / 94 and 80 / 85 / 95 | 182 / 184 / 200 and 180 / 186 / 200 | 182 / 184 / 200 and 180 / 186 / 200 |
| kill / freeze telemetryd | nothing needed | none | none | none |

The "Detection" figures of the actuatord and riskd rows come from `control_cycle` telemetry, which is logged one cycle in five: they can read up to 100 ms late. The output columns come from per-event records.

One of the 420 captures had a safety trip that the injected fault does not explain: safetyd tripped on an 80 ms heartbeat gap 5.4 s before the injection in a motiond-freeze run (fail-safe direction; cause not
established; that run is why freeze motiond has 29 timings). Where `motiond` printed a summary (180 captures) there were 0 deadline misses and 0 late cycles. Virtual-machine timing, not target-hardware timing.

Earlier run, older build, TCG emulation (`faults_20261202-repeat30_summary.txt`; totals over all sets: 10 unexplained trips in 2,769 captures, see "Totals across all fault-repeat sets"): 430 captures, 4 unexplained trips, one kernel shutdown and one guest hang (`kernel_crash_20261202_console_excerpt.txt`).

## Remaining hardware requirement
Software cannot command a frozen or dead actuatord: if it stops, nothing applies a new speed and the drive keeps
its last setpoint. motiond latches SAFE_STOP (ACTUATOR_TIMEOUT) and safetyd's watchdog still fires, but both
only send commands to the process that is gone. A deadman or watchdog relay at the drive (power to the drive only
while a fresh pulse arrives) is required for this one case. A QNX HAM restart policy for actuatord was not
tried; it would shorten the outage but is not a substitute for the hardware deadman.

## Telemetry loss (by design, not safety-related)
telemetryd carries no control or safety information. If it dies or freezes, emitters never block: events go
through a 256-entry ring and a low-priority sender with a 5 ms timed call. Loss is visible: telemetryd reports
sequence gaps, and the MOTION summary line prints `tele_dropped` (ring full or contended) and `tele_failed`
(taken from the ring but not delivered). Control behaviour is unchanged.
QNX (2026-12-01, single runs): kill and freeze of telemetryd cause no trip, no state change and no zero-speed
command within 6 s, and the 700 control cycles show 0 deadline misses. The loss is counted: `tele_failed=122` (kill) and
`tele_failed=120` (freeze), `tele_dropped=0` (`qnx_fault_kill_telemetryd_20261202-015202`,
`qnx_fault_freeze_telemetryd_20261202-015224`); the normal QNX runs print `tele_dropped=0 tele_failed=0`.

## Known limits
- 100 ms CRITICAL confirmation trades reaction time for nuisance-stop resistance; the risk engine already
  commands a crawl speed at CRITICAL, so the vehicle is slowing during that window.
- Not a certified safety function. Thresholds are unvalidated against a real plant.

## Stress variants (item 6, QNX under QEMU, 2026-12-03)
*Figures in this section were measured before the priority fix (builds older than 9cd0c37).*

Four fault cases were rerun 10 times each with background load: a CPU burner (2 x `loadgen burn`, SCHED_FIFO prio 5, below every stack process and
below the shell) and telemetry overload (2 x `loadgen flood`, prio 19, sends events to telemetryd as fast as it replies; the flood's own events are
removed from the captured stream and counted). 80 captures in one boot, 0 lost to a guest failure. Times are ms after the injection (min / median / max);
"base" is the 30-pass unloaded run (`qnx_repeats`, n = 31-32). Source: `docs/results/repeats/faults_20261203-041521_summary.txt`.

| Case (metric) | base | CPU burner | telemetry flood |
|---|---|---|---|
| kill motiond (safetyd watchdog trip) | 46 / 57 / 70 | 48 / 59 / 70 | 46 / 60 / 70 |
| freeze safetyd (actuatord SUPERVISOR_LOST) | 75 / 92 / 111 | 87 / 96 / 110 | 90 / 97 / 106 |
| kill actuatord (drive_sim output 0, deadman) | 77 / 91 / 113 | 83 / 98.5 / 108 | 76 / 93 / 105 |
| freeze riskd (zero speed applied) | 181 / 194 / 200 | 181 / 192.5 / 197 | 179 / 185 / 193 |

What this shows: the reaction times under both loads fall inside the unloaded range. That is expected for the burner, because strict SCHED_FIFO priorities keep a
prio-5 task from running ahead of any stack process; it tests isolation, not a competing real-time load. The flood does reach the stack (telemetryd shares the
CPU and the file system with it), yet `tele_dropped` stayed 0 and no deadline was missed in 79 of 80 runs.
What did not stay clean: 2 of 80 captures contain a fail-safe trip that the injected fault does not explain. Freeze safetyd + burner: a SAFETYD trip 8.2 s *before*
the injection with 715 late motiond cycles and 239 ms maximum lateness. Kill actuatord + flood: a SAFETYD trip with a 103 ms heartbeat gap, 10 late cycles,
75 ms maximum lateness, and one cycle whose execution took 90 ms (one deadline miss). Both are stalls of the whole emulated guest or of motiond itself; the
cause is not proven. They are the same kind of event as the 4 of 430 in the unloaded run, so the load did not change the rate in a way 80 runs can show.
Emulated timing only (QEMU TCG, guest clock not verified); this does not claim anything about real hardware.

## Concurrent faults (item 7, QNX under QEMU, 2026-12-03)
*Figures in this section were measured before the priority fix (builds older than 9cd0c37).*

Three two-fault cases, 10 runs each, one boot (`qnx_autorun.py concurrent --repeat 10`, `scripts/qnx_combo.sh`). Times in ms after the first injection (min / median / max);
the second injection follows the first by `second_inject_ms` (a second `faultinj` process has to start on the emulated guest). Source:
`docs/results/repeats/faults_20261203-045716_summary.txt`.

| Case | what was observed (10 of 10 runs end in SAFE STOP) |
|---|---|
| riskd killed while motiond is delayed 80 ms (SIGSTOP, SIGCONT; 0-3 ms apart) | safetyd watchdog trip 46 / 53.5 / 65; zero speed applied 48 / 56 / 67; controller left NORMAL 89 / 93 / 100 (the delay itself is 80 ms) |
| safetyd and actuatord killed together (second kill 52 / 55.5 / 66 after the first) | no software left to apply a stop; drive_sim output 0 by its deadman lapse at 142 / 155 / 159 (n = 9, see below) = about 90-100 ms after the actuatord kill |
| safetyd and actuatord frozen together (second 53 / 57 / 64 after the first) | drive_sim output 0 at 145 / 158 / 258, n = 10 |

The second case is the one the software cannot handle alone: with safetyd (supervisor) and actuatord (applier) both gone, only the deadman at the drive brings
the output to 0. That deadman is `drive_sim`, a software model; on real hardware it has to be a hardware deadman. In the kill case n = 9 for the drive time because
one capture had a fail-safe trip 9.2 s before the injection (a SUPERVISOR_LOST with a 173 ms gap, the same guest-stall pattern as in the stress runs), so the output was
already 0 when the faults arrived. The other unexplained trip of this batch (recover_riskd_freeze, a 65 ms heartbeat gap) is counted in the recovery table.
Emulated timing; no real-hardware claim.

## Recovery timing (item 8, QNX under QEMU, 2026-12-03)
*Figures in this section were measured before the priority fix (builds older than 9cd0c37).*

Four transient faults, 10 runs each (`qnx_autorun.py recovery --repeat 10`, `scripts/qnx_combo.sh recover_<svc>_freeze`): the process is SIGSTOPped at t0 and resumed
(SIGCONT) 1 s later; the operator reset (`opctl reset`, stamped with `faultinj mark`) is requested at about t0 + 2.2 s. Every run ended in NORMAL (40 of 40), and in no run did the
output become non-zero between the latch and the reset request (`moved_before_reset` = 0 in all four cases). Times in ms after t0, min / median / max, from the target's
CLOCK_MONOTONIC (QEMU guest). Source: `docs/results/repeats/faults_20261203-045716_summary.txt`.

| Frozen process | output 0 at the drive | latch (first SAFE STOP state change seen) | reset accepted by safetyd | first non-zero output after the reset request | NORMAL after the reset request |
|---|---|---|---|---|---|
| riskd | 181 / 193.5 / 199 | 182 / 195 / 199 | 2257 / 2275.5 / 2426 | 66 / 77 / 87 | 567 / 577.5 / 589 |
| motiond | 49 / 60 / 70 | 1104 / 1117.5 / 1130 (*) | 2258 / 2277 / 2320 | 60 / 76.5 / 84 | 561 / 578 / 585 |
| safetyd | 86 / 99.5 / 117 | 115 / 136.5 / 140 | 2250 / 2278 / 2298 | 64 / 69.5 / 86 | 564 / 571 / 587 |
| actuatord | 84 / 101 / 110 (drive_sim deadman) | 103 / 124 / 132 | 2251 / 2282.5 / 2309 | 72 / 78 / 81 | 572 / 579 / 583 |

(*) a frozen motiond cannot report its own state: the stop at the drive is by the safetyd watchdog at 49-70 ms; motiond's state change is only seen after it resumes.
The `opctl reset` call itself returned after 112-127 ms. Time-to-re-arm is therefore about 0.07-0.09 s from the operator's request to the first non-zero output (DEGRADED, ramping
10 mm/s per cycle) and about 0.57-0.59 s to NORMAL (25 reset-hold cycles, then 25 healthy cycles; `docs/contracts.md`). The dominant term is the operator: the reset is
refused while the cause persists, and nothing resumes by itself.
One capture of the riskd case shows a 65 ms heartbeat gap 1.2 s after t0 (a fail-safe watchdog trip while riskd was being resumed); with the run it is counted in the
"2 of 70 unexplained trips" of the same boot.
Restarting a killed server is deliberately not measured here: the running clients (name_open once at start) have no reconnect logic, so a lone restarted server is never used again
(an actuatord restart leaves motiond with a dead connection and an ACTUATOR_TIMEOUT stop). That limitation is what item 9 works around for the restart of all latch holders.

## REARM_PENDING: a restarted process cannot clear SAFE_STOP by itself (item 9, safety-logic change)
**The hole (measured).** The latch lives in the memory of the processes. If actuatord (the latch holder) and safetyd (the tripped watchdog) are restarted and motiond is restarted too,
the new processes know nothing: actuatord starts unlatched, safetyd untripped, motiond DEGRADED, and after 25 healthy cycles the stack drives again with no operator reset.
On QNX under QEMU, 10 of 10 runs did exactly that: motiond killed (safetyd latches), actuatord + safetyd + motiond + sensor replay restarted 1.1 s later, no operator
action: applied speed reached 1000 mm/s before the reset (`rearm_double_restart`, summary `faults_20261203-053319_summary.txt`).

**The change** (`--state-dir DIR`; in the binaries it is off unless given, in all target and host stack scripts it is **on by default**, `REARM=0` or `qnx_autorun.py --no-rearm` disables it). Each of actuatord, safetyd and motiond leaves `DIR/<name>.started`; finding it at
start means "restart". The restarted process comes up in REARM_PENDING: actuatord latched with reason REARM_PENDING (10), safetyd tripped and sending SAFE_STOP with that reason,
motiond's Controller in the new state REARM_PENDING (3). It is left only through the operator reset path with all guards: operator request, fresh safetyd heartbeat, fresh actuatord
supervisor pulses, inputs healthy now and for 25 consecutive cycles, risk not CRITICAL, no external stop (details and code locations: `docs/contracts.md`).
An external stop in REARM_PENDING escalates to SAFE_STOP with the real reason.

**Tests.** Unit (`tests/unit/test_control.cpp`, `test_rearm_pending`): the restarted Controller stays stopped through 500 healthy cycles; the reset is refused with fewer than 25 healthy cycles, with unhealthy input,
with CRITICAL risk and with an external stop; it is accepted at 25 healthy cycles; `SafetyMonitor::trip_now` is cleared only by `reset()`; marker detection (first start, restart, per-process markers, unwritable directory).
Host stack (`test_restart_pair_after_safetyd_trip`): without `--state-dir` the restarted pair drives again with no reset; with it, 3 s of healthy input keep every output at 0, safetyd2 starts tripped, and the
operator reset re-arms. QNX rerun (QEMU, 10 runs each, `qnx_autorun.py rearm`):

| | without REARM_PENDING | with REARM_PENDING |
|---|---|---|
| runs in which the restarted stack drove before any operator reset | 10 of 10 (highest applied speed 1000 mm/s) | 0 of 10 (highest applied speed 0) |
| operator reset accepted by safetyd (ms after t0, min / median / max) | no latch to release | 6418 / 6447 / 6484 |
| first non-zero output after the reset request (ms) | no reset needed | 64 / 74 / 98 |
| NORMAL after the reset request (ms) | no reset needed | 566 / 576 / 601 |
| `recover_motiond_freeze` (no restart; the existing recovery) with `--state-dir` | | unchanged: re-arm 64 / 72.5 / 80 ms, NORMAL 565 / 574 / 582 ms, 10 of 10 |

**Default (changed after Tier B).** `stack_run.sh`, `qnx_faultcase.sh`, `qnx_combo.sh`, `qnx_resetcase.sh` (and `qnx_capture.sh` through `stack_run.sh`) enable it unless `REARM=0`; each run removes the previous
run's marker files by name before starting, so a first start is never mistaken for a restart. A plain restart of the processes inside one run now needs an operator reset. QNX rerun with the default
(QEMU, one boot, 2026-12-03): the 14 fault cases behave as before, the reset after a safetyd kill is still refused, none of the 17 captures started in REARM_PENDING, and the restart case stayed at 0
until the operator reset. The workbench (`edgert workbench`) is not a script and still starts the processes without `--state-dir`; its "Restart stack" button discards the latch, as its dialog says.
**Limitation:** the clients of a server connect once at start and have no reconnect logic, so restarting one server alone leaves its clients with a dead
connection; REARM_PENDING covers the restart of all latch holders. Emulated (QEMU); a marker file in RAM is not a hardware-backed non-volatile latch.

## Timing statistics (item 10, QNX under QEMU, 2026-12-03)
*Figures in this section were measured before the priority fix (builds older than 9cd0c37).*

Observability only; no decision uses it. `edgert_loopstats.h` (`LoopStats`, unit-tested with known timestamps) records, per process, the period between activations (min, mean, max, standard
deviation, maximum deviation from the mean = jitter) and the execution time of an activation (mean, max); each process prints one `STATS proc=... what=...` line at a graceful exit
(SIGTERM; riskd now handles SIGTERM for that, nothing else about its decisions changed). Activation means: motiond = one 20 ms cycle; riskd = one risk request; actuatord = one ControlCommand
(and, as a period-only series, the refresh pulses to drive_sim); safetyd = one loop iteration (10 ms receive timeout), plus period-only series for heartbeat arrivals and supervisor pulses sent.
Distribution across repeated runs: 20 `approach` runs in one boot (`qnx_autorun.py approach --repeat 20`, source `docs/results/repeats/faults_20261203-054532_summary.txt`; each cell is
min / median / max of the per-run statistic over the 20 runs, in us). One 10-minute RAM soak (30076 control cycles) gives the long-run view (`qnx_soak_ram_20261202-185059_stack.txt`).

| Process / activation | period mean | period max (per run) | jitter max (per run) | execution mean | execution max (per run) |
|---|---|---|---|---|---|
| motiond cycle (20 ms) | 20000 / 20000.5 / 20022 | 20736 / 21147 / 31819 | 839 / 1244.5 / 11796 | 1220 / 1269.5 / 1481 | 3521 / 9379 / 11560 |
| riskd request | 19990 / 19997.5 / 20024 | 20971 / 21288 / 31789 | 1091 / 1628 / 11765 | 78 / 82 / 89 | 433 / 997 / 1445 |
| actuatord command | 19986 / 19992 / 20021 | 21223 / 21728.5 / 31625 | 1652 / 3822 / 11604 | 184 / 198 / 208 | 1419 / 1817 / 3147 |
| safetyd loop (10 ms timeout) | 10036 / 10067 / 10085 | 12177 / 12611.5 / 20977 | 7804 / 9933.5 / 10921 | 35 / 37.5 / 39 | 394 / 717 / 1046 |
| safetyd heartbeat arrival | 20001 / 20002 / 20024 | 22370 / 29736 / 31641 | 2368 / 9733.5 / 11617 | period only | period only |
| safetyd supervisor pulse sent | 24951 / 25186 / 25459 | 31387 / 31873 / 39617 | 6218 / 6688 / 14361 | period only | period only |
| actuatord refresh to drive_sim | 23301 / 23519 / 23821 | 31505 / 31923 / 54580 | 11624 / 17777 / 31147 | period only | period only |

Soak (30076 cycles, one run): motiond cycle period mean 20000, max 28312, execution mean 1087, max 7740; riskd request period max 28265, execution max 770; actuatord command period max 28235,
execution max 2617; safetyd loop execution max 2271; heartbeat arrival period max 28146 (against the 60 ms watchdog timeout); supervisor pulse period max 41162 (against the 100 ms supervisor timeout);
refresh to drive_sim period max 35462 (against the 100 ms deadman). MOTION summary of the same run: 0 deadline misses, 3 late cycles, 9.2 ms maximum lateness.

What this says, and what it does not. The mean periods sit on the nominal values (20 ms; 10 ms; about 25 ms for the pulses, which are sent at the first loop iteration at least 20 ms after the previous one,
so the 10 ms loop quantises them). The worst single period over 20 runs is 31.8 ms for the 20 ms tasks and 54.6 ms for the drive refresh, always inside the watchdog (60 ms), supervisor (100 ms) and deadman (100 ms)
limits, with the weakest margin on the heartbeat (28-32 ms against 60 ms). The worst motiond execution time was 11.6 ms in the 20 runs and 7.7 ms in the soak, below the 20 ms cycle. The short periods (motiond
minimum 8.8 ms) are catch-up activations after a late one. This is emulated timing (QEMU TCG, 2 virtual CPUs, guest clock not verified): it shows software behaviour and ordering, not real-hardware latency, and
the 3 soaks so far (two with the current runtime) already differ in maximum lateness (3.4-9.2 ms), so a margin should not be read off one run.

## Soaks under KVM (2026-12-04)
*Figures in this section were measured before the priority fix (builds older than 9cd0c37).*

Two 10-minute RAM soaks with `qnx_autorun.py --kvm soak`; the QEMU command line of each run (`--enable-kvm --cpu host`) is recorded in `docs/results/runtime/qnx_accel_*.txt`. A virtual machine on a
Windows/WSL2 host, not real hardware.

| 10-minute soak | misses | late cycles | max lateness | motiond execution mean / max | source |
|---|---|---|---|---|---|
| TCG, 2026-12-03 (30076 cycles) | 0 | 3 | 9.2 ms | 1087 / 7740 us | `qnx_soak_ram_20261202-185059_stack.txt` |
| KVM 1 (30075 cycles) | 0 | 1 | 9.4 ms | 115 / 3302 us | `qnx_soak_ram_20261203-134952_stack.txt` |
| KVM 2 (30075 cycles) | 0 | 0 | 3.7 ms | 107 / 2691 us | `qnx_soak_ram_20261203-140007_stack.txt` |

KVM cuts the execution time of the control cycle by about a factor of ten on average. Maximum lateness does not improve in the same way (9.4 ms in one KVM run, 3.7 ms in the other): the worst case
here is set by when the host schedules the virtual CPUs, which a guest cannot control. No safetyd trip in either soak (the SUPERVISOR_LOST line at the end of each log is the shutdown order).

## Stress and concurrent sets repeated under KVM (2026-12-04)
*Figures in this section were measured before the priority fix (builds older than 9cd0c37).*

Same cases and counts as the TCG runs, REARM off as it was then (`--kvm --no-rearm stress concurrent --repeat 10`). The binaries are newer than in the TCG runs (timing statistics and REARM code
were added in between), so this is not a controlled single-variable comparison.

| set | TCG: unexplained trips / captures | KVM: unexplained trips / captures |
|---|---|---|
| stress (burner, flood) | 2 / 80 | 0 / 78 (2 jobs lost, below) |
| concurrent faults | 1 / 30 | 0 / 30 |

3 of 110 against 0 of 108 is too small a difference to show that KVM removes the unexplained trips (a split like this arises by chance about one time in four).

**Two jobs were lost, and these are worse than a trip.** Both under stress, both right after the injector sent SIGSTOP to riskd: in one the guest stopped producing any output; in the other the QNX
kernel shut down (`Shutdown[0]`, fault inside `nto_process`, riskd the running thread; `faults_20261204-011348_kernel_shutdown.txt`). TCG runs had the same two kinds of loss (one kernel shutdown at a
SIGSTOP of motiond, one silent hang in a telemetryd freeze case; `faults_20261202-repeat30_failures.txt`). The cause is not known: it may be the QNX kernel, the virtual hardware, or how SIGSTOP is
used here. No process in this stack can act once the kernel is gone. Only an independent hardware deadman covers this case; `drive_sim` is a software model inside the same guest and stops with it.

## CPU burner at priority 49 (2026-12-04, KVM)
*Figures in this section were measured before the priority fix (builds older than 9cd0c37).*

One `loadgen burn --prio 49`, 10 runs of each of the four stress cases. The burner was chosen to sit just below motiond and riskd (launched at 50, motiond's receiver at 45), but motiond's control loop and safetyd's watchdog loop actually ran at 10 (see "Independent watchdog"), below the burner. One burner on 2 CPUs: it takes one CPU for the whole run and
outranks the sensor replay, motiond's receiver, telemetryd and the test shell. Two burners were not tried, since they would also have starved the test itself.

40 captures, 0 jobs lost, 0 unexplained trips. Min / median / max after injection: kill motiond, watchdog trip 47 / 48 / 69 ms; freeze safetyd, zero speed 81 / 94.5 / 105 ms; kill actuatord,
modelled deadman zero 80 / 97.5 / 103 ms; freeze riskd, zero speed 182 / 185 / 200 ms. Where a motion summary exists, deadline misses are 0. This shows these cases with one CPU free;
it says nothing about an overload of both CPUs above these priorities.

## IPC work: baseline and keep/revert rule (2026-12-04, KVM)
*Figures in this section were measured before the priority fix (builds older than 9cd0c37).*

Rule, fixed before measuring any change: workload `approach` x20 (about 12000 control cycles, REARM on). "Median cycle time" = median over the 20 runs of each run's median motiond execution time;
"max" = the worst motiond execution time in all 20 runs. A change is kept only if both are lower than for the last kept configuration, deadline misses stay 0, and the 14-case fault set (x3) gives
the same final state per case with reaction times consistent with the baseline. Otherwise it is reverted and recorded. "Max" is a single extreme value in a VM and varies a lot between runs, so
this rule will reject some changes that may be harmless or useful.

Baseline (`faults_20261204-032513`, timing; `faults_20261204-033054`, faults): median 78.5 us, max 3436 us, 0 misses; 42 of 42 fault captures, 0 unexplained trips. One of the 20 timing runs was
several times slower than the rest (its median was 435 us).

**Limit, not changed by this work:** no process reconnects to a service that has restarted on its own. Clients connect once at start, so a lone restarted riskd, actuatord or safetyd is never used
again; recovery needs the stack restarted.

### IPC change 1: one-way actuator path (shared-memory slot + pulse) - reverted
motiond wrote the command into a shared slot and sent a pulse; actuatord answered through a second slot read at the next cycle; actuatord refused slot commands older than 100 ms (a slot, unlike
a message, outlives its sender). Host tests passed (76, 307 control checks).

| KVM | baseline | candidate |
|---|---|---|
| motiond cycle execution, median / worst | 78.5 / 3436 us | 43 / 1049 us |
| deadline misses | 0 | 0 |
| fault set x3: final states, unexplained trips | 42 captures, 0 | 42 captures, same states, 0 |
| `MOTION FAULT actuator` after kill, median | 90 ms | 113 ms (30 more runs) |
| `MOTION FAULT actuator` after freeze, median | 85 ms | 105 ms |

**Reverted:** actuator-fault detection became one cycle slower, because the answer to a command is only read a cycle later. Part of the cycle-time gain is also work leaving the measured cycle
(motiond no longer waits for actuatord); end-to-end command latency was not measured. Lowering the failure limit from 5 to 4 cycles would likely restore the detection time; not tried.
One job of the first fault run left the guest silent before the injection (`ipc_shm_actuator_hang_20261204-035550.txt`); 72 further captures had none. Cause unknown.

### IPC change 2: riskd channel without _NTO_CHF_UNBLOCK, direct call - reverted
riskd got its own channel without the flag (`ChannelCreate` + `dispatch_create_channel` + `name_attach`); motiond called it with the kernel timeout instead of through the `TimedCaller` worker.
On QNX the timeout did free motiond from a frozen riskd (no safetyd trip in the three freeze runs).

| KVM | baseline | candidate |
|---|---|---|
| motiond cycle execution, median / worst | 78.5 / 3436 us | 67.5 / 2051 us |
| deadline misses | 0 | 0 |
| freeze riskd detection, min / median / max | 83 / 85 / 87 ms | 95 / 95 / 102 ms |

**Reverted:** the worker thread reports a still-stuck riskd at once, while a direct call waits its full 10 ms in every frozen cycle, so the stop comes about 10 ms later. A variant that skips the
call after a timeout until riskd answers again was not tried.

### IPC change 3: batched telemetry - kept (no demonstrated gain)
The sender drains its ring every 20 ms and puts up to 16 events in one message (before: one message per event, ring checked every 5 ms). A second `approach` x20 was required before keeping it.

| KVM | baseline | run 1 | replication |
|---|---|---|---|
| motiond cycle execution, median / worst | 78.5 / 3436 us | 74 / 3316 us | 76 / 795 us |
| deadline misses | 0 | 0 | 0 |

Fault set x3 on run 1: same final states, same telemetry-loss counts, 0 unexplained trips. It passes the rule, but a 3-6 % difference in the median is within the run-to-run variation of this VM,
so no speed-up is claimed. Side effect: up to 20 ms of events (before: 5 ms) can be lost when a process exits.
Later changes are compared with run 1 (74 / 3316 us) and need the same replication.

### IPC change 4: explicit priorities and runmask - reverted
All processes and helper threads already had explicit SCHED_FIFO priorities set in the code, so nothing was changed there (found later: safetyd's watchdog loop and motiond's control loop actually ran at 10; see "Independent watchdog"). Tried: motiond, riskd, actuatord pinned to CPU 1, the others to CPU 0 (masks confirmed in the
logs). KVM `approach` x20: motiond execution median 176 us against 74 us, worst 2858 against 3316 us, 0 misses. **Reverted** on the median; the fault sets were not run. The reason for the slowdown
was not investigated. Other placements were not tried.

### IPC change 5: mlockall - reverted
`mlockall(MCL_CURRENT | MCL_FUTURE)` in motiond, riskd, actuatord, safetyd (succeeded in every run). KVM `approach` x20: motiond execution median 74 us, the same as before the change; worst
2948 against 3316 us; 0 misses. **Reverted**: the rule needs both to improve. Fault sets not run.

### IPC work: end state
Kept: batched telemetry only. Reverted: one-way actuator path, riskd direct call, CPU placement, mlockall. The two larger cycle-time gains (actuator path, riskd call) were given up because fault
detection became 10-20 ms slower. Final configuration, 10-minute KVM soak (`qnx_soak_ram_20261203-185504_stack.txt`): 30075 cycles, 0 deadline misses, 1 late cycle, max lateness 5.6 ms,
motiond execution median 66 us, p99 431 us, max 4849 us. Not rerun on the final configuration: stress, concurrent, burnhi, recovery, re-arm and reset-refusal cases (the kept change touches
telemetry only, which the flood stress cases load).

## Reruns on the final build (2026-12-04, KVM, REARM on)
*Figures in this section were measured before the priority fix (builds older than 9cd0c37).*

| set | captures / jobs lost | unexplained trips | summary |
|---|---|---|---|
| stress: burner prio 5, telemetry flood | 78 / 2 | 0 | `faults_20261204-123147` |
| concurrent faults + burner prio 49 | 69 / 1 | 0 | `faults_20261204-131331` |
| recovery, restart pair, reset refusal | 60 / 0 | 0 | `faults_20261204-140610` |
| restart pair with REARM off | 10 / 0 | 0 | `faults_20261204-142742` |

Restart pair: drives again with no operator reset in 10/10 runs without REARM_PENDING, 0/10 with it. Recovery: NORMAL again 506-537 ms after the reset request. Reset with safetyd dead: refused in
10/10 (`opctl` exit 3), no non-zero actuator speed later than 200 ms after the kill.

## Totals across all fault-repeat sets (2026-12-14)

Generated by `scripts/repeat_totals.py` from the `faults_*_summary.txt` headers and their "unexpected safety trips" lines
([faults_totals.txt](results/repeats/faults_totals.txt)): 36 sets, excluding soaks, sensor sets, ESP32 runs and standalone
reproducers. A header with no (tcg)/(kvm) tag is a TCG run (KVM was first used on 2026-12-04). Overlapping and
superseded sets (for example the KVM comparison and regression runs) are counted as separate runs.

| platform | sets | captures | unexplained trips | jobs lost (hang or kernel shutdown) | kernel shutdowns |
|---|---|---|---|---|---|
| QEMU TCG | 6 | 630 | 8 | 2 | 1 |
| QEMU KVM | 26 | 1,776 | 2 | 8 | 5 |
| Raspberry Pi 4 (Wi-Fi SSH) | 4 | 363 | 0 | 0 (1 more lost to a power cut; `freeze telemetryd` n = 9 in the 2026-12-14 set) | 0 |
| **Total** | **36** | **2,769** | **10** | **10** | **6** |

The kernel-shutdown column is not in the summaries; it is the count in the section below. Per-set unexplained-trip counts
elsewhere in this document (for example "4 of 430", "2 of 70") are parts of these totals, not separate counts.

### QNX kernel shutdown on SIGSTOP (open, serious)

**Pi power cut (2026-12-14, fixed build 9cd0c37).** In the n = 10 Pi fault set, job 52 (`freeze telemetryd`) was lost to a utility power cut at the maintainer's site, so that case has n = 9. It is not a kernel shutdown, and
the Pi kernel-shutdown count stays 0. The Pi rebooted a second time (about 16:44 IST), between the fault set and the board runs, with no job running: the maintainer (the operator) reports that was also a power cut. Both Pi reboots were power cuts, not kernel shutdowns. The Pi came back on the same build (binary checksums equal to the local build); the remaining 88 captures and the 100 board runs ran after it with no file-system errors in their logs ([checks](results/pi4/power_cut_20261214.txt)). ([summary](results/repeats/faults_20261214-184845_summary.txt))

Six kernel shutdowns so far (1 TCG, 5 KVM, none on the Pi; the sixth on 2026-12-11 on the fixed-priority build, after SIGSTOP of actuatord, same instruction, `faults_20261211-022255_failures.txt`; the fifth, `kernel_shutdown_20261204-192511.txt`, in a 14-case fault run after SIGSTOP of motiond), **all at the same instruction, `0xffff80000006c37e` in `nto_process`, each within the lines after the injector sent SIGSTOP** (to motiond, riskd,
safetyd twice): `docs/results/repeats/kernel_shutdowns_to_20261204.txt`. Console logs show about 620 SIGSTOP and 610 SIGKILL injections; no shutdown followed a SIGKILL. Silent guest hangs have
also occurred, mostly around SIGSTOP (once in a job before any injection). The same address under both TCG and KVM points at the QNX kernel or this system's use of it rather than at the
hypervisor, but the cause has not been investigated and no minimal reproduction exists. Our "freeze" faults are made with SIGSTOP, so a freeze run can kill the guest. Nothing in this stack
survives a kernel shutdown.

**Minimal reproduction: not reproduced** (2026-12-04, KVM). `qnx/repro/kstop.c` (no EdgeRT code) ran 20,000 SIGSTOP cycles in each of six variants, 120,000 in all, under two priority-5 busy loops, with no shutdown: periodic, four-thread and message-server targets, each resumed with SIGCONT or killed while stopped (`docs/results/repro/kstop_20261204-230840_summary.txt`). The fault runs hit the shutdown 5 times in a few hundred SIGSTOPs, so something the stack does and this program does not is needed. A second set the next night added what the first lacked, again with no shutdown in 120,000 cycles (`kstop_20261205-014229_summary.txt`): each signal sent by a new short-lived process (as `faultinj` is, though not started by the shell and printing nothing), a target receiving pulses from three periodic timers, and four clients on one server. 240,000 cycles in all. Still different from the stack: shell-started injector with console output, several targets-to-be and servers in one dependency chain, thread cancellation (`TimedCaller`), `devctl` and shared memory. Separately, a busy-spinning priority-50 target made the priority-10 signalling process stop making progress after SIGCONT while the guest stayed alive (`kstop_20261204-230804_summary.txt` and its console log); that is a different behaviour, cause not established.

### Do requests or threads pile up while riskd is frozen? No (2026-12-04, KVM)
30 captures (`freeze riskd` under burner prio 5, telemetry flood and burner prio 49), counters printed by motiond at exit while riskd was still frozen (`faults_20261204-143831_timedcall.txt`):
motiond had 6 threads at start and 6 at exit; at most 1 request to riskd was ever outstanding; the first frozen call timed out, that one request stayed blocked in the kernel, and the following
299-300 calls were refused at once without creating anything. The actuatord path had no timeouts. Not measured: kernel-side queues (for example unblock pulses pending on the frozen server).
One further job was cut off while its telemetry was being printed, after its counters; no kernel message, so guest hang and console stall cannot be told apart.
