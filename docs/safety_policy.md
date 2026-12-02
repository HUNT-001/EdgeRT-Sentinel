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
Latched until reset. Knows nothing about risk or sensors, so a bug in the control path cannot disable it.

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

## Fault repeats on QNX (30 passes, emulated)
Each fault was injected 30 or more times on QNX 8.0 under QEMU (TCG emulation, no KVM), `qnx_autorun.py faults --repeat`:
n = 30 to 32 complete runs per case, 430 captures in total. Times are ms from the injection to the captured event,
min / median / max. Source: `docs/results/repeats/faults_20261202-repeat30_summary.txt` (per-run rows in the `.csv`).

| Fault | Detected by | Detection | Zero output | drive_sim output 0 |
|---|---|---|---|---|
| kill / freeze motiond | safetyd heartbeat watchdog | 46 / 57 / 70 and 48 / 57 / 66 | 47 / 59 / 72 and 50 / 60 / 70 (actuatord) | 48 / 60 / 73 and 50 / 60 / 70 |
| kill / freeze safetyd | actuatord supervision | 83 / 97 / 111 and 75 / 92 / 111 | 83 / 97 / 112 and 75 / 92 / 111 | 84 / 97 / 112 and 75 / 93 / 112 |
| kill / freeze actuatord | motiond + drive_sim deadman | controller 102 / 161 / 201 and 102 / 165 / 211 | no command possible | 77 / 91 / 113 and 81 / 97 / 110 (deadman lapse) |
| kill / freeze riskd | motiond itself | 3 / 38 / 97 and 13 / 60 / 100 | 181 / 189 / 199 and 181 / 194 / 200 | 181 / 190 / 200 and 181 / 194 / 201 |
| kill / freeze telemetryd | nothing needed | none | none | none |

Not clean runs: 4 of 430 captures had a safety trip that the injected fault does not explain (always in the fail-safe
direction): `SUPERVISOR_LOST` with a 195 and a 199 ms gap, a watchdog trip with a 75 ms gap, and a 107 ms supervisor gap
in a telemetryd-freeze run. Where `motiond` printed a summary the lateness was up to 196 ms (59 ms in the other).
Several independent processes missed their period at the same time, which is consistent with a stall of the whole
guest under QEMU/WSL; this was not proven. Two jobs produced no capture: one guest kernel shutdown (`nto_process`,
after 281 captures, when motiond was stopped; `kernel_crash_20261202_console_excerpt.txt`) and one guest hang. Causes
unknown. The first run stopped at the kernel shutdown and was resumed in later boots; `qnx_autorun.py` now reboots and
continues after a hang and records the lost job. Real-time claims remain emulated: not target-hardware timing.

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

**The change** (opt-in with `--state-dir DIR`, `REARM=1` in the scripts; without it nothing changes). Each of actuatord, safetyd and motiond leaves `DIR/<name>.started`; finding it at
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

**Decision for the maintainer.** `--state-dir` is not on by default in `stack_run.sh` or the QNX scripts (set `REARM=1`); turning it on changes what a plain restart of the processes does
(it then needs an operator reset). **Limitation:** the clients of a server connect once at start and have no reconnect logic, so restarting one server alone leaves its clients with a dead
connection; REARM_PENDING covers the restart of all latch holders. Emulated (QEMU); a marker file in RAM is not a hardware-backed non-volatile latch.
