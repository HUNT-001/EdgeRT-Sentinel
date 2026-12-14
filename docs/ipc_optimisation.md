# IPC optimisation tier: what was tried, what was kept

All figures here were measured before the priority fix (builds older than 9cd0c37).

All numbers: QNX 8.0 x86_64 guest under QEMU with KVM, 2 virtual CPUs, on a Windows/WSL2 host. A virtual machine, not real hardware. Single sessions, 2026-12-04.

## Keep/revert rule (fixed before measuring any change)

- Workload: `approach` x20 (about 12000 control cycles), REARM_PENDING on.
- **Median cycle time**: median over the 20 runs of each run's median motiond execution time.
- **Worst cycle time**: the largest motiond execution time in all 20 runs.
- Keep only if both are lower than for the last kept configuration, deadline misses stay 0, and the 14-case fault set (x3) gives the same final state per case with reaction times consistent with
  the baseline. Otherwise revert and record.
- Added for change 3, because its margins were small: a second `approach` x20 must also be lower on both.

"Worst" is one extreme value in a virtual machine and varied from 795 to 3436 us between runs of similar code. The rule can therefore reject harmless changes and accept changes with no real effect.

## Results

| # | Change | Median / worst (us) | Misses | Fault behaviour | Verdict | Source (`docs/results/repeats/`) |
|---|---|---|---|---|---|---|
| 0 | Baseline | 78.5 / 3436 | 0 | 42/42 captures, 0 unexplained trips | reference | `faults_20261204-032513`, `-033054` |
| 1 | One-way actuator path: shared-memory slot + pulse | 43 / 1049 | 0 | same final states; `MOTION FAULT actuator` **later**: kill 90 -> 113 ms, freeze 85 -> 105 ms (medians) | **reverted** | `-034945`, `-041427`, `-042738`, `ipc_shm_actuator_motionfault.txt` |
| 2 | riskd channel without `_NTO_CHF_UNBLOCK`, direct call | 67.5 / 2051 | 0 | same final states; freeze riskd detection **later**: 83/85/87 -> 95/95/102 ms | **reverted** | `-044459`, `-045015` |
| 3 | Batched telemetry (up to 16 events per message, drain every 20 ms) | 74 / 3316; replication 76 / 795 | 0 | same final states and telemetry-loss counts | **kept** (no demonstrated gain) | `-050836`, `-051351`, `-052735` |
| 4 | Runmask: motiond, riskd, actuatord on CPU 1, the rest on CPU 0 | 176 / 2858 | 0 | not run | **reverted** | `-053900` |
| 5 | `mlockall` in motiond, riskd, actuatord, safetyd | 74 / 2948 (compared with 74 / 3316) | 0 | not run | **reverted** (median not lower) | `-054918` |

Changes 4 and 5 are compared with change 3 (the last kept configuration).

## Notes per change

1. The cycle-time drop is partly work leaving the measured cycle: motiond no longer waits for actuatord. End-to-end command latency was not measured. The detection delay is structural: the answer
   to a command is read one cycle later. A slot, unlike a message, outlives its sender, so actuatord refused slot commands older than 100 ms. Lowering the failure limit from 5 to 4 cycles would
   likely restore the detection time; not tried, because it is another safety-logic change. In one job of the first fault run the guest went silent before the injection
   (`ipc_shm_actuator_hang_20261204-035550.txt`); 72 further captures had no loss. Cause unknown.
2. On QNX the kernel timeout did free motiond from a frozen riskd without the flag. The delay comes from the replaced `TimedCaller`: it reports a still-stuck riskd at once, while a direct call
   waits its full 10 ms in every frozen cycle. Skipping the call until riskd answers again was not tried.
3. The 3-6 % difference in the median is within this VM's run-to-run variation, so no speed-up is claimed. Side effect: up to 20 ms of events (before: 5 ms) can be lost when a process exits.
4. All processes and helper threads already had explicit SCHED_FIFO priorities set in the code; only the placement was new. (Found later: `safetyd`'s watchdog loop and `motiond`'s control loop actually ran at 10, see [safety_policy.md](safety_policy.md).) The slowdown was not investigated and other placements were not tried.
5. `mlockall` succeeded in all four processes. No gain on this workload; that does not say it is useless on a loaded or paging system.

## Final configuration

Baseline plus batched telemetry. 10-minute KVM soak (`docs/results/runtime/qnx_soak_ram_20261203-185504_stack.txt`): 30075 cycles, 0 deadline misses, 1 late cycle, max lateness 5.6 ms,
motiond execution median 66 us, p99 431 us, max 4849 us.

## Reruns on the final configuration (KVM, REARM on, 2026-12-04)

| Set | Captures / jobs lost | Unexplained trips | Source (`docs/results/repeats/`) |
|---|---|---|---|
| Stress: burner prio 5, telemetry flood (10 each) | 78 / 2 | 0 | `faults_20261204-123147` |
| Concurrent faults + burner prio 49 | 69 / 1 | 0 | `faults_20261204-131331` |
| Recovery, restart pair, reset refusal | 60 / 0 | 0 | `faults_20261204-140610` |
| Restart pair with REARM off | 10 / 0 | 0 | `faults_20261204-142742` |
| Freeze riskd under three loads (thread/request counters) | 29 / 1 | 0 | `faults_20261204-143831` |

Lost jobs include QNX kernel shutdowns after SIGSTOP; see docs/safety_policy.md ("QNX kernel shutdown on SIGSTOP"). It is open and is not caused by any change in this tier (the first one was
on 2026-12-02, before it).

**Requests and threads while riskd is frozen:** no growth. motiond stayed at 6 threads and never had more than 1 request to riskd outstanding in 30 counter reports
(`faults_20261204-143831_timedcall.txt`).

## Limit, unchanged by this work

No process reconnects to a service that restarted on its own. Clients connect once at start, so a lone restarted riskd, actuatord or safetyd is never used again.
