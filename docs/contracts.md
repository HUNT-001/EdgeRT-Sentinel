# Process contracts and safety-state transitions

Derived from the code as it is; no behaviour change. Every row names a code location (`file:line`, line numbers as of this
commit) or a captured QNX log under `docs/results/runtime/`. Where nothing was measured the cell says so. Everything runs
under QEMU; `drive_sim` is a software model of a hardware deadman, not hardware. Overview of the policy: `safety_policy.md`.

## 1. Per-process contracts

Paths: `qnx/runtime/src/<name>.cpp` unless noted; `control.h` = `qnx/common/include/edgert_control.h`.

| Process | Inputs | Max input age | Execution budget | Output deadline | Failure action |
|---|---|---|---|---|---|
| **motiond** (50 Hz control) | SENSOR_FRAME messages from sensor_replayd (receiver thread, `motiond.cpp:49-113`); RiskResponse from riskd; ActuatorAck from actuatord; OperatorCommand (opctl) | Frame age = `sensor_age_ms` + local receive age must be <= 100 ms (`control.h:17`, `:55`); a risk reply must carry the request's sequence and `RISK_VALID` (`edgert_risk_adapter.h:42`) | 20 ms cycle (`control.h:14`; `ticker_open(cycle_ms)` `motiond.cpp:170`); overrun counted as a miss (`motiond.cpp:323`). Measured max exec 12080 us (`qnx_approach_rt_20261201-170455_stack.txt`), 7894 us over 30076 cycles (`qnx_soak_ram_20261201-125158_stack.txt`) | One ControlCommand per 20 ms cycle to actuatord (timed call 10 ms, `motiond.cpp:274`); one heartbeat pulse per cycle to safetyd | Bad/stale input: DEGRADED, SAFE_STOP after 10 cycles (`control.h:18`, `:75`). riskd call fails (10 ms deadline, `motiond.cpp:231`): input unhealthy. 5 consecutive failed actuator calls: `MOTION FAULT actuator`, override with ACTUATOR_TIMEOUT (`motiond.cpp:182`, `:289-295`) |
| **riskd** (risk engine) | RiskRequest (sensor frame + sequence) from motiond | Not checked in riskd; it reports `RISK_STALE_SENSOR` for old frames via the risk core (`accelerator/include/risk_types.h:19`) | Per request: mean 82 us, max 433-1445 us over 20 runs, 770 us over a 30076-cycle soak (`faults_20261203-054532_summary.txt`, `qnx_soak_ram_20261202-185059_stack.txt`); the caller bounds it with a 10 ms deadline, `motiond.cpp:231` | RiskResponse per request, sequence echoed | Frozen/dead: motiond's timed call fails and counts as unhealthy input; motiond itself reaches SAFE_STOP (`qnx_fault_freeze_riskd_20261201-124918_stack.txt`: `ACT ... applied=0 src=motiond reason=3`) |
| **actuatord** (the only place a speed is applied) | ControlCommand from motiond; SafetyCommand from safetyd; PULSE_SUPERVISOR from safetyd | Command gap <= 100 ms (`--cmd-timeout-ms`, `actuatord.cpp:30`, `:169`); supervisor pulse gap <= 100 ms, first pulse within 2000 ms of start (`control.h:167-168`) | Per command: mean 198 us, max 1419-3147 us over 20 runs, 2617 us over the soak (same sources) | ActuatorAck per command; refresh pulse to drive_sim every <= 20 ms with `--drive` (`actuatord.cpp:86-92`) | No command for 100 ms: applies 0, src=timeout (`actuatord.cpp:174-177`). Supervisor lost: latch SAFE_STOP, reason 9 (`actuatord.cpp:163-172`). Release of a latch refused unless supervisor pulses are fresh (`actuatord.cpp:138`) |
| **safetyd** (independent watchdog) | PULSE_HEARTBEAT (cycle counter) from motiond; OperatorCommand RESET forwarded by motiond | Heartbeat gap <= 60 ms, counter must advance, first beat within 500 ms (`control.h:120-121`, `SafetyMonitor::heartbeat/evaluate`) | Per loop iteration (10 ms receive timeout): mean 37.5 us, max 394-1046 us over 20 runs, 2271 us over the soak | PULSE_SUPERVISOR to actuatord every >= 20 ms (`safetyd.cpp:67-69`); SAFE_STOP SafetyCommand on trip (`safetyd.cpp:125-133`) | Trip: latch SAFE_STOP, reason HEARTBEAT_LOST (6), `SAFETYD trip` (`safetyd.cpp:121`). Reset accepted only while the heartbeat is fresh (`safetyd.cpp:84-85`) |
| **telemetryd** (not safety-related) | TelemetryEvent per sender via 256-entry rings, up to 16 events per message and a 5 ms timed call (`tele_tx.h:19`, `:51`, `:66`) | none | Not measured | JSON line per event; gap events from per-source sequence numbers (`telemetryd.cpp:65-68`) | Dead/frozen: senders never block; events counted as `tele_dropped` / `tele_failed` (`motiond.cpp:330`). No control effect: `qnx_fault_kill_telemetryd_20261201-124938_stack.txt` shows no trip. Counted: `tele_failed=122` in `qnx_fault_kill_telemetryd_20261202-015202_stack.txt` |

Before the first sensor frame motiond only sends heartbeats, no risk call and no actuator command (`motiond.cpp:204-206`).
The actuatord command timeout is not a latch: the next ControlCommand is applied again (`actuatord.cpp:115-118`).

Not in the "five", listed for completeness: `sensor_replayd` (harness source: replays a scenario CSV into motiond) and
`drive_sim` (software model of a hardware deadman: output 0 unless refreshed within 100 ms, `control.h:200`,
`drive_sim.cpp`; QNX: `qnx_fault_kill_actuatord_20261201-170511_stack.txt`, `qnx_fault_freeze_actuatord_20261201-170533_stack.txt`).

## 2. Safety state machine (Controller, `control.h:44-115`)

States: NORMAL (0), DEGRADED (1), SAFE_STOP (2), REARM_PENDING (3, item 9, only with `--state-dir`, which the stack scripts pass by default). Power-up state is DEGRADED (`control.h`, `Controller::state_`), or REARM_PENDING for a restarted motiond. SAFE_STOP and REARM_PENDING are latches.
Per cycle the order of evaluation is: (1) external stop, (2) latched handling or health check, (3) speed target.

| From | To | Guard (all must hold) | Code |
|---|---|---|---|
| any non-SAFE_STOP | SAFE_STOP | `external_stop` (safetyd or actuator override); reason = the override reason | `control.h:53` |
| DEGRADED/NORMAL | DEGRADED | input unhealthy (`!risk_valid` or age > 100 ms) and fewer than 10 consecutive unhealthy cycles | `control.h:70-76` |
| DEGRADED/NORMAL | SAFE_STOP | 10 consecutive unhealthy cycles (200 ms); reason SENSOR_STALE if age too high or risk core reported stale, else RISK_INVALID | `control.h:73-75` |
| NORMAL/DEGRADED | SAFE_STOP | healthy input and risk level CRITICAL for 5 consecutive cycles (100 ms); reason CRITICAL_RISK | `control.h:80-82` |
| DEGRADED | NORMAL | healthy for 25 consecutive cycles (500 ms) | `control.h:83-85` |
| SAFE_STOP | DEGRADED | `reset_request` and no `external_stop` and healthy and risk level not CRITICAL (this cycle only) | `control.h:64-68` |
| (start) | REARM_PENDING | motiond started with `--state-dir` and found the marker of an earlier incarnation (`edgert_rearm.h: detect_restart`); speed 0, reason REARM_PENDING (10) | `control.h` (`start_rearm_pending`), `motiond.cpp` |
| REARM_PENDING | SAFE_STOP | `external_stop` (the escalation keeps the real reason) | `control.h` (same rule as for every non-SAFE_STOP state) |
| REARM_PENDING | DEGRADED | `reset_request` and no `external_stop` and healthy and not CRITICAL **and** at least 25 consecutive healthy cycles seen since the start (`rearm_healthy_cycles`) | `control.h` |

While `reset_request` is set motiond forces `external_stop` to false (`motiond.cpp:244-245`), so in the running system the
"no `external_stop`" guard does not block a reset that safetyd has already accepted. The next actuator reply or call
failure sets the override again.

Speed target (`control.h:89-97`): NORMAL = min(1000, max_safe_speed); DEGRADED = min(250, max_safe_speed if valid);
SAFE_STOP = 0. Reductions apply immediately, increases are limited to +10 mm/s per cycle.

### Fault precedence

There is no numeric priority between causes. Two rules decide which reason is reported:
- External stops are applied before the Controller's own checks in a cycle (`control.h:53` precedes `:58`).
- The first latch keeps its reason: neither the Controller (`control.h:53`) nor actuatord (`actuatord.cpp:132`, `:158`)
  overwrites a latched reason. One exception: an external stop replaces the REARM_PENDING reason in the Controller.

| Class | Source | Reason | Who latches | Path |
|---|---|---|---|---|
| external | safetyd supervisor lost (safetyd dead/frozen) | SUPERVISOR_LOST (9) | actuatord itself, then motiond follows via the ack override | `actuatord.cpp:163`; `qnx_fault_kill_safetyd_20261201-124736_stack.txt` (`ACT SUPERVISOR_LOST t_ms=93062 gap_ms=109`) |
| external | motiond heartbeat lost / frozen counter | HEARTBEAT_LOST (6) | safetyd -> actuatord | `safetyd.cpp:125-133`; `qnx_fault_kill_motiond_20261201-124657_stack.txt` |
| external | actuatord not answering 5 cycles | ACTUATOR_TIMEOUT (7) | motiond (`override_stop`) | `motiond.cpp:289-295`; `qnx_fault_kill_actuatord_20261201-124817_stack.txt` |
| controller | stale/missing sensor input | SENSOR_STALE (1) | motiond Controller | `control.h:74` |
| controller | invalid or low-confidence risk response, or riskd not answering | RISK_INVALID (3) | motiond Controller | `control.h:74` |
| controller | sustained CRITICAL risk | CRITICAL_RISK (5) | motiond Controller | `control.h:81-82` |

SENSOR_STALE and RISK_INVALID share the unhealthy counter; the reason latched is that of the 10th cycle. CRITICAL_RISK is
only evaluated while the input is healthy. Reason `REARM_PENDING` (10) is emitted only with `--state-dir`. Reasons `RISK_STALE` (2), `DEADLINE_MISS` (4) and `COMMAND_INVALID` (8) exist
in the enum (`edgert_protocol.h:44-56`) but nothing in the runtime emits them. A control-loop deadline miss is counted and
logged (`motiond.cpp:323`), it does not stop the vehicle.

### Actuator latch (actuatord)

Independent of the Controller state. Starts unlatched with applied speed 0 (latched at once on a
detected restart, see REARM_PENDING below).

| From | To | Guard | Code |
|---|---|---|---|
| unlatched | latched | SafetyCommand with state SAFE_STOP; reason copied from the command | `actuatord.cpp:132-136` |
| unlatched | latched | no advancing supervisor pulse for > 100 ms, or none within 2000 ms of start; reason SUPERVISOR_LOST | `actuatord.cpp:163-172`, `control.h:166-186` |
| latched | latched | SafetyCommand DEGRADED while supervisor pulses are not fresh: release refused, reply RELEASE_REFUSED | `actuatord.cpp:138-143` |
| latched | unlatched | SafetyCommand DEGRADED while supervisor pulses are fresh; applied stays 0 | `actuatord.cpp:144-148` |

While latched every ControlCommand applies 0 (`actuatord.cpp:117`). actuatord does not authenticate the sender of a
SafetyCommand: "only safetyd releases" holds by convention, not by enforcement.

### Watchdog trip (safetyd)

| From | To | Guard | Code |
|---|---|---|---|
| armed | tripped | heartbeat gap > 60 ms | `control.h:139-144` |
| armed | tripped | a beat repeats the previous cycle counter | `control.h:130-132` |
| armed | tripped | no first beat within 500 ms of start | `control.h:141-143` |
| tripped | armed | operator reset accepted (heartbeat fresh and actuatord acknowledged the release with a matching GENERIC_ACK within 10 ms; on RELEASE_REFUSED or anything else safetyd stays tripped and answers REJECTED) | `safetyd.cpp:84-98` |

On a trip safetyd repeats the SAFE_STOP command until actuatord acknowledges it (`safetyd.cpp:117-133`).

### REARM_PENDING (item 9)
A process that restarts does not know what its previous incarnation had latched. With `--state-dir DIR` (off in the bare binaries; on by default in the stack scripts, `REARM=0` disables it) each of actuatord, safetyd and
motiond writes `DIR/<name>.started` at start; finding the file means "restart". The restarted process then comes up stopped and cannot leave by itself:
- actuatord: latched at once, reason REARM_PENDING (10), output 0, `ACT REARM_PENDING`; released only by the existing guarded path (SafetyCommand DEGRADED from safetyd, which needs an operator reset, and only while safetyd's supervisor pulses are fresh, `actuatord.cpp:138`).
- safetyd: its monitor starts tripped (`SafetyMonitor::trip_now`), sends SAFE_STOP with reason REARM_PENDING to actuatord, and is cleared only by an operator reset that arrives while motiond's heartbeats are fresh (`safetyd.cpp`).
- motiond: Controller starts in REARM_PENDING (table above); the operator reset path accepts a reset in SAFE_STOP and in REARM_PENDING.
Guards on the way out, all required: operator reset request, safetyd heartbeat fresh, actuatord supervisor fresh, inputs healthy for 25 cycles and now, risk not CRITICAL, no external stop.
Limitation: the running clients connect once at start and have no reconnect logic (`connect_retry` at startup only), so restarting one server alone leaves its clients with a dead connection;
REARM_PENDING covers the case that matters, a restart of all latch holders (actuatord, safetyd, motiond), where a restarted pair would otherwise drive again without an operator reset.

### Reset rules

Operator path: opctl -> motiond -> safetyd -> actuatord, then motiond's Controller (`motiond.cpp:61-93`, `safetyd.cpp:77-109`).
1. motiond answers NOT_LATCHED unless its state is SAFE_STOP or REARM_PENDING (`motiond.cpp:72-73`).
2. motiond forwards the reset to safetyd (timed call 50 ms). safetyd accepts only while its heartbeat is fresh (<= 60 ms
   old and at least one beat), then tells actuatord to release the latch (`safetyd.cpp:84-98`).
3. actuatord releases the latch only if the supervisor pulses are fresh; it stays at 0 (`actuatord.cpp:138-148`).
4. motiond holds `reset_request` for 25 cycles (500 ms, `motiond.cpp:47`). The Controller leaves SAFE_STOP (or REARM_PENDING) only while
   inputs are healthy and not CRITICAL; otherwise the reset is reported rejected after the hold (`motiond.cpp:251-257`).
5. After release the state is DEGRADED, and 25 healthy cycles are needed to reach NORMAL.
A reset is therefore refused while safetyd is dead or frozen (host test `test_safetyd_loss_latches_the_actuator`; QNX: `qnx_reset_refusal_20261202-015144_stack.txt`).
