# Architecture

QNX 8.0 processes joined by synchronous messages and pulses. The same stack has run in a virtual machine (QEMU, x86_64,
TCG or KVM) and on a Raspberry Pi 4 (4 GB, measured over Wi-Fi SSH; n = 10 per fault case). An ESP32-S3 external deadman
has run on a real board in two ways: through QEMU serial passthrough from the virtual machine, and on the Pi's mini UART.
Its enable output is not connected to anything, and `drive_sim` is a software model of a deadman.

```mermaid
flowchart TB
    subgraph guest["QNX 8.0: x86_64 virtual machine (KVM or TCG), or Raspberry Pi 4"]
        direction TB
        sensor["sensor_replayd (prio 30)<br/>scenario source"]
        opctl["opctl<br/>operator reset"]
        motion["motiond (prio 50)<br/>50 Hz control, SAFE STOP latch"]
        risk["riskd (prio 50)<br/>risk engine"]
        safety["safetyd (prio 60)<br/>heartbeat watchdog"]
        act["actuatord (prio 61)<br/>only place a speed is applied"]
        drive["drive_sim (prio 62)<br/>software model of a deadman"]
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

    esp["ESP32-S3 external deadman<br/>enable output (GPIO4): not connected"]
    drive -. "serial keepalive every 20 ms (--esp32): QEMU passthrough, or Pi mini UART /dev/ser1" .-> esp

    classDef unwired stroke-dasharray: 6 4;
    class esp unwired;
```

Solid arrows are messages (the caller waits for a reply), dotted arrows are pulses or non-blocking sends, and the thick
arrow is the stop path that does not pass through `motiond`. The dashed box marks a board whose output drives nothing.

## IPC paths

- All control-path calls from `motiond` and `safetyd` to a server that may be frozen go through a worker thread with a
  deadline (`TimedCaller`), because `TimerTimeout` alone did not release a client blocked on a stopped server.
- Telemetry goes into a 256-entry ring; a low-priority thread sends up to 16 events per message with a 5 ms timed call.
  A full ring or a dead `telemetryd` drops events and never blocks a sender.
- Clients connect once at start. There is no reconnect after a server restarts on its own.
- Message layouts: [ipc_protocol.md](ipc_protocol.md). Per-process contracts: [contracts.md](contracts.md).

Priorities are the SCHED_FIFO values the stack scripts pass with `RT=1`. Server threads and the periodic timer use fixed-priority
channels (`_NTO_CHF_FIXED_PRIORITY`), so a message or pulse does not change the receiver's priority; `actuatord` and `drive_sim` sit
above `safetyd`, which calls them. Before 2026-12-11 the watchdog and control loops ran at 10 instead; most results in this repository
were measured then. See [safety_policy.md](safety_policy.md), "Independent watchdog".

## Deadman layers

| Layer | Watches | Limit | Action | Does not cover |
|---|---|---|---|---|
| `motiond` controller | sensor age, risk reply | 100 ms age; 10 unhealthy cycles | DEGRADED, then SAFE STOP | `motiond` itself failing |
| `safetyd` | `motiond` heartbeat counter | 60 ms | SAFE STOP sent to `actuatord` | `actuatord` failing |
| `actuatord` command timeout | `motiond` commands | 100 ms | apply 0 (not latched) | commands that keep arriving but are wrong |
| `actuatord` supervision | `safetyd` pulses | 100 ms | latch SAFE STOP | `actuatord` failing |
| `drive_sim` (software model, not hardware) | `actuatord` refresh | 100 ms | output 0 | guest freeze or kernel loss; a wedged loop that keeps refreshing |
| ESP32-S3 (real board, **output not connected**) | keepalives from `drive_sim` | 100 ms | enable low, latched; button to re-arm | failure of the board itself; a lost serial link was not tested |

`drive_sim` runs inside the same guest as everything it protects against, so it stops when the guest does. Covering that
case is the job of the external deadman: `drive_sim --esp32` sends a keepalive only while its own deadman is healthy.
The board tripped on a stopped virtual machine (10 of 10) and on every process stopped with SIGSTOP on the Pi
(`stack_stop`, 10 of 10; the kernel keeps running, so this is **not** an OS freeze). A real OS freeze or kernel loss on
the Pi was not tested, and the board's output drives nothing, so a trip stops no actuator yet. Results and limits:
[fmea.md](fmea.md), [board notes](../hw/esp32_deadman/README.md). Pi bring-up: [rpi_bringup.md](rpi_bringup.md).

## Restart

With `--state-dir`, `actuatord`, `safetyd` and `motiond` come up stopped (REARM_PENDING) after a restart and need an
operator reset. See [safety_policy.md](safety_policy.md).
