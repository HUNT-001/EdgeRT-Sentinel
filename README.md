# EdgeRT Sentinel

A multi-process robotic safety runtime for QNX 8.0, a fixed-point risk engine that also synthesises with Vitis HLS, and a
host workbench for fault-injection experiments.

> **Research prototype.** Not certified and not suitable for controlling a real robot. Every QNX result here was measured
> under QEMU (x86_64): it shows software behaviour on QNX, not target-hardware timing. There are no hardware measurements.

## What is in it

- **Runtime** (`qnx/runtime`): `motiond` (50 Hz control), `riskd` (risk engine), `actuatord` (the only place a speed is
  applied), `safetyd` (independent heartbeat watchdog), `telemetryd` (no control role). Plus `sensor_replayd` (scenario
  source), `drive_sim` (a software model of a hardware deadman) and the `opctl` / `faultinj` tools.
- **Risk engine** (`accelerator/`): Python golden model, C++ core shared by `riskd` and HLS, HLS kernel. `riskd` runs it
  on the CPU; the FPGA kernel has been synthesised and co-simulated, not run on a board.
- **Workbench** (`host/`): live host processes with a simulated plant, replay of QNX recordings with a causal timeline of
  injected faults, and an evidence viewer that checks each number against its source file.

## Try it on Linux (no QNX needed)

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -e "host[dev]"   # also needs g++
edgert workbench                       # http://127.0.0.1:8765, localhost only
bash scripts/run_tests.sh              # all off-target tests
bash scripts/run_sanitizers.sh         # ASan/UBSan and full-range fuzz
PYTHONPATH=host python3 scripts/verify_evidence.py
```

Host runs are not real time; their numbers are not QNX numbers.

## Run it on QNX 8.0 under QEMU

Needs the QNX SDP (`~/qnx800`) and a QEMU image directory; see [docs/gate1.md](docs/gate1.md) and
[docs/runtime_test.md](docs/runtime_test.md).

```bash
bash scripts/qnx_autorun.sh --build approach crash wedge
bash scripts/qnx_autorun.sh --build faults
```

Captures land in `docs/results/{recordings,runtime}`.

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

MIT. See [LICENSE](LICENSE). The QNX SDP, target images and AMD tools are not part of this repository. The final HLS reports are
committed in `docs/results/hls/risk_v2/`; `accelerator/reports/` is regenerated output and is not versioned.
