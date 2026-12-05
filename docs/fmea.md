# Failure modes and effects

Scope: the QNX runtime under QEMU (x86_64); the ESP32 section also uses a real board. Times are emulated, not target-hardware timing, and the table makes no
compliance claim. There is no severity or likelihood scoring.

Times are ms from injection, **min / median / max**, copied from [evidence.json](results/evidence.json). Unless a row says
otherwise they come from the 30-pass run of 2026-12-02 (n = 30-32 per case, TCG,
[summary](results/repeats/faults_20261202-repeat30_summary.txt)). That run predates REARM_PENDING, the timing statistics
and batched telemetry, and was not repeated at n = 30 on the final binaries (a later KVM fault set at n = 3 gave 41 of 42
captures, one job lost: [summary](results/repeats/faults_20261204-192511_summary.txt)). "Drive" is the output of `drive_sim`, a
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
| riskd frozen | same | same (worker thread bounds the call) | controller leaves NORMAL 13 / 60 / 100; zero applied 181 / 194 / 200; drive 181 / 194 / 201 | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt) | same; jobs have been lost right after SIGSTOP (see kernel shutdown) |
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

## Guest and kernel

| Failure mode | Effect | Detecting mechanism | Measured | Evidence | Residual risk |
|---|---|---|---|---|---|
| Whole guest stalls briefly (suspected) | fail-safe trips with no injected cause | safetyd / actuatord timeouts | 8 unexplained trips in 580 TCG captures (4 / 430, 2 / 80, 2 / 70) | [30-pass](results/repeats/faults_20261202-repeat30_summary.txt), [stress](results/repeats/faults_20261203-041521_summary.txt), [concurrent and recovery](results/repeats/faults_20261203-045716_summary.txt) | cause not proven; nuisance stops |
| Guest freeze | every process stops, `drive_sim` included | **none inside the guest** | not measured; seen as lost jobs | [KVM failures](results/repeats/faults_20261204-011348_failures.txt) | the external deadman tripped on a stopped guest (below), but drives nothing yet; without it **uncovered** |
| QNX kernel shutdown | same | **none inside the guest** | 5 occurrences, same instruction, after SIGSTOP | [first four](results/repeats/kernel_shutdowns_to_20261204.txt), [fifth](results/repeats/kernel_shutdown_20261204-192511.txt) | **uncovered**; cause unknown, no minimal reproduction |

## ESP32-S3 external deadman

40 runs on 2026-12-06, 10 per case: a real ESP32-S3 on a serial line, the rest of the stack in a QNX x86_64 virtual machine under KVM ([notes](../hw/esp32_deadman/README.md)). Nothing was wired to the enable output
(GPIO4): the evidence is the board's own report lines. These figures are cited from `results/esp32/` and are not yet in `evidence.json`.

| Failure mode | Effect | Detecting mechanism | Measured | Evidence | Residual risk |
|---|---|---|---|---|---|
| Guest stopped (QEMU monitor) | board trips and stays latched until a BOOT press | keepalives stop for > 100 ms | tripped 10 / 10 after 100.0 ms of board-clock silence | [board runs](results/esp32/esp32_20261206-034903_summary.txt) | a stopped virtual machine only; a kernel shutdown was not tested with the board |
| actuatord frozen | same, in two steps | drive_sim's 100 ms deadman stops the keepalives, then the board's 100 ms | tripped 10 / 10; injection to trip 144 / 163 / 183 ms (guest and board clocks mixed) | [board runs](results/esp32/esp32_20261206-034903_summary.txt) | actuatord killed was not tested with the board |
| drive_sim killed (serial port closes) | **board resets** and comes up latched | none shown: no trip was recorded | **not measured** (10 / 10 runs reset) | [board runs](results/esp32/esp32_20261206-034903_summary.txt), [reset test](results/esp32/reset_test_20261206-041716_summary.txt) | the trip record is lost; enable low during reset needs an external pull-down. To be redone on the Pi UART wiring |
| Serial port closed for any reason (last descriptor) | board resets | - | after normal exit 3 / 3, after SIGKILL 3 / 3; with the port held open 0 / 6 | [reset test](results/esp32/reset_test_20261206-041716_summary.txt) | cause **unverified**: DTR/RTS auto-reset is suspected, line levels not observed |
| Healthy run, late keepalives | **false trip** (stop with no fault) | same timeout | no trip in 10 healthy runs, but the largest gap was 87.9 ms against 100 ms; **1 false trip in the 40 armed runs**, about 1.6 s before its injection | [board runs](results/esp32/esp32_20261206-034903_summary.txt) | margin of about 12 ms; cause of the false trip unknown; the timeout is not shown to be free of false trips on this path |
| Serial link lost | latched (design) | keepalives stop | not tested | - | not tested |
| The board itself fails | not covered | none: one channel, no output feedback, no self-test | not tested | - | **uncovered** |

## Raspberry Pi 4 (pending)

The binaries cross-compile for AArch64. **Nothing has run on a Pi** ([bring-up notes](rpi_bringup.md)), and no timing,
fault or safety result above applies to it.

| Failure mode | Effect | Detecting mechanism | Measured | Evidence | Residual risk |
|---|---|---|---|---|---|
| Process kill and freeze set | **pending** | as above (design) | **pending** | pending | pending |
| Input faults | **pending** | as above (design) | **pending** | pending | pending |
| Kernel shutdown on SIGSTOP | unknown on AArch64 | none inside the OS | **pending** | pending | treat freeze cases as able to take the board down |
| Board or power failure | **pending** | **pending** | **pending** | pending | pending |
