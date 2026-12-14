# Runtime IPC test (Nov 12-16 milestone)

Proves: riskd runs as its own process, native QNX message passing carries protocol v1, results are
bit-identical to the golden model across all scenarios, bad messages get fail-safe replies, and
round-trip latency is measured on the real target.

## Host (logic only, any Linux)
    pip install -e "host[dev]" && bash scripts/ipc_test_host.sh

## QNX target
    bash scripts/build_qnx.sh            # builds gate1 + runtime
    bash scripts/bake_runtime.sh         # puts binaries + scenario CSVs in the image, rebuilds it
    bash scripts/run_qemu.sh             # boot; on the QNX console:

    cd /data/home/root
    riskd --prio 50 &
    for f in *.csv; do echo $f; ipc_test --csv $f --prio 40; done
    slay riskd

Pass = `IPC TEST: PASS` for every scenario. Record the `rtt_us p50/p99/max` lines in
`docs/results/runtime/` as evidence; they are the first real IPC latency numbers for the control path.

## Full pipeline (Nov 12-16 milestone, part 2)

Six processes: `sensor_replayd` -> `motiond` (50 Hz) -> `riskd`, `actuatord`; `safetyd` watches motiond's heartbeat.
`stack_run.sh` launches them all, replays a scenario, stops them and prints every log.

Host (logic): `cd host && python3 -m pytest -q tests/test_stack.py`

QNX console (after `bake_runtime.sh` and boot):

    cd /data/home/root
    export LOGDIR=/data/home/root/stack
    RT=1 sh ./stack_run.sh . approach_stop.csv                      # normal run, real priorities
    RT=1 sh ./stack_run.sh . invalid_frame.csv --crash-after 40     # kill -9 motiond mid-run
    RT=1 sh ./stack_run.sh . invalid_frame.csv --wedge-after 40     # motiond alive but frozen

What to look for:
- `MOTION summary ... misses=0 ... max_late_us=<small>`: control-loop release jitter and deadline misses on QNX.
- Crash/wedge runs: a `MOTION FAULT` line, then `SAFETYD trip ... reason=6`, then `ACT ... applied=0 src=safetyd`
  within ~100 ms of the fault. Last `applied` must be 0 and nothing non-zero after it.
- After a scenario ends the sensor goes silent, so a final SAFE_STOP (reason=1) is expected and correct.
Save the three outputs under `docs/results/runtime/`.

## One-command QNX runs
`bash scripts/qnx_autorun.sh approach crash wedge` boots the image, drives the console, runs the captures and imports the console log
into `docs/results/{recordings,runtime}`. `soak` adds a 10-minute run plus a diagnostic summary of the target's telemetry file. `--build`
rebuilds and re-bakes the image first. Needs the SDP (`~/qnx800`) and the repo venv; the VM dir (`~/edgert-qnxvm`, or `EDGERT_VM_DIR`) is created by the first `--build`.

Logging note: on the QEMU target, write logs to RAM, not the emulated disk. `qnx_capture.sh` defaults to `LOGDIR=/dev/shmem/edgert`.
A 10-minute run with logs on the QEMU disk (`qnx_autorun.sh soakdisk`) stalled the whole stack for up to 330 ms and tripped safetyd twice.

## Fault coverage on QNX
`bash scripts/qnx_autorun.sh --build faults` (about 8 min with the rebuild) injects each process fault (kill = SIGKILL, freeze = SIGSTOP on motiond, safetyd,
actuatord, riskd, telemetryd) into the running stack on the target, one at a time, plus the three sensor-fault scenarios. `faultinj` prints the injection
time on the telemetry clock; `qnx_fault_report.py` turns the recordings into the `qnx` section of `docs/results/workbench/fault_coverage.json`
(single run per case, emulated timing; a case without a recording stays "not tested"). Low-confidence sensor data has no QNX scenario yet.
