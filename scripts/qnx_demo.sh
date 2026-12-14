#!/bin/sh
# About 19 s on screen: the stack drives at 1000 mm/s, motiond is killed (or frozen), safetyd trips and the actuator stops.
#   sh ./qnx_demo.sh [kill|freeze]
# Every line it prints starts with "DEMO| "; scripts/qnx_demo.py shows only those. The ACT/SAFETYD/DRIVE lines are the processes' own log lines.
# Env: BIN (default .)  CSV (default hold_far.csv)  LOGDIR (default /dev/shmem/edgert_demo on QNX, /tmp/edgert_demo on Linux)  RT (default 1 on QNX only)
ACT=${1:-kill}
case "$ACT" in kill) FA=kill;; freeze) FA=stop;; *) echo "usage: qnx_demo.sh [kill|freeze]"; exit 2;; esac
BIN=${BIN:-.}; CSV=${CSV:-hold_far.csv}
[ -x "$BIN/motiond" ] && [ -x "$BIN/faultinj" ] && [ -f "$CSV" ] || { echo "DEMO| missing binaries or $CSV"; echo "DEMO-END rc=2"; exit 2; }
if [ "$(uname -s)" = "QNX" ]; then RT=${RT:-1}; LOGDIR=${LOGDIR:-/dev/shmem/edgert_demo}; else LOGDIR=${LOGDIR:-/tmp/edgert_demo}; fi
if [ -n "$RT" ]; then P_TELE="--prio 20"; P_DRIVE="--prio 62"; P_SAFE="--prio 60"; P_ACT="--prio 61"; P_RISK="--prio 50"; P_MOT="--prio 50"; P_SENS="--prio 30"; fi
mkdir -p "$LOGDIR" && rm -f "$LOGDIR"/*.log "$LOGDIR"/*.jsonl
say() { echo "DEMO| $*"; }

# first line of file $1 that matches the pattern $2 and whose t_ms is not before $3
after() {
  while read -r line; do
    case "$line" in $2) t=${line#*t_ms=}; t=${t%% *}; [ "$t" -ge "$3" ] && { echo "$line"; return 0; };; esac
  done < "$1"
  return 1
}
show() {   # $1 = log file, $2 = pattern, $3 = what it means
  l=$(after "$LOGDIR/$1" "$2" "$T0") || { say "MISSING: $3"; RC=1; return; }
  t=${l#*t_ms=}; t=${t%% *}
  say "+$((t - T0)) ms  $3"
  say "          $l"
}

say "EdgeRT Sentinel on $(uname -s) $(uname -r)"
"$BIN/telemetryd" $P_TELE > "$LOGDIR/telemetry.jsonl" 2> "$LOGDIR/telemetryd.log" & PT=$!
sleep 1
"$BIN/drive_sim" $P_DRIVE > "$LOGDIR/drive_sim.log" 2>&1 & PD=$!
"$BIN/actuatord" --drive $P_ACT > "$LOGDIR/actuatord.log" 2>&1 & PA=$!
"$BIN/safetyd" $P_SAFE --grace-ms 3000 > "$LOGDIR/safetyd.log" 2>&1 & PS=$!
"$BIN/riskd" $P_RISK --persist > "$LOGDIR/riskd.log" 2>&1 & PR=$!
sleep 1
"$BIN/motiond" $P_MOT > "$LOGDIR/motiond.log" 2>&1 & PM=$!
sleep 1
"$BIN/sensor_replayd" $P_SENS --csv "$CSV" --tail-ms 1500 > "$LOGDIR/sensor.log" 2>&1 & PX=$!
say "motiond (50 Hz control), riskd, actuatord, safetyd (watchdog), telemetryd, drive_sim, sensor replay"
say "driving..."
sleep 7
last=""; while read -r line; do case "$line" in "ACT t_ms="*) last=$line;; esac; done < "$LOGDIR/actuatord.log"
say "          $last"
say ""
say ">>> FAULT: $ACT motiond <<<"
inj=$("$BIN/faultinj" $FA $PM motiond)
say "          $inj"
T0=${inj#*t_ms=}; T0=${T0%% *}
sleep 2
RC=0
show safetyd.log   "SAFETYD trip *"                  "TRIP: safetyd heartbeat watchdog"
show actuatord.log "ACT t_ms=* applied=0 *"          "STOP: actuatord applies speed 0"
show drive_sim.log "DRIVE t_ms=* output=0 *"         "STOP: drive output 0 (drive_sim, a software model of a deadman)"
say ""
[ "$RC" = 0 ] && say "Stopped. The latch holds until an operator reset."
sleep 6   # hold the last frame for the recording
for p in $PX $PM $PR $PS $PA $PD $PT; do kill -9 $p 2>/dev/null; done
sleep 1
echo "DEMO-END rc=$RC"
exit $RC
