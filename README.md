# EdgeRT Sentinel

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

A robot must stop when its own software fails, including the software meant to notice the failure.

Picture a warehouse cart, or a medical cart in a corridor, whose control software hangs while it is moving. It must
brake, and the supervisor that notices the hang must not hang with it. (An illustration, not a claim about any standard or product.)

**What the load test found.** On a Raspberry Pi 4, four busy loops at SCHED_FIFO priority 50 for 10 s blinded the
software watchdog: `safetyd` tripped 10,008 ms after the load started, that is, after the load had ended (median of 10 runs). Only the
external ESP32 board tripped, at 110.5 ms. The cause was my bug: a `SIGEV_PULSE_PRIO_INHERIT` pulse lowered the
watchdog thread to priority 10, below the load. After I switched the channels to fixed priority
(`_NTO_CHF_FIXED_PRIORITY`), the software stop arrives in about 87 ms: 86.5 ms with the load at priority 50 and
87.5 ms at priority 56 (10 runs each, worst 92 ms). The board is still needed: with the loops at priority 63 no
software layer ran and only the board tripped (101 / 112 / 124 ms, min / median / max). Sources:
[before](docs/results/esp32/esp32_20261210-232640_summary.txt), [after](docs/results/esp32/esp32_20261211-042619_summary.txt), [priority 63](docs/results/esp32/esp32_20261211-031613_summary.txt).

> **Limits, up front.** The ESP32 board's output pin was **not connected to anything**. `drive_sim` is a software model
> of a deadman, not a motor driver. Nothing physical was ever driven or stopped. Not certified, not suitable for a real
> robot. Virtual-machine (QEMU/KVM) numbers show software behaviour, not target timing; Raspberry Pi 4 numbers were
> measured over Wi-Fi SSH.

![Terminal recording on QNX 8.0: motiond is killed, the safetyd watchdog trips and the drive output goes to 0](docs/media/hero.gif)

## Why QNX

The design leans on what the QNX 8.0 microkernel provides, and the load test was a test of exactly these features:

- **Process isolation.** Each service is its own process; a crash or kill of one leaves the others running and the fault is observable from outside.
- **Priority scheduling.** SCHED_FIFO fixed priorities decide who runs under load (`safetyd` 60, `actuatord` 61, `drive_sim` 62, `motiond` and `riskd` 50).
- **Message-passing IPC with priority inheritance.** A server runs at its caller's priority. That is what the bug above turned on: inherited priority from pulses pulled a thread down, and fixed-priority channels stopped it.
- **Pulses and timers.** Heartbeats and supervision are pulses with no reply; a missing pulse becomes a stop. `TimerTimeout` bounds the blocking calls in the IPC layer.
- **`name_attach` channels.** Services find each other by name,.

I did not build or measure a Linux version, so this is not a comparison with Linux.

## Architecture at a glance

![Five QNX processes, an independent watchdog, a software deadman and an external ESP32 board](docs/media/architecture.gif)

The external ESP32-S3 deadman on the Pi's UART: green is armed, red is tripped and latched after 100 ms with no keepalive.

![ESP32-S3 deadman going from armed to tripped](docs/media/esp32_deadman.gif)

## Where the QNX connection is

Runs on QNX 8.0 (QEMU x86_64 and Raspberry Pi 4 aarch64):

| What | Where |
|---|---|
| `motiond`: 50 Hz control and SAFE STOP latch (priority 50) | [qnx/runtime/src/motiond.cpp](qnx/runtime/src/motiond.cpp) |
| `riskd`: risk engine (50) | [qnx/runtime/src/riskd.cpp](qnx/runtime/src/riskd.cpp), [accelerator/src/risk_core.cpp](accelerator/src/risk_core.cpp) |
| `actuatord`: the only place a speed is applied; watches `safetyd` (61) | [qnx/runtime/src/actuatord.cpp](qnx/runtime/src/actuatord.cpp) |
| `safetyd`: independent heartbeat watchdog (60) | [qnx/runtime/src/safetyd.cpp](qnx/runtime/src/safetyd.cpp) |
| `drive_sim` (62), `telemetryd` (20), `sensor_replayd` (30) | [qnx/runtime/src](qnx/runtime/src) |
| `name_attach`, channels, `MsgSend`, `MsgSendPulse`, `TimerTimeout` | [qnx/runtime/src/ipc_qnx.cpp](qnx/runtime/src/ipc_qnx.cpp), protocol in [edgert_protocol.h](qnx/common/include/edgert_protocol.h) |
| SCHED_FIFO priorities | set in [ipc_qnx.cpp](qnx/runtime/src/ipc_qnx.cpp), assigned in [scripts/stack_run.sh](scripts/stack_run.sh) |
| The fixed-priority channel fix (`_NTO_CHF_FIXED_PRIORITY`) | `server_open` in [ipc_qnx.cpp](qnx/runtime/src/ipc_qnx.cpp); [analysis](docs/proposal_priority_fix.md), [reproducer](qnx/repro/pulseprio.c), [check](scripts/qnx_priocheck.sh) |
| Raspberry Pi 4 runs | [fault set summary](docs/results/repeats/faults_20261214-184845_summary.txt), [docs/rpi_bringup.md](docs/rpi_bringup.md) |
| QEMU/KVM runs | [fault set summary](docs/results/repeats/faults_20261211-044646_summary.txt), [recordings](docs/results/recordings) |

Not QNX: the workbench (`host/`), the ESP32-S3 firmware (`hw/esp32_deadman`) and the HLS kernel (`accelerator/`,
synthesised and co-simulated, not run on a board). `ipc_host.cpp` replaces the QNX transport for host builds only.

## What I built during the submission period

Submission period: Nov 8 to Dec 15 2026. Nothing in this repository existed before Nov 8; everything was built during
the period (the first commit is dated Nov 10). Built:

- the QNX 8.0 runtime: `safetyd`, `motiond`, `actuatord`, `riskd`, `telemetryd`
- the RACE risk engine
- the host workbench
- the ESP32 external deadman
- the Pi 4 and QEMU test sets
- the priority-inheritance bug found by the load test, and its fix

## Build and run

| | |
|---|---|
| OS | QNX 8.0 |
| Targets | QEMU x86_64 (TCG or KVM); Raspberry Pi 4 (aarch64le) |
| Toolchain | QNX 8.0 SDP (`qnx800`, `q++`) |
| Host | Linux or WSL, Python 3.10+ with `venv`, `g++`, `make` (Ubuntu: `sudo apt install python3-venv g++ make`) |

### Host only: workbench and replay, no QNX needed (about 5 minutes)

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -e "host[dev]"
(cd qnx/runtime && make HOST=1)        # builds the services for this machine
edgert workbench                       # open http://127.0.0.1:8765 (localhost only)
```

1. **Recorded replay** tab: pick `qnx_fault_kill_motiond_20261203-021216`, a recording from the QNX virtual machine
   (older build). The causal timeline shows the injected kill, the watchdog trip and the actuator going to zero.
2. **Interactive** tab: the real services on this machine with a simulated robot. Use **Guided demo**: inject a fault,
   watch the stop, remove the fault, press **Operator reset**. This is a host simulation, not a QNX run.
3. **Evidence** tab: click a number to see the line in its source file.

Checks (venv active): `PYTHONPATH=host python3 scripts/verify_evidence.py` (every quoted number against its source),
`bash scripts/run_tests.sh` (about 7 min, off-target tests), `bash scripts/run_sanitizers.sh` (ASan/UBSan and fuzz).
Host runs are not real time; their numbers are not QNX numbers.

### QNX under QEMU

Needs, besides the venv above:

- the QNX SDP 8.0 in `~/qnx800` (or set `QNX_SDP`), with its licence activated;
- QEMU set up as QNX's QEMU target guide describes. `mkqnximage` uses `sudo` to set up the network bridge on each boot
  and the script asks for the password in your terminal;
- KVM is used if `/dev/kvm` is writable, otherwise QEMU emulates (slower, with different timing). `--kvm` makes it required.

The image is built in `~/edgert-qnxvm` (or `EDGERT_VM_DIR`), which the first `--build` creates. Run one QEMU at a time.

```bash
bash scripts/qnx_autorun.sh --build approach crash wedge   # build, bake the image, boot, run, collect (about 3 min)
bash scripts/qnx_autorun.sh --build faults                 # every fault case once (about 5 min with KVM)
```

`faults` rewrites `docs/results/workbench/fault_coverage.json` with your run. To go back to the committed results:
`git checkout docs/results && git clean -fd docs/results`.

#### Terminal demo (for a screen recording)

```bash
python3 scripts/qnx_demo.py --build     # afterwards without --build; --fault freeze freezes motiond instead of killing it
```

It boots the image first, then waits for Enter. Start the recorder and press Enter: about 19 s follow, in which the stack
drives at 1000 mm/s, `motiond` is killed, `safetyd` trips and the actuator goes to 0. The lines shown are the processes'
own log lines; the milliseconds are from one run under QEMU.

### QNX on a Raspberry Pi 4

A booted QNX 8.0 image with SSH key login under the alias `edgert-pi` (or `PI_HOST`); see [docs/rpi_bringup.md](docs/rpi_bringup.md).

```bash
source ~/qnx800/qnxsdp-env.sh
ARCH=aarch64le bash scripts/build_qnx.sh
bash scripts/pi_run.sh --deploy approach
```

## Documentation

| Document | Content |
|---|---|
| [docs/writeup.md](docs/writeup.md) | project write-up |
| [docs/architecture.md](docs/architecture.md), [docs/fmea.md](docs/fmea.md) | process and IPC diagram, deadman layers, failure modes |
| [docs/contracts.md](docs/contracts.md) | per-process contracts, state transitions, reset rules |
| [docs/safety_policy.md](docs/safety_policy.md) | why the policy is what it is, fault results, known limits |
| [docs/ipc_protocol.md](docs/ipc_protocol.md), [docs/risk_spec.md](docs/risk_spec.md) | wire protocol and bit-exact risk specification |
| [docs/workbench.md](docs/workbench.md) | workbench views and their limits |
| `docs/results/evidence.json` | every quoted number with its source file |

## Licence

Apache-2.0, see [LICENSE](LICENSE). The workbench page embeds the Inter font (SIL Open Font License 1.1). The QNX SDP,
target images and AMD tools are not part of this repository.
