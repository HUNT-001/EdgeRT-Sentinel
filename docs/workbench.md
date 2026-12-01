# Workbench

A local control-room console for EdgeRT Sentinel. In **Interactive** mode it runs the real runtime processes (telemetryd, actuatord, safetyd, riskd, motiond) on this machine and closes the loop around them with a simulated robot, obstacle and sensor. It is for exploring behaviour and demonstrating fault reactions. It is not real-time evidence: the QNX/QEMU runs and the Evidence tab are.

```
source .venv/bin/activate
pip install -q -e "host[dev]"
edgert workbench            # http://127.0.0.1:8765 (localhost only, no authentication)
```

## Views

| Tab | What runs | Environment label |
|---|---|---|
| Interactive | real host processes, simulated closed-loop plant | HOST PROCESSES + SIMULATED PLANT |
| Scenarios | real host processes fed recorded sensor frames, open loop | HOST PROCESSES + SCENARIO FRAMES (OPEN LOOP) |
| Recorded replay | nothing; a `telemetry.jsonl` from the QNX target is replayed in the browser | RECORDED QNX/QEMU TELEMETRY |
| Evidence | nothing; measured results with environment and source | MEASURED RESULTS WITH PROVENANCE |

The safety state bar stays pinned under the header in every view: state and reason, active fault, applied speed, speed limit, distance, risk and time to collision, all taken from runtime telemetry.

## What each panel shows

- **Robot simulation**: draggable obstacle (or arrow keys), braking envelope from the risk engine's stopping distance, a ghost of what the sensor believes, fault chips, collision overlay.
- **Runtime topology**: service health, animated message flow from sampled control cycles; click or press Enter on a service to kill, freeze or restart it.
- **Safety decision**: the stop chain, built only from real events: (1) stop requested (controller or safetyd watchdog), (2) stop commanded, (3) actuator applied 0 with its source, (4) simulated plant stopped. Steps with no telemetry event (the safetyd to actuatord command) are shown as "not observable", never inferred.
- **Signals and fault timeline**: distance, speed and risk charts on one time axis with state bands, plus lanes for injected faults, service failures and watchdog/reset/collision markers. A table view is available.
- **Evidence**: each result carries its environment (recorded QNX/QEMU, HLS estimate, host tests) and source file.

## Limits

The simulated plant applies the actuator's speed instantly (no inertia). Faults are injected only as altered sensor frames or process signals; they are not in the runtime telemetry, so Replay shows them as not recorded. Thresholds are engineering defaults. The host scheduler is not real time.

![interactive](results/workbench/interactive_dark.png)
![replay](results/workbench/replay_dark.png)
![tablet, light theme](results/workbench/tablet_light.png)

## Robot scene

The scene is a world-frame side view. The robot position is the integral of the speed the actuator applied (real `actuator_applied` events), and the camera auto-frames robot, obstacle, sensed position, predicted stop and margin.

- **Stopping envelope**: reaction | braking | required margin, in the same units as the ruler. The total is the runtime's `stopping_distance_mm` (risk_detail). The split uses `default_risk_config()` (served by `GET /api/riskconfig`, built from `qnx/runtime/src/riskcfg.cpp`) and is shown only when it reproduces the runtime total; otherwise only the total is drawn. No separate braking model exists in the UI.
- **Stationary** (0 mm/s) shows a STATIONARY/HOLDING tag, no envelope and no brake lights. Brake lights appear only within 700 ms of a real decrease in applied speed.
- **Sensor faults**: the true obstacle stays solid; the sensor-reported position is a dashed ghost with its own label; the cone turns amber (stale/invalid/low confidence) or grey dashed (no signal).
- **SAFE STOP**: red frame, banner with the reason and applied speed, and the stop gap. Recovery never resumes motion in the UI; speed returns only when the runtime commands it.
- **Controls**: drag the obstacle (grip, hover glow, grab cursor), focus the scene and use Arrow keys (Shift 1 m, Alt 5 cm), or the sliders; all stay in sync.
- Replay mode draws the recorded sensed distance and applied speed only; the closing speed and true position are not recorded.

## Topology and safety monitoring

The topology draws only connections that exist in the runtime sources: sensor to motiond (sensor frames), motiond to riskd and back (risk request/result), motiond to actuatord (speed command), actuatord to the plant (applied speed), motiond to safetyd (heartbeat pulse with an advancing counter, no reply), and safetyd to actuatord (safe-stop command that engages the actuator latch, bypassing motiond). telemetryd receives events from every service and is on no control path. The four connection styles are: thin solid grey (sensor data), solid blue (control), dotted green (heartbeat), thick dashed red (safe-stop request).

- **Independence**: safetyd sits in its own "safety plane". Its only input from motiond is the heartbeat pulse; the stop path to actuatord does not pass through motiond.
- **Service nodes** show name, responsibility, health, runtime status and fault state from live telemetry and process state. The heartbeat state of safetyd is inferred from `control_cycle` telemetry (the heartbeat has no event of its own) and is labelled as such.
- **During a fault** the failed service is tagged FAILED, services that reported it are tagged DETECTOR (from `watchdog_trip`, controller reason codes and actuator command-timeout events), the heartbeat edge turns to LOST / COUNTER FROZEN, the safe-stop edge animates while safetyd's latch is engaged, and actuator acknowledgement and plant velocity are shown separately.
- **Inspector**: click a node (or Enter on a focused node) for its responsibility, inputs/outputs, what happens when it fails, live data and the supported actions (kill, freeze/wedge, restart with confirmation, start; sensor faults for the sensor).
- **Operator reset** is enabled only when the backend's recovery prerequisites hold (SAFE STOP latched, safetyd running with fresh heartbeat from motiond, actuatord running, controller input healthy and not CRITICAL). Otherwise the exact blocking reason is shown. The runtime still makes the final decision and either component can refuse. **Restart stack** is a separate, confirmed action that discards any latch and is not a recovery.
- **Fault-event trace**: injection, detection, watchdog response, stop request, actuator response, plant stopped, recovery, operator reset, each with the runtime's event timestamp. Failure injections are stamped by the server when the command is issued. Steps that a recording cannot contain are marked "not recorded".
- Host-simulation caveat: the simulated plant takes the applied speed from telemetry, so killing telemetryd freezes the plant's speed.

## Signals, replay and evidence

- **Graphs.** A distance (true, as seen by motiond, sensor-validity strip), B motion (commanded, applied by actuatord, risk-engine limit), C safety (risk score, labelled NORMAL/DEGRADED/SAFE STOP strip), plus a fault-event timeline. One shared run-time axis; windows 10 s / 20 s / 60 s / full run; hover shows exact values with units. Event markers: injection, detection, watchdog trip, stop request, actuator applied 0, plant stopped, recovery, reset, collision. "Freeze charts" only stops redrawing; the runtime and plant keep running and data keeps being collected.
- **Replay** reads `docs/results/recordings/*.jsonl` (or a dropped file plus optional `.meta.json`). Source, target and date are shown only when the sidecar states them. Live host values are never shown in replay. The stored sample is a Linux host capture, not QNX.
- **Evidence** (`docs/results/evidence.json`, schema 2): each metric names a source file and the text that carries the value; the server checks it (`verified`, `unmatched`, `reference`, `missing`) and the viewer opens the file with the line highlighted (`/api/source`, read-only, repository files only). Classes are kept apart: QEMU software execution, HLS implementation estimates, hardware measurement (none available), host simulation. QEMU numbers show software determinism, not hardware timing.
- Audit: `docs/results/workbench/acceptance_audit.md`.

## Demo aids

- **Guided demo** (Interactive tab): eight steps (set up, inject, detect, safety response, remove, recovery conditions, operator reset, result). Every action is an operator click; completion is read from real runtime events, never from a timer. Nothing is injected, restored or reset automatically.
- **Event inspector**: click a marker on any graph or pick an entry in the list: timestamp, source, response within 2 s, and the telemetry around it.
- **Scene views**: Side, or Top (RViz-style): grid, `base_link` axes, footprint, zones from the real risk config, one forward beam. The sensor is a single range value, so no lidar fan is drawn.
- **Compare** (Recorded replay tab): live host simulation and a recording side by side, each on its own clock with its own source label. A host capture is never labelled QNX.
- **Fault coverage** (Evidence tab): `docs/results/workbench/fault_coverage.json`, produced by `PYTHONPATH=host python3 scripts/fault_coverage.py`. Faults not listed have not been tested.
