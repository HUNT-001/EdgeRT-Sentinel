# Proposal: keep the stack threads at their launch priorities

2026-12-11. **Merged into main on 2026-12-11** (written while it was under evaluation on `fix/fixed-priority-channels`).

## Problem

Under 4 busy loops at SCHED_FIFO 50 on the Pi, safetyd tripped only after the load ended (about 10,008 ms in 10 of 10
runs) and the software drive output stayed at 980-990 of 1000 throughout. The external deadman tripped at 105-126 ms.
Source: `docs/results/esp32/esp32_20261210-232640_summary.txt`.

safetyd's watchdog loop and motiond's control loop were running at priority 10, not the 60 and 50 they are launched with.

## Cause (reproduced)

`qnx/repro/pulseprio.c` (no EdgeRT code), Raspberry Pi 4, QNX 8.0, 2026-12-11. A thread set to FIFO 60:

| Receives | As the runtime does it | Pulse carries priority 60 | Fixed-priority channel |
|---|---|---|---|
| pulse from a thread at 30 | **30** | 60 | 60 |
| pulse from a thread at 50 | **50** | 60 | 60 |
| timer pulse | **10** | 60 | 60 |
| then a receive that times out | **10** | 60 | 60 |
| message from a thread at 30 (while serving, and after reply) | **30** | **30** | 60 |

With the process started at priority 15, the timer pulse left the thread at 15: it falls back to the process's starting priority.

The chain in the stack:
1. `ticker_open` makes motiond's timer pulse with `SIGEV_PULSE_PRIO_INHERIT`: the control loop drops to 10 on its first tick.
2. motiond's heartbeat (`client_pulse`, also `SIGEV_PULSE_PRIO_INHERIT`) carries that to safetyd: the watchdog loop drops to 10.

Effect, 10 ms timer under 4 loops at 50 for 3 s, 3 tries each, same result every time:

| Variant | Lowest priority seen | Longest gap between wake-ups |
|---|---|---|
| as the runtime does it | 10 | **2,982 ms** |
| pulse carries priority 60 | 60 | 11 ms |
| fixed-priority channel | 60 | 11 ms |

## Proposed fix

Create both kinds of channel with `_NTO_CHF_FIXED_PRIORITY`, in `qnx/runtime/src/ipc_qnx.cpp` only:

```diff
 Server* server_open(const char* name) {
-    name_attach_t* a = name_attach(nullptr, name, 0);
-    if (!a) return nullptr;
+    // A server thread keeps the priority it was given: without this it takes the priority of whoever last sent to it.
+    const int chid = ChannelCreate(_NTO_CHF_FIXED_PRIORITY | _NTO_CHF_DISCONNECT | _NTO_CHF_COID_DISCONNECT | _NTO_CHF_UNBLOCK);
+    if (chid == -1) return nullptr;
+    dispatch_t* d = dispatch_create_channel(chid, 0);
+    if (!d) { ChannelDestroy(chid); return nullptr; }
+    name_attach_t* a = name_attach(d, name, 0);
+    if (!a) { dispatch_destroy(d); return nullptr; }
     return new Server{a, 0, 0};
 }
@@ Ticker* ticker_open(uint32_t period_ms) {
-    t->chid = ChannelCreate(0);
+    t->chid = ChannelCreate(_NTO_CHF_FIXED_PRIORITY);
```

On the Pi, `scripts/qnx_priocheck.sh` fails on the old build (5 threads at the wrong priority) and passes on the fixed one (all 9).
`timedcall_test`, `ipc_test` and the latch cases pass on the fixed build.

Not chosen: sending pulses with an explicit priority. It fixes the two pulse paths, but servers would still drop to a
client's priority on every message, and each new sender would have to get the number right.

## Who calls whom, and at what priority

"Old build" is what `pidin` showed before the fix. "Now" is the branch: fixed-priority channels, plus actuatord moved from
55 to 61 and drive_sim from 58 to 62 (launch arguments only; no safety logic).

| # | Client thread (old build / now) | Server thread (old build / now) | Kind | Carries |
|---|---|---|---|---|
| 1 | safetyd call worker (60 / 60) | actuatord loop (the caller's 60 / 61) | message, 10 ms deadline | SAFE_STOP, release |
| 2 | safetyd watchdog (10 / 60) | actuatord loop (10 / 61) | pulse | "supervisor alive" |
| 3 | motiond control (10 / 50) | safetyd watchdog (10 / 60) | pulse | heartbeat |
| 4 | motiond actuator worker (50 / 50) | actuatord loop (50 / 61) | message, 10 ms | speed command |
| 5 | motiond risk worker (50 / 50) | riskd (50 / 50) | message, 10 ms | risk request |
| 6 | actuatord loop (10 or 50 / 61) | drive_sim (the sender's / 62) | pulse | drive refresh |
| 7 | drive_sim (10 / 62) | serial driver (inherits the caller; not our channel) | write | keepalive to the board |
| 8 | sensor_replayd (30 / 30) | motiond receiver (30 / 45) | message | sensor frame |
| 9 | motiond receiver's worker (45 / 45) | safetyd watchdog (45 / 60) | message | operator reset |
| 10 | opctl (10 / 10) | motiond receiver (10 / 45) | message | operator reset |
| 11 | telemetry senders (20 / 20) | telemetryd (20 / 20) | message, 5 ms | events |
| - | motiond's timer | motiond control (10 / 50) | pulse | 20 ms tick |

**Now: in every pair the server is at or above its caller** (`host/tests/test_launch_priorities.py`).

With the fix alone (actuatord 55), pairs 1 and 2 were a new inversion: safetyd at 60 calling into a server at 55.

## Which loads can delay a safety stop

A busy load at priority L on **all four cores** delays every thread at priority L or lower (SCHED_FIFO: equal priority waits too).
One busy core delays nothing, because the threads move to another core.

| Load priority L | Old build | Fix alone (55 / 58) | Fix and 61 / 62 |
|---|---|---|---|
| 1-9 | no delay | no delay | no delay |
| 10-49 | **delayed for as long as the load lasts** | no delay | no delay |
| 50-54 | delayed | safetyd trips, actuatord applies (**measured at 50**) | same (**measured at 50**) |
| 55-59 | delayed | safetyd's stop blocked at actuatord | safetyd trips, actuatord applies (**measured at 56**) |
| 60 | delayed | safetyd starves | safetyd starves; actuatord should stop on supervisor loss (not measured) |
| 61 | delayed | only the board | drive_sim's own deadman should zero the output (not measured) |
| 62-63 | delayed | only the board | only the board (**measured at 63** with the fix alone) |

From 30 up the sensor source also starves, which motiond treats as stale data. No load is worse than on the old build.

actuatord and drive_sim now run above safetyd. Both only act when a message or timer wakes them, so they do not hold a core.

## Measured on the Pi with the ESP32 board (fix alone, 55 / 58)

10 runs each, 2026-12-11. Source: `docs/results/esp32/esp32_20261211-031613_summary.txt`. Times are min / median / max
after the load started.

| | 4 loops at 50 for 10 s | 4 loops at 63 for 8 s |
|---|---|---|
| Board tripped | 0 of 10 | 10 of 10, at 101 / 112 / 124 ms |
| safetyd tripped | 10 of 10, at 75 / 82.5 / 93 ms | 10 of 10, at 8001 / 8001 / 8002 ms (after the load) |
| Software drive output during the load | 0 after the trip | stayed at 1000 |

In 4 of the 10 runs at priority 50 the keepalives to the board slowed during the load (worst gap 55 ms, timeout 100 ms).
Cause not established.

## Measured with 61 / 62

10 runs each, 2026-12-11, 4 loops for 10 s. Source: `docs/results/esp32/esp32_20261211-042619_summary.txt`. Times are
min / median / max after the load started; the three coincided to the millisecond in every run.

| | priority 56 | priority 50 |
|---|---|---|
| safetyd trip, actuatord applies 0, drive output 0 | 84 / 87.5 / 92 ms | 80 / 86.5 / 91 ms |
| Board stayed armed through the load | 10 of 10 | 10 of 10 |
| Non-zero command applied after the trip | 0 of 10 | 0 of 10 |

Keepalives to the board slowed during the load in 5 of 10 runs at each priority (gaps up to 54.5 ms, timeout 100 ms). Cause not established.

## Other risks

- The control loop now really runs at 50, above sensor_replayd (30) and telemetryd (20). Before, it ran below both.
- **Every earlier timing result was measured with the old behaviour.** It stays true for that build and does not carry over.

## Deadline misses: what motiond counts

`motiond.cpp` counts two different things:
- `misses`: execution time from **the moment the cycle woke up** exceeded 20 ms (`now - wake > cycle`).
- `late`: the wake-up was more than 5 ms after **the absolute schedule** (`start + k * period`).

A cycle that wakes 10 s late and runs for 1 ms is therefore not a miss. Ticks queue up while the thread is starved and are then
run back to back, which is the "about 500 late cycles, 0 misses".

Check of the published claims: of 1,125 distinct `MOTION summary` lines in `docs/results`, 1,056 have worst lateness plus worst
execution under 20 ms, so no cycle in them finished after its next release by either definition. That includes every healthy
run and RAM soak cited in `evidence.json` (e.g. Pi `approach`: 476 cycles, 573 us worst lateness) - **those claims hold.**
Of the other 69, 67 report 0 misses; they include the runs that stall the stack on purpose (stack_stop, guest_stop,
load_equal), loaded fault runs and the disk-logging soaks. "0 misses" must not be quoted for those without the lateness.

## Not fixed by this

1. On the old build, in 8 of 10 runs, after the load ended, the actuator's command timeout set the output to 0 and then accepted motiond's next
   command (990 or 1000) before safetyd's stop arrived. The command timeout does not latch. With the fix this did not occur
   in 20 runs, but the behaviour of the timeout is unchanged.
2. The `misses` counter does not see a late release (above).

Both deserve their own decision.

## Before merging

1. QNX re-runs: Pi fault set, KVM 30-pass set, the ESP32 cases, a 10-minute soak.
2. Update the docs that quote priorities (`docs/architecture.md`, `docs/safety_policy.md`) and add the new evidence.
