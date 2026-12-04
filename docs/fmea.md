# Failure modes and effects

Scope: the QNX runtime under QEMU (x86_64). Times are emulated, not target-hardware timing, and the table makes no
compliance claim. There is no severity or likelihood scoring.

Times are ms from injection, **min / median / max**, copied from [evidence.json](results/evidence.json). Unless a row says
otherwise they come from the 30-pass run of 2026-12-02 (n = 30-32 per case, TCG,
[summary](results/repeats/faults_20261202-repeat30_summary.txt)). That run predates REARM_PENDING, the timing statistics
and batched telemetry, and was not repeated at n = 30 on the final binaries. "Drive" is the output of `drive_sim`, a
software model of a hardware deadman.

## Process faults

| Failure mode | Effect | Detecting mechanism | Measured (ms) | Evidence | Residual risk |
|---|---|---|---|---|---|
| motiond killed | no new commands; SAFE STOP latched | safetyd heartbeat watchdog (60 ms) | trip 46 / 57 / 70; zero applied 47 / 59 / 72; drive 48 / 60 / 73 | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | depends on safetyd and actuatord being alive; no restart or reconnect |
| motiond frozen | same | same | trip 48 / 57 / 66; zero applied 50 / 60 / 70; drive 50 / 60 / 70 | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | same |
| safetyd killed | watchdog gone; actuatord latches, motiond follows; operator reset refused | actuatord supervisor pulse timeout (100 ms) | detect 83 / 97 / 111; zero applied 83 / 97 / 112; drive 84 / 97 / 112 | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt), [reset refused, 1 run](results/runtime/qnx_reset_refusal_20261203-021639_stack.txt) | no reconnect to a restarted safetyd; stack restart needed |
| safetyd frozen | same | same | detect 75 / 92 / 111; zero applied 75 / 92 / 111; drive 75 / 93 / 112 | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | same; refused reset with a frozen safetyd is host-tested only |
| actuatord killed | **no software can apply a new speed**; motiond latches SAFE STOP (ACTUATOR_TIMEOUT) | motiond (5 failed calls); drive deadman (100 ms) | controller 102 / 161 / 201; drive 77 / 91 / 113; no actuator command possible | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | **needs a hardware deadman**; `drive_sim` is only a model |
| actuatord frozen | same | same | controller 102 / 165 / 211; drive 81 / 97 / 110; no actuator command possible | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | same; a loop that keeps refreshing while wedged would not be caught |
| riskd killed | no risk result; SAFE STOP | motiond timed call (10 ms), then 10 unhealthy cycles | controller leaves NORMAL 3 / 38 / 97; zero applied 181 / 189 / 199 (n = 30); drive 181 / 190 / 200 | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | up to about 200 ms before zero speed, by policy |
| riskd frozen | same | same (worker thread bounds the call) | controller leaves NORMAL 13 / 60 / 100; zero applied 181 / 194 / 200; drive 181 / 194 / 201 | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | same; two KVM jobs under load were lost right after this SIGSTOP (see kernel loss) |
| telemetryd killed | events lost, no control effect | counted (`tele_dropped` / `tele_failed`); not a safety fault | none (31 runs, no state change) | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt), [loss count, 1 run](results/runtime/qnx_fault_kill_telemetryd_20261202-015202_stack.txt) | loss of the record; batching can lose up to 20 ms of events at process exit |
| telemetryd frozen | same | same | none (30 runs, no state change) | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt), [loss count, 1 run](results/runtime/qnx_fault_freeze_telemetryd_20261202-015224_stack.txt) | same |

## Input faults

The 30-pass run records the final state of these cases but evidence.json holds **no latency distribution** for them.

| Failure mode | Effect | Detecting mechanism | Measured | Evidence | Residual risk |
|---|---|---|---|---|---|
| Sensor stale (old timestamp) | DEGRADED, then SAFE STOP | input age > 100 ms for 10 cycles (SENSOR_STALE) | SAFE STOP in 30 / 30; latency not aggregated | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | 2 of these 30 captures also had an unexplained trip; a wrong but fresh timestamp is not detected |
| Sensor dropout, then recovery | SAFE STOP stays latched after frames return | input age | SAFE STOP in 30 / 30; latency not aggregated | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | a dropout shorter than the limits only degrades |
| Invalid frame | frame never evaluated; SAFE STOP | risk core rejects it (RISK_INVALID) | SAFE STOP in 30 / 30; latency not aggregated | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | only frames flagged or out of range; a plausible wrong value passes |
| Low confidence | SAFE STOP | risk response not usable (RISK_INVALID) | SAFE STOP in 30 / 30; latency not aggregated | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt), [capture](results/runtime/qnx_low_confidence_20261201-125051_stack.txt) | depends on the sensor reporting its confidence honestly; one sensor, no cross-check |

## Concurrent faults

10 runs each, [summary](results/repeats/faults_20261203-045716_summary.txt). Times are from the first injection.

| Failure mode | Effect | Detecting mechanism | Measured (ms) | Evidence | Residual risk |
|---|---|---|---|---|---|
| riskd killed + motiond delayed 80 ms | SAFE STOP | safetyd watchdog | trip 46 / 53.5 / 65; zero applied 48 / 56 / 67; drive 48 / 57 / 68 | [concurrent](results/repeats/faults_20261203-045716_summary.txt) | only this pairing and delay tested |
| safetyd + actuatord killed | no software left to apply a stop | drive deadman only | drive 142 / 155 / 159 (n = 9) | [concurrent](results/repeats/faults_20261203-045716_summary.txt) | **rests entirely on the deadman**; the 10th run had stopped earlier on an unexplained trip |
| safetyd + actuatord frozen | same | drive deadman only | drive 145 / 158 / 258 | [concurrent](results/repeats/faults_20261203-045716_summary.txt) | same |

## Restart

| Failure mode | Effect | Detecting mechanism | Measured | Evidence | Residual risk |
|---|---|---|---|---|---|
| actuatord, safetyd and motiond restarted after a stop | restarted stack stays stopped until operator reset | start marker, REARM_PENDING | drove before reset: 10 / 10 without it, 0 / 10 with it | [without](results/repeats/faults_20261203-053319_summary.txt), [with](results/repeats/faults_20261203-052446_summary.txt) | marker in RAM, not a non-volatile latch; off in the bare binaries and the workbench |
| one server restarted alone | clients never use it again | none; the dead connection acts as a failed server | not measured | [safety_policy.md](safety_policy.md) | no reconnect; recovery needs a stack restart |

## Guest, kernel and external deadman

| Failure mode | Effect | Detecting mechanism | Measured | Evidence | Residual risk |
|---|---|---|---|---|---|
| Whole guest stalls briefly (suspected) | fail-safe trips with no injected cause | safetyd / actuatord timeouts | 8 unexplained trips in 580 TCG captures (4 / 430, 2 / 80, 2 / 70) | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt), [stress](results/repeats/faults_20261203-041521_summary.txt), [concurrent and recovery](results/repeats/faults_20261203-045716_summary.txt) | cause not proven; nuisance stops |
| Guest freeze | every process stops, `drive_sim` included | **none in this system** | not measured; seen as lost jobs | [KVM failures](results/repeats/faults_20261204-011348_failures.txt) | **uncovered** until an external deadman is shown to work |
| QNX kernel shutdown | same | **none in this system** | not measured; seen as lost jobs | [KVM shutdown log](results/repeats/faults_20261204-011348_kernel_shutdown.txt) | **uncovered**; cause unknown |
| ESP32 external deadman: guest freeze or kernel loss | **pending** | **pending** | **pending** | pending (session A) | pending |
| ESP32 external deadman: link to the ESP32 lost | **pending** | **pending** | **pending** | pending (session A) | pending |
| ESP32 external deadman: the ESP32 itself fails | **pending** | **pending** | **pending** | pending (session A) | pending |
