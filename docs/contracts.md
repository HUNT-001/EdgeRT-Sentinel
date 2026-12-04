# Process contracts and safety-state transitions

Derived from the code as it is; no behaviour change. Every row names a code location (`file:line`, line numbers as of this
commit) or a captured QNX log under `docs/results/runtime/`. Where nothing was measured the cell says so. Everything runs
under QEMU; `drive_sim` is a software model of a hardware deadman, not hardware. Overview of the policy: `safety_policy.md`.

## 1. Per-process contracts

Paths: `qnx/runtime/src/<name>.cpp` unless noted; `control.h` = `qnx/common/include/edgert_control.h`.

| Process | Inputs | Max input age | Execution budget | Output deadline | Failure action |
|---|---|---|---|---|---|
| **motiond** (50 Hz control) | SENSOR_FRAME messages from sensor_replayd (receiver thread, `motiond.cpp:56`); RiskResponse from riskd; ActuatorAck from actuatord; OperatorCommand (opctl) | Frame age = `sensor_age_ms` + local receive age must be <= 100 ms (`control.h:17`, `:51`); a risk reply must carry the request's sequence and `RISK_VALID` (`edgert_risk_adapter.h:40`) | 20 ms cycle (`control.h:13`; `ticker_open(cycle_ms)` `motiond.cpp:157`); overrun counted as a miss (`motiond.cpp:306`). Measured max exec 12080 us (`qnx_approach_rt_20261201-170455_stack.txt`), 7894 us over 30076 cycles (`qnx_soak_ram_20261201-125158_stack.txt`) | One ControlCommand per 20 ms cycle to actuatord (timed call 10 ms, `motiond.cpp:258`); one heartbeat pulse per cycle to safetyd | Bad/stale input: DEGRADED, SAFE_STOP after 10 cycles (`control.h:18`, `:66`). riskd call fails (10 ms deadline, `motiond.cpp:215`): input unhealthy. 5 consecutive failed actuator calls: `MOTION FAULT actuator`, override with ACTUATOR_TIMEOUT (`motiond.cpp:168`, `:273`) |
| **riskd** (risk engine) | RiskRequest (sensor frame + sequence) from motiond | Not checked in riskd; it reports `RISK_STALE_SENSOR` for old frames via the risk core (`accelerator/include/risk_types.h:19`) | Per request: mean 82 us, max 433-1445 us over 20 runs, 770 us over a 30076-cycle soak (`faults_20261203-054532_summary.txt`, `qnx_soak_ram_20261202-185059_stack.txt`); the caller bounds it with a 10 ms deadline, `motiond.cpp:215` | RiskResponse per request, sequence echoed | Frozen/dead: motiond's timed call fails and counts as unhealthy input; motiond itself reaches SAFE_STOP (`qnx_fault_freeze_riskd_20261201-124918_stack.txt`: `ACT ... applied=0 src=motiond reason=3`) |
| **actuatord** (the only place a speed is applied) | ControlCommand from motiond; SafetyCommand from safetyd; PULSE_SUPERVISOR from safetyd | Command gap <= 100 ms (`--cmd-timeout-ms`, `actuatord.cpp:27`, `:152`); supervisor pulse gap <= 100 ms, first pulse within 2000 ms of start (`control.h:157`) | Per command: mean 198 us, max 1419-3147 us over 20 runs, 2617 us over the soak (same sources) | ActuatorAck per command; refresh pulse to drive_sim every <= 20 ms with `--drive` (`actuatord.cpp:71`) | No command for 100 ms: applies 0, src=timeout (`actuatord.cpp:152`). Supervisor lost: latch SAFE_STOP, reason 9 (`actuatord.cpp:141`). Release of a latch refused unless supervisor pulses are fresh (`actuatord.cpp:119`) |
| **safetyd** (independent watchdog) | PULSE_HEARTBEAT (cycle counter) from motiond; OperatorCommand RESET forwarded by motiond | Heartbeat gap <= 60 ms, counter must advance, first beat within 500 ms (`control.h:111-112`, `SafetyMonitor::heartbeat/evaluate`) | Per loop iteration (10 ms receive timeout): mean 37.5 us, max 394-1046 us over 20 runs, 2271 us over the soak | PULSE_SUPERVISOR to actuatord every >= 20 ms (`safetyd.cpp:52`); SAFE_STOP SafetyCommand on trip (`safetyd.cpp:100`) | Trip: latch SAFE_STOP, reason HEARTBEAT_LOST (6), `SAFETYD trip` (`safetyd.cpp:104`). Reset accepted only while the heartbeat is fresh (`safetyd.cpp:68`) |
| **telemetryd** (not safety-related) | TelemetryEvent per sender via 256-entry rings and a 5 ms timed call (`tele_tx.h:50`, `:65`) | none | Not measured | JSON line per event; gap events from per-source sequence numbers (`telemetryd.cpp:63`) | Dead/frozen: senders never block; events counted as `tele_dropped` / `tele_failed` (`motiond.cpp:310`). No control effect: `qnx_fault_kill_telemetryd_20261201-124938_stack.txt` shows no trip. Counted: `tele_failed=122` in `qnx_fault_kill_telemetryd_20261202-015202_stack.txt` |

Before the first sensor frame motiond only sends heartbeats, no risk call and no actuator command (`motiond.cpp:188-191`).
The actuatord command timeout is not a latch: the next ControlCommand is applied again (`actuatord.cpp:98-101`).

Not in the "five", listed for completeness: `sensor_replayd` (harness source: replays a scenario CSV into motiond) and
`drive_sim` (software model of a hardware deadman: output 0 unless refreshed within 100 ms, `control.h:190`,
`drive_sim.cpp`; QNX: `qnx_fault_kill_actuatord_20261201-170511_stack.txt`, `qnx_fault_freeze_actuatord_20261201-170533_stack.txt`).

## 2. Safety state machine (Controller, `control.h:42-90`)

States: NORMAL (0), DEGRADED (1), SAFE_STOP (2), REARM_PENDING (3, item 9, only with `--state-dir`, which the stack scripts pass by default). Power-up state is DEGRADED (`control.h`, `Controller::state_`), or REARM_PENDING for a restarted motiond. SAFE_STOP and REARM_PENDING are latches.
Per cycle the order of evaluation is: (1) external stop, (2) latched handling or health check, (3) speed target.

| From | To | Guard (all must hold) | Code |
|---|---|---|---|
| any non-SAFE_STOP | SAFE_STOP | `external_stop` (safetyd or actuator override); reason = the override reason | `control.h:49` |
| DEGRADED/NORMAL | DEGRADED | input unhealthy (`!risk_valid` or age > 100 ms) and fewer than 10 consecutive unhealthy cycles | `control.h:61-67` |
| DEGRADED/NORMAL | SAFE_STOP | 10 consecutive unhealthy cycles (200 ms); reason SENSOR_STALE if age too high or risk core reported stale, else RISK_INVALID | `control.h:62-66` |
| NORMAL/DEGRADED | SAFE_STOP | healthy input and risk level CRITICAL for 5 consecutive cycles (100 ms); reason CRITICAL_RISK | `control.h:72` |
| DEGRADED | NORMAL | healthy for 25 consecutive cycles (500 ms) | `control.h:74` |
| SAFE_STOP | DEGRADED | `reset_request` and no `external_stop` and healthy and risk level not CRITICAL (this cycle only) | `control.h:54-58` |
| (start) | REARM_PENDING | motiond started with `--state-dir` and found the marker of an earlier incarnation (`edgert_rearm.h: detect_restart`); speed 0, reason REARM_PENDING (10) | `control.h` (`start_rearm_pending`), `motiond.cpp` |
| REARM_PENDING | SAFE_STOP | `external_stop` (the escalation keeps the real reason) | `control.h` (same rule as for every non-SAFE_STOP state) |
| REARM_PENDING | DEGRADED | `reset_request` and no `external_stop` and healthy and not CRITICAL **and** at least 25 consecutive healthy cycles seen since the start (`rearm_healthy_cycles`) | `control.h` |

While `reset_request` is set motiond forces `external_stop` to false (`motiond.cpp:242-244`), so in the running system the
"no `external_stop`" guard does not block a reset that safetyd has already accepted. The next actuator reply or call
failure sets the override again.

Speed target (`control.h:80-88`): NORMAL = min(1000, max_safe_speed); DEGRADED = min(250, max_safe_speed if valid);
SAFE_STOP = 0. Reductions apply immediately, increases are limited to +10 mm/s per cycle.

### Fault precedence

There is no numeric priority between causes. Two rules decide which reason is reported:
- External stops are applied before the Controller's own checks in a cycle (`control.h:49` precedes `:54`).
- The first latch keeps its reason: neither the Controller (`control.h:49`) nor actuatord (`actuatord.cpp:113`, `:141`)
  overwrites a latched reason.

| Class | Source | Reason | Who latches | Path |
|---|---|---|---|---|
| external | safetyd supervisor lost (safetyd dead/frozen) | SUPERVISOR_LOST (9) | actuatord itself, then motiond follows via the ack override | `actuatord.cpp:141`; `qnx_fault_kill_safetyd_20261201-124736_stack.txt` (`ACT SUPERVISOR_LOST t_ms=93062 gap_ms=109`) |
| external | motiond heartbeat lost / frozen counter | HEARTBEAT_LOST (6) | safetyd -> actuatord | `safetyd.cpp:100`; `qnx_fault_kill_motiond_20261201-124657_stack.txt` |
| external | actuatord not answering 5 cycles | ACTUATOR_TIMEOUT (7) | motiond (`override_stop`) | `motiond.cpp:273`; `qnx_fault_kill_actuatord_20261201-124817_stack.txt` |
| controller | stale/missing sensor input | SENSOR_STALE (1) | motiond Controller | `control.h:64` |
| controller | invalid or low-confidence risk response, or riskd not answering | RISK_INVALID (3) | motiond Controller | `control.h:64` |
| controller | sustained CRITICAL risk | CRITICAL_RISK (5) | motiond Controller | `control.h:72` |

SENSOR_STALE and RISK_INVALID share the unhealthy counter; the reason latched is that of the 10th cycle. CRITICAL_RISK is
only evaluated while the input is healthy. Reason `REARM_PENDING` (10) is emitted only with `--state-dir`. Reasons `RISK_STALE` (2), `DEADLINE_MISS` (4) and `COMMAND_INVALID` (8) exist
in the enum (`edgert_protocol.h:44-55`) but nothing in the runtime emits them. A control-loop deadline miss is counted and
logged (`motiond.cpp:306`), it does not stop the vehicle.

### Actuator latch (actuatord)

Independent of the Controller state. Starts unlatched with applied speed 0 (latched at once on a
detected restart, see REARM_PENDING below).

| From | To | Guard | Code |
|---|---|---|---|
| unlatched | latched | SafetyCommand with state SAFE_STOP; reason copied from the command | `actuatord.cpp:113-117` |
| unlatched | latched | no advancing supervisor pulse for > 100 ms, or none within 2000 ms of start; reason SUPERVISOR_LOST | `actuatord.cpp:141-150`, `control.h:157-176` |
| latched | latched | SafetyCommand DEGRADED while supervisor pulses are not fresh: release refused | `actuatord.cpp:119-121` |
| latched | unlatched | SafetyCommand DEGRADED while supervisor pulses are fresh; applied stays 0 | `actuatord.cpp:122-127` |

While latched every ControlCommand applies 0 (`actuatord.cpp:100`). actuatord does not authenticate the sender of a
SafetyCommand: "only safetyd releases" holds by convention, not by enforcement.

### Watchdog trip (safetyd)

| From | To | Guard | Code |
|---|---|---|---|
| armed | tripped | heartbeat gap > 60 ms | `control.h:130-135` |
| armed | tripped | a beat repeats the previous cycle counter | `control.h:121-123` |
| armed | tripped | no first beat within 500 ms of start | `control.h:132-134` |
| tripped | armed | operator reset accepted (heartbeat fresh and actuatord answered the release within 10 ms) | `safetyd.cpp:68-80` |

On a trip safetyd repeats the SAFE_STOP command until actuatord acknowledges it (`safetyd.cpp:100-117`).

### REARM_PENDING (item 9)
A process that restarts does not know what its previous incarnation had latched. With `--state-dir DIR` (off in the bare binaries; on by default in the stack scripts, `REARM=0` disables it) each of actuatord, safetyd and
motiond writes `DIR/<name>.started` at start; finding the file means "restart". The restarted process then comes up stopped and cannot leave by itself:
- actuatord: latched at once, reason REARM_PENDING (10), output 0, `ACT REARM_PENDING`; released only by the existing guarded path (SafetyCommand DEGRADED from safetyd, which needs an operator reset, and only while safetyd's supervisor pulses are fresh, `actuatord.cpp:119`).
- safetyd: its monitor starts tripped (`SafetyMonitor::trip_now`), sends SAFE_STOP with reason REARM_PENDING to actuatord, and is cleared only by an operator reset that arrives while motiond's heartbeats are fresh (`safetyd.cpp`).
- motiond: Controller starts in REARM_PENDING (table above); the operator reset path accepts a reset in SAFE_STOP and in REARM_PENDING.
Guards on the way out, all required: operator reset request, safetyd heartbeat fresh, actuatord supervisor fresh, inputs healthy for 25 cycles and now, risk not CRITICAL, no external stop.
Limitation: the running clients connect once at start and have no reconnect logic (`connect_retry` at startup only), so restarting one server alone leaves its clients with a dead connection;
REARM_PENDING covers the case that matters, a restart of all latch holders (actuatord, safetyd, motiond), where a restarted pair would otherwise drive again without an operator reset.

### Reset rules

Operator path: opctl -> motiond -> safetyd -> actuatord, then motiond's Controller (`motiond.cpp:55-100`, `safetyd.cpp:63-90`).
1. motiond answers NOT_LATCHED unless its state is SAFE_STOP (`motiond.cpp:71`).
2. motiond forwards the reset to safetyd (timed call 50 ms). safetyd accepts only while its heartbeat is fresh (<= 60 ms
   old and at least one beat), then tells actuatord to release the latch (`safetyd.cpp:68-80`).
3. actuatord releases the latch only if the supervisor pulses are fresh; it stays at 0 (`actuatord.cpp:119-126`).
4. motiond holds `reset_request` for 25 cycles (500 ms, `motiond.cpp:45`). The Controller leaves SAFE_STOP only while
   inputs are healthy and not CRITICAL; otherwise the reset is reported rejected after the hold (`motiond.cpp:235-240`).
5. After release the state is DEGRADED, and 25 healthy cycles are needed to reach NORMAL.
A reset is therefore refused while safetyd is dead or frozen (host test `test_safetyd_loss_latches_the_actuator`; QNX: `qnx_reset_refusal_20261202-015144_stack.txt`).
