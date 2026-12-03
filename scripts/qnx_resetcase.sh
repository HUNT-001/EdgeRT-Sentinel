#!/bin/sh
# reset_refusal: kill safetyd, let actuatord latch SUPERVISOR_LOST, then ask for an operator reset with opctl and
# record that it is REFUSED (opctl exit code 3, "MOTION RESET rejected", actuator stays at 0).
#   sh ./qnx_resetcase.sh        Timeline (hold_far.csv): stack up ~2 s, sensor replay at T0, safetyd killed at T0+8 s,
#   opctl reset at T0+9.5 s (after the 100 ms supervisor latch), observed until T0+12 s, then everything is stopped.
# Env: BIN (default .)  LOGDIR (default /dev/shmem/edgert on QNX, /tmp/edgert_fault on Linux)  RT (default 1 on QNX only)
BIN=${BIN:-.}; CSV=${CSV:-hold_far.csv}
[ -x "$BIN/motiond" ] && [ -x "$BIN/faultinj" ] && [ -x "$BIN/opctl" ] && [ -f "$CSV" ] || { echo "missing binaries or $CSV"; exit 2; }
if [ "$(uname -s)" = "QNX" ]; then RT=${RT:-1}; LOGDIR=${LOGDIR:-/dev/shmem/edgert}; else LOGDIR=${LOGDIR:-/tmp/edgert_fault}; fi
export RT LOGDIR
mkdir -p "$LOGDIR" && rm -f "$LOGDIR"/*.log "$LOGDIR"/*.jsonl
# REARM_PENDING (item 9) is ON by default: actuatord, safetyd and motiond get --state-dir. REARM=0 disables it.
# The markers are removed by name, not chained after mkdir: on QNX /dev/shmem a failing mkdir must not leave an earlier run's markers behind.
REARM=${REARM:-1}; SD=""
rm -f "$LOGDIR/state/actuatord.started" "$LOGDIR/state/safetyd.started" "$LOGDIR/state/motiond.started"
if [ "$REARM" != 0 ]; then mkdir -p "$LOGDIR/state" 2>/dev/null; SD="--state-dir $LOGDIR/state"; fi
if [ -n "$RT" ]; then P_TELE="--prio 20"; P_DRIVE="--prio 58"; P_SAFE="--prio 60"; P_ACT="--prio 55"; P_RISK="--prio 50"; P_MOT="--prio 50"; P_SENS="--prio 30"; fi
NAME="reset_refusal"; RUN=$(date +%Y%m%d-%H%M%S 2>/dev/null)
echo "@@EDGERT-CAPTURE-BEGIN name=$NAME run=$RUN"
echo "@@INFO uname=$(uname -a)"
echo "@@INFO target_clock=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null) (guest clock, not verified)"
echo "@@INFO scenario=$CSV rt=${RT:-0} fault=kill safetyd then opctl reset fault_at_s=8 reset_at_s=9.5 rearm=$REARM"
echo "@@STACKLOG-BEGIN"
"$BIN/telemetryd" $P_TELE > "$LOGDIR/telemetry.jsonl" 2> "$LOGDIR/telemetryd.log" & PT=$!
sleep 1
"$BIN/drive_sim" $P_DRIVE > "$LOGDIR/drive_sim.log" 2>&1 & PD=$!
sleep 1
"$BIN/actuatord" --drive $SD $P_ACT > "$LOGDIR/actuatord.log" 2>&1 & PA=$!
"$BIN/safetyd" $SD $P_SAFE --grace-ms 4000 > "$LOGDIR/safetyd.log" 2>&1 & PS=$!
"$BIN/riskd" $P_RISK --persist > "$LOGDIR/riskd.log" 2>&1 & PR=$!
sleep 1
"$BIN/motiond" $SD $P_MOT > "$LOGDIR/motiond.log" 2>&1 & PM=$!
sleep 1
"$BIN/sensor_replayd" $P_SENS --csv "$CSV" --tail-ms 1500 > "$LOGDIR/sensor.log" 2>&1 & PX=$!
sleep 8
"$BIN/faultinj" kill $PS safetyd
sleep 1
"$BIN/opctl" reset > "$LOGDIR/opctl.log" 2>&1; ORC=$?
echo "OPCTL rc=$ORC" >> "$LOGDIR/opctl.log"
sleep 2
for p in $PX $PM $PR $PS $PA $PD $PT; do kill -9 $p 2>/dev/null; done
sleep 1
for f in actuatord drive_sim safetyd riskd motiond sensor opctl; do echo "--- $f"; cat "$LOGDIR/$f.log"; done
echo "--- telemetry ($(wc -l < "$LOGDIR/telemetry.jsonl") events)"; cat "$LOGDIR/telemetryd.log"
echo "@@STACKLOG-END rc=0"
echo "@@TELEMETRY-BEGIN"
cat "$LOGDIR/telemetry.jsonl"
echo "@@TELEMETRY-END lines=$(wc -l < "$LOGDIR/telemetry.jsonl") bytes=$(wc -c < "$LOGDIR/telemetry.jsonl")"
echo "@@EDGERT-CAPTURE-END name=$NAME"
