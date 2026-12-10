#!/bin/sh
# Launch the whole pipeline on one machine (QNX target shell or Linux host) and replay a scenario.
#   stack_run.sh BIN_DIR SCENARIO.csv [motiond args, e.g. --crash-after 50]
# Env: REARM (default 1; REARM=0 disables restart detection / REARM_PENDING)   LOGDIR (default /tmp/edgert_stack)   RT=1 -> SCHED_FIFO priorities (QNX)   TAIL_MS (default 1500)
# POSIX sh only: runs under QNX ksh and bash. Prints all logs at the end.
BIN=$1; CSV=$2
[ -x "$BIN/motiond" ] && [ -f "$CSV" ] || { echo "usage: stack_run.sh BIN_DIR SCENARIO.csv [motiond args]"; exit 2; }
shift 2
LOGDIR=${LOGDIR:-/tmp/edgert_stack}; TAIL_MS=${TAIL_MS:-1500}
mkdir -p "$LOGDIR" && rm -f "$LOGDIR"/*.log "$LOGDIR"/*.jsonl
# REARM_PENDING (item 9) is ON by default: actuatord, safetyd and motiond get --state-dir. REARM=0 disables it.
# The markers are removed by name, not chained after mkdir: on QNX /dev/shmem a failing mkdir must not leave an earlier run's markers behind.
REARM=${REARM:-1}; SD=""
rm -f "$LOGDIR/state/actuatord.started" "$LOGDIR/state/safetyd.started" "$LOGDIR/state/motiond.started"
if [ "$REARM" != 0 ]; then mkdir -p "$LOGDIR/state" 2>/dev/null; SD="--state-dir $LOGDIR/state"; fi

if [ -n "$RT" ]; then
  P_TELE="--prio 20"; P_DRIVE="--prio 62"; P_SAFE="--prio 60"; P_ACT="--prio 61"; P_RISK="--prio 50"; P_MOT="--prio 50"; P_SENS="--prio 30"
fi

PIDS=""
cleanup() { for p in $PIDS; do kill $p 2>/dev/null; done; }
trap cleanup EXIT INT TERM

"$BIN/telemetryd" $P_TELE > "$LOGDIR/telemetry.jsonl" 2> "$LOGDIR/telemetryd.log" & PIDS="$PIDS $!"
sleep 0.3 2>/dev/null || sleep 1
"$BIN/drive_sim" $P_DRIVE > "$LOGDIR/drive_sim.log" 2>&1 & PIDS="$PIDS $!"   # software model of a hardware deadman
sleep 0.3 2>/dev/null || sleep 1
"$BIN/actuatord" --drive $SD $P_ACT > "$LOGDIR/actuatord.log" 2>&1 & PIDS="$PIDS $!"
"$BIN/safetyd" $SD $P_SAFE --grace-ms 4000 > "$LOGDIR/safetyd.log" 2>&1 & SAFE=$!; PIDS="$PIDS $SAFE"
"$BIN/riskd" $P_RISK --persist > "$LOGDIR/riskd.log" 2>&1 & PIDS="$PIDS $!"
sleep 1
"$BIN/motiond" $SD $P_MOT "$@" > "$LOGDIR/motiond.log" 2>&1 & MOT=$!; PIDS="$PIDS $MOT"
sleep 1
"$BIN/sensor_replayd" $P_SENS --csv "$CSV" --tail-ms "$TAIL_MS" > "$LOGDIR/sensor.log" 2>&1
RC=$?

# Stop order: safetyd and motiond together (a normal shutdown must be neither a heartbeat loss nor a supervisor
# loss: actuatord needs 100 ms without safetyd to latch and motiond exits well inside that), then the rest.
kill $SAFE $MOT 2>/dev/null; sleep 1
cleanup; sleep 1

for f in actuatord drive_sim safetyd riskd motiond sensor; do echo "--- $f"; cat "$LOGDIR/$f.log"; done
echo "--- telemetry ($(wc -l < "$LOGDIR/telemetry.jsonl") events, full stream in $LOGDIR/telemetry.jsonl)"; cat "$LOGDIR/telemetryd.log"
exit $RC
