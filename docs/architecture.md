# Architecture

QNX 8.0 processes joined by synchronous messages and pulses. Everything below runs in one guest (QEMU, x86_64) except
the ESP32, which is **pending**: there is no code or measurement for it in this repository yet.

```mermaid
flowchart TB
    subgraph guest["QNX 8.0 guest (virtual machine)"]
        direction TB
        sensor["sensor_replayd (prio 30)<br/>scenario source"]
        opctl["opctl<br/>operator reset"]
        motion["motiond (prio 50)<br/>50 Hz control, SAFE STOP latch"]
        risk["riskd (prio 50)<br/>risk engine"]
        safety["safetyd (prio 60)<br/>heartbeat watchdog"]
        act["actuatord (prio 55)<br/>only place a speed is applied"]
        drive["drive_sim (prio 58)<br/>software model of a deadman"]
        tele["telemetryd (prio 20)<br/>no control role"]

        sensor -- "SensorMsg (MsgSend)" --> motion
        opctl -- "OperatorCommand (MsgSend)" --> motion
        motion -- "RiskRequest / RiskResponse (MsgSend, 10 ms)" --> risk
        motion -- "ControlCommand / ActuatorAck (MsgSend, 10 ms)" --> act
        motion -. "heartbeat pulse every 20 ms" .-> safety
        motion -- "forwarded reset (MsgSend, 50 ms)" --> safety
        safety == "SafetyCommand: stop or release (MsgSend, 10 ms)" ==> act
        safety -. "supervisor pulse" .-> act
        act -. "refresh pulse, at least every 20 ms" .-> drive
        motion -. "batched events" .-> tele
        safety -. "batched events" .-> tele
        act -. "batched events" .-> tele
    end

    esp["ESP32 external deadman<br/>PENDING"]
    guest -. "PENDING: signal and transport not documented yet" .-> esp

    classDef pending stroke-dasharray: 6 4,fill:none;
    class esp pending;
```

Solid arrows are messages (the caller waits for a reply), dotted arrows are pulses or non-blocking sends, and the thick
arrow is the stop path that does not pass through `motiond`.

## IPC paths

- All control-path calls from `motiond` and `safetyd` to a server that may be frozen go through a worker thread with a
  deadline (`TimedCaller`), because `TimerTimeout` alone did not release a client blocked on a stopped server.
- Telemetry goes into a 256-entry ring; a low-priority thread sends up to 16 events per message with a 5 ms timed call.
  A full ring or a dead `telemetryd` drops events and never blocks a sender.
- Clients connect once at start. There is no reconnect after a server restarts on its own.
- Message layouts: [ipc_protocol.md](ipc_protocol.md). Per-process contracts: [contracts.md](contracts.md).

Priorities are the SCHED_FIFO values the stack scripts pass with `RT=1`.

## Deadman layers

| Layer | Watches | Limit | Action | Does not cover |
|---|---|---|---|---|
| `motiond` controller | sensor age, risk reply | 100 ms age; 10 unhealthy cycles | DEGRADED, then SAFE STOP | `motiond` itself failing |
| `safetyd` | `motiond` heartbeat counter | 60 ms | SAFE STOP sent to `actuatord` | `actuatord` failing |
| `actuatord` command timeout | `motiond` commands | 100 ms | apply 0 (not latched) | commands that keep arriving but are wrong |
| `actuatord` supervision | `safetyd` pulses | 100 ms | latch SAFE STOP | `actuatord` failing |
| `drive_sim` (model) | `actuatord` refresh | 100 ms | output 0 | guest freeze or kernel loss; a wedged loop that keeps refreshing |
| ESP32 (**pending**) | pending | pending | pending | pending |

`drive_sim` runs inside the same guest as everything it protects against, so it stops when the guest does. Covering that
case is the intended job of an external deadman. Until its results land, treat it as uncovered
([fmea.md](fmea.md)).

## Restart

With `--state-dir`, `actuatord`, `safetyd` and `motiond` come up stopped (REARM_PENDING) after a restart and need an
operator reset. See [safety_policy.md](safety_policy.md).
