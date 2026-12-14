# Demo script (target 4:00, limit 3:30 to 4:00)

Labels to show on screen, every time: **"QEMU / KVM virtual machine"** on any virtual-machine clip or number,
**"Raspberry Pi 4, over Wi-Fi SSH"** on any Pi clip or number, and **"drive_sim: software model"** wherever a deadman
output is shown. Workbench live mode is a host simulation and must not stand in for a QNX run.

Replay shots use the workbench (`edgert workbench`, then **Recorded replay**) and its causal timeline. The Pi and board
shots are filmed or taken from their logs; there is no workbench replay for them.

**Who films what.** Each shot carries a tag. **[YOU FILM]**: a physical shot (the Pi, the ESP32 board) or a screen
recording of the workbench or terminal that only you can run. **[EDITOR]**: made in editing from text, a slide or a
table in this repo; no filming. The operator-story shot is a screen recording of one existing QNX recording, so it
needs no QNX run.

---

### 0:00 - 0:15 Title and problem  [EDITOR]

**Screen:** title "EdgeRT Sentinel: a QNX safety runtime"; one line under it.

> "A robot must stop safely when its own software fails, including the software that is supposed to notice the failure."

### 0:15 - 0:45 Architecture  [EDITOR]

**Screen:** slide drawn from [architecture.md](architecture.md): five processes, `drive_sim` (software model), the
ESP32-S3 with its output marked "not connected".

> "Five processes. Motion control decides the speed, the risk engine advises it, and the actuator is the only place a
> speed is applied. Telemetry has no control role. Supervision is independent: a safety process watches motion's
> heartbeat, and the actuator watches the safety process. Behind the actuator is a deadman, modelled in software. An
> external ESP32 board watches for the whole system dying; its output is not yet wired to anything."

### 0:45 - 1:15 Healthy approach run on the Pi  [YOU FILM]

**Screen:** the Pi on camera, its console showing the `approach` run and the `MOTION summary` line
(`cycles=476 misses=0 late=0 max_late_us=573`, measured before the priority fix (builds older than 9cd0c37), from
[run_20261206-005453_summary.txt](results/pi4/run_20261206-005453_summary.txt)). Label: Raspberry Pi 4, over Wi-Fi SSH.

> "This is the healthy case on a Raspberry Pi 4, driven over Wi-Fi. The robot approaches an obstacle, the risk engine
> lowers the speed limit, and it stops. 476 control cycles, no deadline misses."

If the run is filmed fresh, read the numbers from that run's own summary line. This recorded run is on the build before
the latch-release fix; say "recorded 6 December" rather than implying it is the latest build.

### 1:15 - 2:05 The operator story: fault, trip, latch, reset, REARM_PENDING, normal  [YOU FILM: screen recording]

**Screen:** workbench **Recorded replay**, recording `qnx_rearm_double_restart_rearm_20261203-021713` (virtual machine,
`hold_far` scenario). Play it once and pause on each beat; the timeline and state strip carry the labels. Numbers are
from this one recording, measured before the priority fix (builds older than 9cd0c37) ([log](results/runtime/qnx_rearm_double_restart_rearm_20261203-021713_stack.txt)).

| Beat | On screen | Narration |
|---|---|---|
| 1 Fault | `INJECT action=kill target=motiond` at t_ms 316903 | "I kill the motion controller." |
| 2 Trip | `watchdog_trip` (gap 71 ms), then `ACT applied=0 src=safetyd` at 316973 | "Its heartbeat stops. The safety process trips and tells the actuator to stop: zero speed 70 milliseconds after the kill." |
| 3 Latch | state strip stays SAFE STOP; `restart_all` marker at 318016 | "The stop is latched. Nothing the software does by itself releases it. I restart the processes anyway." |
| 4 REARM_PENDING | `ACT REARM_PENDING`, `MOTION REARM_PENDING` (318127 / 318154), `reason=10`, speed 0 | "Here is the hole I found. Without a guard the restarted processes forgot the stop and the robot drove again, 10 runs out of 10 with no operator. Now they come up stopped, in rearm-pending: 0 out of 10." |
| 5 Operator reset | `reset_request` at 323301, `operator_reset` at 323361 | "Only an operator reset, with healthy inputs, releases it." |
| 6 Normal | DEGRADED at 323363 (10 mm/s), NORMAL at 323863 | "Speed ramps back, and half a second later the state is normal." |

Over 30 runs in the virtual machine, the drive output reached 0 45 to 67 milliseconds after a motiond kill; on the
Pi, ten runs, median 56 (fixed build; [VM](results/repeats/faults_20261211-044646_summary.txt),
[Pi](results/repeats/faults_20261214-184845_summary.txt)). The 10 / 10 versus 0 / 10 figures are
virtual machine, TCG emulation ([safety_policy.md](safety_policy.md)). Say "virtual machine"; it is not hardware timing.

**Check before filming:** the viewer's state list includes "REARM PENDING" (state 3), so it should appear in the state
strip. I have not looked at this recording rendered; confirm that label and the `operator_reset` markers are on screen.
If they are not, film the log lines next to the state strip rather than narrating a label that is not visible.

### 2:05 - 2:25 Freeze actuatord  [YOU FILM: screen recording]

**Screen:** replay `qnx_fault_freeze_actuatord_20261203-021402` (label: "measured before the priority fix (builds older than 9cd0c37)"); highlight `DRIVE ... output=0 src=deadman`.

> "Now the actuator itself freezes. No software command can reach it. The deadman stops seeing refreshes and drives the
> output to zero. Here it is a software model; real hardware needs a real one."

### 2:25 - 2:45 Freeze the whole OS: the ESP32  [YOU FILM: board and screen]

**Screen:** (the virtual-machine clip and its log were measured before the priority fix (builds older than 9cd0c37)) the board on camera, then its `ESP trip` report line (for example
`ESP trip t_us=17111628 gap_us=100008 ...` in [set 1](results/esp32/esp32_20261206-034903_console.log.gz)). The onboard
LED turns **steady red** when the board latches. Label: virtual machine stopped from the host, board on a USB-UART
through QEMU passthrough.

> "If the whole operating system freezes, everything inside it stops with it. The ESP32 sits outside. I stop the virtual
> machine; the keepalives stop, and in 10 of 10 runs the board trips after 100 milliseconds and stays latched. Its output
> is not wired to anything yet."

**Do not say or show:**
- "the LED goes dark": the onboard LED goes red. A dark LED needs an external LED on GPIO4 with a pull-down, and no run
  used one.
- that the Pi was frozen: the Pi `stack_stop` case stops every process with SIGSTOP but the kernel keeps running, so
  it is **not** an OS freeze. If a Pi clip is shown, label it "all processes stopped", and 10 of 10 trips in 100.001 to
  100.009 ms.
- a real OS freeze or kernel loss on the Pi: it was not tested.

### 2:45 - 2:55 Kill safetyd  [YOU FILM: screen recording]

**Screen:** replay `qnx_fault_kill_safetyd_20261203-021258` (label: "measured before the priority fix (builds older than 9cd0c37)"); highlight the timeline line
"actuatord: safetyd supervisor lost (gap 111 ms)".

> "Kill the watchdog. The actuator notices the missing supervisor pulses, here after 111 milliseconds, and latches
> itself stopped."

### 2:55 - 3:15 Tables  [EDITOR]

**Screen, first 10 s:** fault table (time to drive output 0, ms, min / median / max, kill ; freeze; fixed build 9cd0c37;
KVM virtual machine n = 30, Pi 4 n = 10 over Wi-Fi SSH; drive_sim: software model).

<!-- gen:demo -->
| Fault (kill ; freeze) | Caught by | Time to drive output 0, VM (n = 30) | Time to drive output 0, Pi 4 (n = 10) |
|---|---|---|---|
| motiond | `safetyd` watchdog | 45 / 56 / 67 ; 48 / 53 / 67 | 56 / 56 / 57 ; 52 / 57 / 58 |
| safetyd | `actuatord` supervision | 81 / 88 / 109 ; 84 / 94 / 106 | 91 / 95.5 / 102 ; 91 / 101.5 / 107 |
| actuatord | `motiond`; `drive_sim` deadman | 77 / 89 / 102 ; 80 / 95 / 109 | 89 / 89 / 100 ; 92 / 96.5 / 104 |
| riskd | `motiond` | 183 / 186.5 / 192 ; 182 / 187 / 193 | 190 / 191 / 193 ; 190 / 191 / 192 |
| telemetryd | nothing needed | none | none |
<!-- /gen -->

**Screen, next 10 s:** IPC table from [ipc_optimisation.md](ipc_optimisation.md) (median / worst µs, verdict). Label on screen: "measured before the priority fix (builds older than 9cd0c37)".

| Change | µs | Verdict |
|---|---|---|
| Baseline | 78.5 / 3436 | reference |
| Shared-memory actuator path | 43 / 1049 | reverted: detected later |
| Direct riskd call | 67.5 / 2051 | reverted: detected later |
| Batched telemetry | 74 / 3316 | kept, no demonstrated gain |
| CPU placement | 176 / 2858 | reverted |
| mlockall | 74 / 2948 | reverted |

> "Every fault was repeated thirty times in the virtual machine, ten on the Pi. I also tried five speed-ups. The two
> biggest made faults slower to detect, so I took them out."

### 3:15 - 3:30 Evidence viewer  [YOU FILM: screen recording]

**Screen:** **Evidence** tab (this capture was measured before the priority fix (builds older than 9cd0c37)). Pick "QNX fault: kill actuatord, drive_sim ... output 0 by deadman lapse" (103 ms), open its
source; show `INJECT t_ms 35790` and `DRIVE t_ms 35893` in `qnx_fault_kill_actuatord_20261201-170511_stack.txt`.

The source window opens at the highlighted `DRIVE` line (413). **Scroll to the top** to show `INJECT t_ms=35790` on line 3.

> "Every number points to a file. This one is 103 milliseconds: the injection line, and the line where the output went to
> zero, in the raw log."

### 3:30 - 3:45 Limits  [EDITOR]

**Screen:** bullets: mostly a virtual machine, Pi n = 10 per fault over Wi-Fi; 10 unexplained trips in 2,769 runs;
6 kernel shutdowns, none on the Pi; one Pi job lost to a power outage; deadman is a software model; board drives nothing; prototype, not certified.

> "Limits. Mostly a virtual machine; the Pi has ten runs per fault. Ten trips in 2,769 runs are unexplained, the kernel
> shut down six times, the deadman is software, the board drives nothing."

### 3:45 - 4:00 Repository and CI  [YOU FILM: screen recording]

**Screen:** `github.com/HUNT-001/EdgeRT-Sentinel`, the README, then a CI run.

> "Code, logs and checks are in the repository."

**Before recording:** confirm the CI run on screen is green and is for the commit being shown (CI was green on
`40e9c24`, the commit that carries the n = 10 Pi figures; any later push, including this note, needs its own run, so film the run for the commit you show).

---

## Before recording

- [ ] Operator-story recording `qnx_rearm_double_restart_rearm_20261203-021713` opens and shows the six beats above
- [ ] Each replay recording opens and its timeline shows the narrated events
- [ ] Board shot: LED red on trip, the `ESP trip` line visible, no "dark LED" claim
- [ ] Rehearse with a timer; the narration has not been timed aloud (the limits segment is the tightest, about 2.5 words a second)
- [ ] CI green on the commit shown
