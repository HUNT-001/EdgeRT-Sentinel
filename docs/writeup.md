# EdgeRT Sentinel: write-up (DRAFT)

Every number below is in `docs/results/evidence.json` with its source file. "QNX" means QNX 8.0 on x86_64 under QEMU
emulation: software behaviour, not target-hardware timing.

## Problem

A robot's speed command must go to zero when something in the control path fails, including the part that is supposed
to notice failures. I built a small runtime where each of those failures has a named process that catches it, and
then injected them on QNX to see what actually happens.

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
all services -> telemetryd (no control role)
```

- `motiond` decides speed; SAFE STOP is latched and needs an operator reset with healthy inputs.
- `safetyd` watches only motiond's heartbeat and commands actuatord directly.
- `actuatord` watches `safetyd` in turn and latches by itself if it disappears.
- Calls to servers that may be frozen are bounded by a worker thread with a deadline.
- Telemetry never blocks a sender.

Contracts and transition tables: [contracts.md](contracts.md).

## Why QNX

The control path is small processes joined by synchronous message passing and pulses, with SCHED_FIFO priorities.
One finding was specific to this model: a client blocked in REPLY state is not released by `TimerTimeout` while the
server is stopped, so a SIGSTOP'd `riskd` or `actuatord` stalled the control loop until I moved those calls to a worker
thread with a deadline.

## Fault results on QNX

At least 30 runs per case; 430 captures in total, including four sensor-fault scenarios not shown here. Times are ms from injection, min / median / max.

| Fault (kill ; freeze) | Caught by | Detection | Zero output |
|---|---|---|---|
| motiond | safetyd watchdog | 46/57/70 ; 48/57/66 | actuatord 47/59/72 ; 50/60/70 |
| safetyd | actuatord supervision | 83/97/111 ; 75/92/111 | actuatord 83/97/112 ; 75/92/111 |
| actuatord | motiond, drive_sim | controller 102/161/201 ; 102/165/211 | drive_sim 77/91/113 ; 81/97/110 |
| riskd | motiond | 3/38/97 ; 13/60/100 | actuatord 181/189/199 ; 181/194/200 |
| telemetryd | nothing needed | none | none |

What was not clean: 4 of 430 captures had a safety trip that the injected fault does not explain (all in the fail-safe
direction), and 2 of 432 jobs produced no capture (one guest kernel shutdown, one hang). Causes are unknown.

An operator reset after `safetyd` is killed is refused (single run).

## Timing on QNX

- Two 10-minute soaks with logs in RAM: 30127 cycles, 0 deadline misses, 3382 µs max release lateness (older runtime,
  2026-11-22); 30076 cycles, 0 misses, 3 late cycles, 8793 µs max lateness (2026-12-01). Two runs; lateness varies.
- With logs on the emulated disk the whole stack stalled and `safetyd` tripped (heartbeat gap 168 ms). The stop worked,
  the run did not complete cleanly.
- IPC round trip to `riskd`: p50 82.4 µs, p99 193.2 µs, max 882.2 µs.

## Risk engine and FPGA

One fixed-point specification, three implementations (Python, C++, HLS) required to agree bit for bit: 10,096
equivalence vectors with 0 errors, and 1125 frames over QNX IPC with 0 mismatches. C synthesis for an Artix-7
xc7a100t: II = 1, 21,213 LUT (33%), 20 DSP, estimated clock 6.603 ns against an 8 ns target. These are synthesis
estimates; nothing has run on a board.

## Limits

- A frozen or dead `actuatord` cannot apply a stop. Real hardware needs a deadman at the drive; `drive_sim` only models it,
  and would not catch a loop that keeps pulsing while wedged.
- `safetyd` is one process and actuatord does not authenticate who releases its latch.
- Thresholds are engineering choices, not derived from a standard or validated on a plant.
- No KVM and no target hardware, so no real-time claim beyond the emulated captures.
- Low-priority CPU load, concurrent faults and recovery timing have not been tested.

## TODO before submission

- [ ] Demo video link and screenshots
- [ ] Team and roles
- [ ] Commit or repoint the HLS reports that `evidence.json` cites but git ignores
