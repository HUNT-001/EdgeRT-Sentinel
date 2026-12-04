#!/bin/sh
# Inject ONE process fault into the running stack and print the evidence between capture markers (same format as qnx_capture.sh).
#   sh ./qnx_faultcase.sh kill|freeze motiond|safetyd|actuatord|riskd|telemetryd
# Timeline (hold_far.csv, 16 s): stack up ~2 s, sensor replay starts at T0, fault at T0+8 s, observed until T0+14 s, then everything is stopped.
# Env: STRESS=burn|flood adds background load (item 6): burn = 2 CPU burners at prio 5 (below every stack process and below the shell at 10, which SCHED_FIFO burners at 10 would starve), flood = 2 telemetry flooders at prio 19,
# burnhi = ONE burner at prio 49, just below motiond/riskd (50): it holds one of the 2 CPUs and outranks the sensor replay, telemetryd, motiond's receiver (45) and
# this shell. Two of them would starve all of those (and the test itself), hence one.
# Env: BIN (default .)  LOGDIR (default /dev/shmem/edgert on QNX, /tmp/edgert_fault on Linux)  RT (default 1 on QNX only)
ACT=$1; SVC=$2
case "$ACT" in kill) FA=kill;; freeze) FA=stop;; *) echo "usage: qnx_faultcase.sh kill|freeze SERVICE"; exit 2;; esac
case "$SVC" in motiond|safetyd|actuatord|riskd|telemetryd) ;; *) echo "usage: qnx_faultcase.sh kill|freeze motiond|safetyd|actuatord|riskd|telemetryd"; exit 2;; esac
BIN=${BIN:-.}; CSV=${CSV:-hold_far.csv}
[ -x "$BIN/motiond" ] && [ -x "$BIN/faultinj" ] && [ -f "$CSV" ] || { echo "missing binaries or $CSV"; exit 2; }
if [ "$(uname -s)" = "QNX" ]; then RT=${RT:-1}; LOGDIR=${LOGDIR:-/dev/shmem/edgert}; else LOGDIR=${LOGDIR:-/tmp/edgert_fault}; fi
export RT LOGDIR
mkdir -p "$LOGDIR" && rm -f "$LOGDIR"/*.log "$LOGDIR"/*.jsonl "$LOGDIR/load1.log" "$LOGDIR/load2.log"
# REARM_PENDING (item 9) is ON by default: actuatord, safetyd and motiond get --state-dir. REARM=0 disables it.
# The markers are removed by name, not chained after mkdir: on QNX /dev/shmem a failing mkdir must not leave an earlier run's markers behind.
REARM=${REARM:-1}; SD=""
rm -f "$LOGDIR/state/actuatord.started" "$LOGDIR/state/safetyd.started" "$LOGDIR/state/motiond.started"
if [ "$REARM" != 0 ]; then mkdir -p "$LOGDIR/state" 2>/dev/null; SD="--state-dir $LOGDIR/state"; fi
if [ -n "$RT" ]; then P_TELE="--prio 20"; P_DRIVE="--prio 58"; P_SAFE="--prio 60"; P_ACT="--prio 55"; P_RISK="--prio 50"; P_MOT="--prio 50"; P_SENS="--prio 30"; fi
case "${STRESS:-}" in ""|burn|flood|burnhi) ;; *) echo "STRESS must be burn, flood or burnhi"; exit 2;; esac
NAME="fault_${ACT}_${SVC}${STRESS:+_$STRESS}"; RUN=$(date +%Y%m%d-%H%M%S 2>/dev/null)
echo "@@EDGERT-CAPTURE-BEGIN name=$NAME run=$RUN"
echo "@@INFO uname=$(uname -a)"
echo "@@INFO target_clock=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null) (guest clock, not verified)"
echo "@@INFO scenario=$CSV rt=${RT:-0} fault=$ACT $SVC fault_at_s=8 observe_s=6 stress=${STRESS:-none} rearm=$REARM"
echo "@@STACKLOG-BEGIN"
"$BIN/telemetryd" $P_TELE > "$LOGDIR/telemetry.jsonl" 2> "$LOGDIR/telemetryd.log" & PT=$!
sleep 1
"$BIN/drive_sim" $P_DRIVE > "$LOGDIR/drive_sim.log" 2>&1 & PD=$!   # software model of a hardware deadman
sleep 1
"$BIN/actuatord" --drive $SD $P_ACT > "$LOGDIR/actuatord.log" 2>&1 & PA=$!
"$BIN/safetyd" $SD $P_SAFE --grace-ms 4000 > "$LOGDIR/safetyd.log" 2>&1 & PS=$!
"$BIN/riskd" $P_RISK --persist > "$LOGDIR/riskd.log" 2>&1 & PR=$!
sleep 1
"$BIN/motiond" $SD $P_MOT > "$LOGDIR/motiond.log" 2>&1 & PM=$!
sleep 1
if [ -n "$STRESS" ]; then   # background load starts before the sensor replay, so the whole observed window is under load
  if [ "$STRESS" = burn ]; then L1="$BIN/loadgen burn --prio 5"; else L1="$BIN/loadgen flood --prio 19"; fi
  [ "$STRESS" = burnhi ] && L1="$BIN/loadgen burn --prio 49"
  $L1 > "$LOGDIR/load1.log" 2>&1 & PL1=$!
  [ "$STRESS" = burnhi ] || { $L1 > "$LOGDIR/load2.log" 2>&1 & PL2=$!; }
fi
"$BIN/sensor_replayd" $P_SENS --csv "$CSV" --tail-ms 1500 > "$LOGDIR/sensor.log" 2>&1 & PX=$!
sleep 8
case "$SVC" in motiond) TP=$PM;; safetyd) TP=$PS;; actuatord) TP=$PA;; riskd) TP=$PR;; telemetryd) TP=$PT;; esac
"$BIN/faultinj" $FA $TP $SVC
sleep 6
if [ "$SVC" = telemetryd ] || [ -n "$STRESS" ]; then kill $PM $PS 2>/dev/null; sleep 1; fi   # graceful stop so the live motiond prints its MOTION summary (tele_dropped / tele_failed); only here, to keep the other cases unchanged
[ -n "$STRESS" ] && { kill $PL1 $PL2 2>/dev/null; sleep 1; }   # graceful, so loadgen prints its iteration count
for p in $PL1 $PL2 $PX $PM $PR $PS $PA $PD $PT; do kill -9 $p 2>/dev/null; done
sleep 1
[ -n "$STRESS" ] && { echo "--- load"; cat "$LOGDIR/load1.log" "$LOGDIR/load2.log" 2>/dev/null; }
for f in actuatord drive_sim safetyd riskd motiond sensor; do echo "--- $f"; cat "$LOGDIR/$f.log"; done
FLOODN=0
if [ "$STRESS" = flood ]; then   # the flooder's own events (src telemetry) would swamp the console capture: drop them, keep the count
  FLOODN=$(grep -c '"src":"telemetry"' "$LOGDIR/telemetry.jsonl"); grep -v '"src":"telemetry"' "$LOGDIR/telemetry.jsonl" > "$LOGDIR/telemetry.f"; mv "$LOGDIR/telemetry.f" "$LOGDIR/telemetry.jsonl"
  echo "flood events from loadgen removed from the capture: $FLOODN"
fi
echo "--- telemetry ($(wc -l < "$LOGDIR/telemetry.jsonl") events)"; cat "$LOGDIR/telemetryd.log"
echo "@@STACKLOG-END rc=0"
echo "@@TELEMETRY-BEGIN"
cat "$LOGDIR/telemetry.jsonl"
echo "@@TELEMETRY-END lines=$(wc -l < "$LOGDIR/telemetry.jsonl") bytes=$(wc -c < "$LOGDIR/telemetry.jsonl")"
echo "@@EDGERT-CAPTURE-END name=$NAME"
