# Demo script (target 4:00, limit 3:30 to 4:00)

**Pending shots:** 0:45 (Raspberry Pi) and 2:05 (ESP32) cannot be recorded until those results land. Their narration
is written for the expected behaviour; do not record or publish it unless the run shows it. Until then use the fallback
given with each.

Rules for recording: every QEMU clip or number carries an on-screen "QEMU / KVM virtual machine" label. Workbench live
mode is a host simulation and must not stand in for a QNX run.

Replay shots use the workbench (`edgert workbench`, then **Recorded replay**) and its causal timeline.

---

### 0:00 - 0:15 Title and problem

**Screen:** title "EdgeRT Sentinel: a QNX safety runtime"; one line under it.

> "A robot must stop safely when its own software fails, including the software that is supposed to notice the failure."

### 0:15 - 0:45 Architecture

**Screen:** slide drawn from [architecture.md](architecture.md): five processes, `drive_sim`, ESP32-S3 marked PENDING.

> "Five processes. Motion control decides the speed, the risk engine advises it, and the actuator is the only place a
> speed is applied. Telemetry has no control role. Supervision is independent: a safety process watches motion's
> heartbeat, and the actuator watches the safety process. Behind the actuator is a deadman, modelled in software. An
> external ESP32 deadman is built to cover the whole system dying, and is not yet tested on hardware."

### 0:45 - 1:15 Healthy approach run on the Pi  **[PENDING: Raspberry Pi]**

**Screen (when results land):** Pi on camera, console showing the `approach` run and its `MOTION summary` line.

> "This is the healthy case on a Raspberry Pi 4. The robot approaches an obstacle, the risk engine lowers the speed
> limit, and it stops. [Read cycles and deadline misses from this run's summary line.]"

**Fallback:** replay `qnx_approach_rt_20261203-021657`, labelled QEMU. Say "on QNX in a virtual machine; the Raspberry Pi
run is pending", not "on a Pi". This run ends in SAFE STOP for critical risk (speed 0, no deadline misses).

### 1:15 - 1:45 Kill motiond

**Screen:** replay `qnx_fault_kill_motiond_20261203-021216`; walk the causal timeline: injection, watchdog trip,
actuator at zero.

> "I kill the motion controller. Its heartbeat stops. The safety process trips and commands the actuator directly,
> without going through motion. In this run the trip shows a 67 millisecond heartbeat gap. Over the 30-pass runs, zero
> speed was applied 47 to 72 milliseconds after the kill. This is a virtual machine, not hardware timing."

### 1:45 - 2:05 Freeze actuatord

**Screen:** replay `qnx_fault_freeze_actuatord_20261203-021402`; highlight `DRIVE ... output=0 src=deadman`.

> "Now the actuator itself freezes. No software command can reach it. The deadman stops seeing refreshes and drives the
> output to zero. Here it is a software model; real hardware needs a real one."

### 2:05 - 2:25 Freeze the whole OS  **[PENDING: ESP32]**

**Screen (when results land):** board and LED on camera, then the board's `ESP trip` report line.

> "If the whole operating system freezes, everything I have shown stops with it. The ESP32 sits outside. Its keepalives
> stop, it trips, and its enable output goes low: the LED goes dark."

**Setup note:** the dark LED must be an external LED on GPIO4 (with the pull-down). The onboard RGB LED turns **red** when
latched, it does not go dark. The existing `guest_stop` case stops the QEMU machine from the host; there is no Pi
whole-OS freeze method yet. If the shot uses the virtual machine, say so.

**Fallback:** a slide reading "ESP32 external deadman: pending hardware run". No narration of an outcome:

> "A frozen operating system is not covered by anything inside it. The external deadman for that case is built but not
> yet tested on hardware."

### 2:25 - 2:40 Kill safetyd

**Screen:** replay `qnx_fault_kill_safetyd_20261203-021258`; highlight `ACT SUPERVISOR_LOST`.

> "Kill the watchdog. The actuator notices the missing supervisor pulses, here after 111 milliseconds, and latches
> itself stopped."

### 2:40 - 3:00 Restart without and with REARM_PENDING

**Screen:** two columns, "without: drove with no reset, 10 / 10" and "with: 0 / 10".

> "Here is a hole I found. After a stop, restart the processes and they forget it. In 10 out of 10 runs the robot drove
> again with no operator. With rearm-pending, a restarted process comes up stopped and needs a reset: 0 out of 10."

### 3:00 - 3:20 Tables

**Screen, first 10 s:** fault table (ms after injection, min / median / max; QEMU TCG, n = 30 to 32).

| Fault: kill ; freeze | Zero output |
|---|---|
| motiond | 47/59/72 ; 50/60/70 |
| safetyd | 83/97/112 ; 75/92/111 |
| actuatord (deadman model) | 77/91/113 ; 81/97/110 |
| riskd | 181/189/199 ; 181/194/200 |

**Screen, next 10 s:** IPC table from [ipc_optimisation.md](ipc_optimisation.md) (median / worst µs, verdict).

| Change | µs | Verdict |
|---|---|---|
| Baseline | 78.5 / 3436 | reference |
| Shared-memory actuator path | 43 / 1049 | reverted: detected later |
| Direct riskd call | 67.5 / 2051 | reverted: detected later |
| Batched telemetry | 74 / 3316 | kept, no demonstrated gain |
| CPU placement | 176 / 2858 | reverted |
| mlockall | 74 / 2948 | reverted |

> "Every fault was repeated about thirty times. I also tried five speed-ups. The two biggest made faults slower to
> detect, so I took them out."

### 3:20 - 3:35 Evidence viewer

**Screen:** **Evidence** tab. Pick "QNX fault: kill actuatord, drive_sim ... output 0 by deadman lapse" (103 ms), open its
source; show `INJECT t_ms 35790` and `DRIVE t_ms 35893` in `qnx_fault_kill_actuatord_20261201-170511_stack.txt`.

> "Every number points to a file. This one is 103 milliseconds: the injection line, and the line where the output went to
> zero, in the raw log."

### 3:35 - 3:50 Limits

**Screen:** three bullets: virtual machine, Pi pending; 8 unexplained trips in about 580 captures; 5 kernel shutdowns.

> "Limits. These results are from a virtual machine; the Pi is pending. Eight trips in about 580 runs are unexplained.
> The QNX kernel shut down five times after a process freeze. This is a prototype, not a certified system."

When Pi results land, replace the second sentence with what they show, from `evidence.json`.

### 3:50 - 4:00 Repository and CI

**Screen:** `github.com/HUNT-001/EdgeRT-Sentinel`, the README, then a CI run.

> "Code, logs and checks are in the repository."

**Before recording:** push the branch and confirm the CI run on screen is green and is for the commit being shown. Local
`main` is ahead of `origin/main`, so the public repository does not yet hold this work.

---

## Before recording

- [ ] Pi results in `evidence.json`, or use the 0:45 fallback
- [ ] ESP32 results in `evidence.json`, or use the 2:05 fallback
- [ ] Each replay recording opens and its timeline shows the narrated events
- [ ] Rehearse with a timer; narration has not been timed
- [ ] CI green on the pushed commit
