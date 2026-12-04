# Architecture

QNX 8.0 processes joined by synchronous messages and pulses. All results so far come from one virtual machine (QEMU,
x86_64). Two things are **pending**: the Raspberry Pi 4 (the binaries cross-compile, nothing has run on it) and the
ESP32-S3 external deadman (firmware compiles, it has not run on a board).

```mermaid
flowchart TB
    subgraph guest["QNX 8.0: x86_64 virtual machine today, Raspberry Pi 4 PENDING"]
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

    esp["ESP32-S3 external deadman<br/>enable output (GPIO4)<br/>PENDING"]
    drive -. "PENDING: serial keepalive every 20 ms (--esp32)" .-> esp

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
| ESP32-S3 (**pending**) | keepalives from `drive_sim` | 100 ms | enable low, latched; button to re-arm | failure of the board itself |

`drive_sim` runs inside the same guest as everything it protects against, so it stops when the guest does. Covering that
case is the job of the external deadman: `drive_sim --esp32` sends a keepalive only while its own deadman is healthy.
The ESP32 row is the design, not a result; until results land, treat the case as uncovered ([fmea.md](fmea.md),
[board notes](../hw/esp32_deadman/README.md)). Pi bring-up: [rpi_bringup.md](rpi_bringup.md).

## Restart

With `--state-dir`, `actuatord`, `safetyd` and `motiond` come up stopped (REARM_PENDING) after a restart and need an
operator reset. See [safety_policy.md](safety_policy.md).
