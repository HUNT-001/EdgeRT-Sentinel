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
  `qnx_fault_freeze_safetyd_20261201-124757`). The refused reset was tested on the host only, not on QNX.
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
command within 6 s. The counters were not captured in those runs (the fault script kills every process, so no
MOTION summary line is printed); the normal QNX runs print `tele_dropped=0 tele_failed=0`.

## Known limits
- 100 ms CRITICAL confirmation trades reaction time for nuisance-stop resistance; the risk engine already
  commands a crawl speed at CRITICAL, so the vehicle is slowing during that window.
- Not a certified safety function. Thresholds are unvalidated against a real plant.
