#!/bin/sh
# Inject ONE process fault into the running stack and print the evidence between capture markers (same format as qnx_capture.sh).
#   sh ./qnx_faultcase.sh kill|freeze motiond|safetyd|actuatord|riskd|telemetryd
# Timeline (hold_far.csv, 16 s): stack up ~2 s, sensor replay starts at T0, fault at T0+8 s, observed until T0+14 s, then everything is stopped.
# Env: BIN (default .)  LOGDIR (default /dev/shmem/edgert on QNX, /tmp/edgert_fault on Linux)  RT (default 1 on QNX only)
ACT=$1; SVC=$2
case "$ACT" in kill) FA=kill;; freeze) FA=stop;; *) echo "usage: qnx_faultcase.sh kill|freeze SERVICE"; exit 2;; esac
case "$SVC" in motiond|safetyd|actuatord|riskd|telemetryd) ;; *) echo "usage: qnx_faultcase.sh kill|freeze motiond|safetyd|actuatord|riskd|telemetryd"; exit 2;; esac
BIN=${BIN:-.}; CSV=${CSV:-hold_far.csv}
[ -x "$BIN/motiond" ] && [ -x "$BIN/faultinj" ] && [ -f "$CSV" ] || { echo "missing binaries or $CSV"; exit 2; }
if [ "$(uname -s)" = "QNX" ]; then RT=${RT:-1}; LOGDIR=${LOGDIR:-/dev/shmem/edgert}; else LOGDIR=${LOGDIR:-/tmp/edgert_fault}; fi
export RT LOGDIR
mkdir -p "$LOGDIR" && rm -f "$LOGDIR"/*.log "$LOGDIR"/*.jsonl
if [ -n "$RT" ]; then P_TELE="--prio 20"; P_DRIVE="--prio 58"; P_SAFE="--prio 60"; P_ACT="--prio 55"; P_RISK="--prio 50"; P_MOT="--prio 50"; P_SENS="--prio 30"; fi
NAME="fault_${ACT}_${SVC}"; RUN=$(date +%Y%m%d-%H%M%S 2>/dev/null)
echo "@@EDGERT-CAPTURE-BEGIN name=$NAME run=$RUN"
echo "@@INFO uname=$(uname -a)"
echo "@@INFO target_clock=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null) (guest clock, not verified)"
echo "@@INFO scenario=$CSV rt=${RT:-0} fault=$ACT $SVC fault_at_s=8 observe_s=6"
echo "@@STACKLOG-BEGIN"
"$BIN/telemetryd" $P_TELE > "$LOGDIR/telemetry.jsonl" 2> "$LOGDIR/telemetryd.log" & PT=$!
sleep 1
"$BIN/drive_sim" $P_DRIVE > "$LOGDIR/drive_sim.log" 2>&1 & PD=$!   # software model of a hardware deadman
sleep 1
"$BIN/actuatord" --drive $P_ACT > "$LOGDIR/actuatord.log" 2>&1 & PA=$!
"$BIN/safetyd" $P_SAFE --grace-ms 4000 > "$LOGDIR/safetyd.log" 2>&1 & PS=$!
"$BIN/riskd" $P_RISK --persist > "$LOGDIR/riskd.log" 2>&1 & PR=$!
sleep 1
"$BIN/motiond" $P_MOT > "$LOGDIR/motiond.log" 2>&1 & PM=$!
sleep 1
"$BIN/sensor_replayd" $P_SENS --csv "$CSV" --tail-ms 1500 > "$LOGDIR/sensor.log" 2>&1 & PX=$!
sleep 8
case "$SVC" in motiond) TP=$PM;; safetyd) TP=$PS;; actuatord) TP=$PA;; riskd) TP=$PR;; telemetryd) TP=$PT;; esac
"$BIN/faultinj" $FA $TP $SVC
sleep 6
if [ "$SVC" = telemetryd ]; then kill $PM $PS 2>/dev/null; sleep 1; fi   # graceful stop so the live motiond prints its MOTION summary (tele_dropped / tele_failed); only here, to keep the other cases unchanged
for p in $PX $PM $PR $PS $PA $PD $PT; do kill -9 $p 2>/dev/null; done
sleep 1
for f in actuatord drive_sim safetyd riskd motiond sensor; do echo "--- $f"; cat "$LOGDIR/$f.log"; done
echo "--- telemetry ($(wc -l < "$LOGDIR/telemetry.jsonl") events)"; cat "$LOGDIR/telemetryd.log"
echo "@@STACKLOG-END rc=0"
echo "@@TELEMETRY-BEGIN"
cat "$LOGDIR/telemetry.jsonl"
echo "@@TELEMETRY-END lines=$(wc -l < "$LOGDIR/telemetry.jsonl") bytes=$(wc -c < "$LOGDIR/telemetry.jsonl")"
echo "@@EDGERT-CAPTURE-END name=$NAME"
