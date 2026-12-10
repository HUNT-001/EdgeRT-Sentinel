#!/bin/sh
# Does every stack thread still run at the priority it was launched with, once the stack has traffic? Run on the QNX target:
#   sh ./qnx_priocheck.sh          (in the directory with the binaries, stack_run.sh and hold_far.csv)
# Starts the stack with RT priorities on hold_far.csv, reads pidin SAMPLES times and compares. Prints PRIOCHECK PASS or FAIL; exit 0 / 1.
# Env: SAMPLES (20)  SETTLE_S (5)  STACK (command that runs the stack)
SAMPLES=${SAMPLES:-20}; SETTLE_S=${SETTLE_S:-5}
# process thread-id wanted-priority what
EXPECT="safetyd 1 60 watchdog_loop
safetyd 3 60 actuator_call_worker
motiond 1 50 control_loop
motiond 3 45 receiver
actuatord 1 55 server_loop
drive_sim 1 58 server_loop
riskd 1 50 server_loop
telemetryd 1 20 server_loop
sensor_replayd 1 30 replay_loop"
if [ -z "$STACK" ]; then STACK="env RT=1 LOGDIR=/dev/shmem/edgert_prio sh ./stack_run.sh . hold_far.csv"; fi
$STACK >/dev/null 2>&1 & SP=$!
sleep "$SETTLE_S"
ALL=""; i=0
while [ $i -lt "$SAMPLES" ]; do
  ALL="$ALL
$(pidin | grep -E "safetyd|motiond|actuatord|riskd|telemetryd|drive_sim|sensor_replayd")"
  i=$((i + 1))
done
wait $SP
echo "$ALL" | awk -v expect="$EXPECT" -v want_n="$SAMPLES" '
  BEGIN { n = split(expect, L, "\n"); for (i = 1; i <= n; i++) { split(L[i], f, " "); k = f[1] " " f[2]; order[i] = k; want[k] = f[3]; what[k] = f[4] } }
  NF >= 4 { name = $3; sub(/.*\//, "", name); k = name " " $2; p = $4; sub(/[a-z]+$/, "", p)
            if (k in want) { seen[k]++; if (p + 0 != want[k] + 0) { bad[k]++; got[k] = p } } }
  END { fail = 0
        for (i = 1; i <= n; i++) { k = order[i]
          if (seen[k] + 0 == 0)      { printf "  %-16s %-22s want %s: NOT SEEN\n", k, what[k], want[k]; fail = 1 }
          else if (bad[k] + 0 > 0)   { printf "  %-16s %-22s want %s: WRONG in %d of %d samples (e.g. %s)\n", k, what[k], want[k], bad[k], seen[k], got[k]; fail = 1 }
          else                       { printf "  %-16s %-22s want %s: ok in %d samples\n", k, what[k], want[k], seen[k] } }
        print (fail ? "PRIOCHECK FAIL" : "PRIOCHECK PASS"); exit fail }'
