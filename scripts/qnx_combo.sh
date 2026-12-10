#!/bin/sh
# Concurrent-fault cases (item 7) and recovery cases (item 8). One stack run per case, evidence between capture markers (same format as qnx_faultcase.sh).
#   sh ./qnx_combo.sh CASE      CASE = riskd_motiond_delay | safetyd_actuatord_kill | safetyd_actuatord_freeze
#                                      recover_riskd_freeze | recover_motiond_freeze | recover_safetyd_freeze | recover_actuatord_freeze | rearm_double_restart
#   rearm_double_restart    (item 9) motiond is killed (safetyd trips, actuatord latches), then actuatord, safetyd, motiond and the sensor replay are
#                           all restarted at T0+9 s. With REARM=0 the restarted actuatord and safetyd have lost the latch and the restarted motiond starts
#                           DEGRADED, so the stack drives again with no operator reset. By default (--state-dir) they come up in REARM_PENDING
#                           and stay at 0 until the operator reset at T0+14 s.
# Timeline (hold_far.csv, 16 s replay): stack up ~3 s, sensor replay starts at T0, fault(s) at T0+8 s, observed until T0+14 s, then everything is stopped.
#   riskd_motiond_delay     motiond is SIGSTOPped for 80 ms (> the 60 ms heartbeat timeout) and riskd is killed at the same moment
#   safetyd_actuatord_*     safetyd and actuatord are killed (or SIGSTOPped) back to back: nobody supervises the actuator any more
#   recover_<svc>_freeze    the process is SIGSTOPped at T0+8 and resumed (SIGCONT) at T0+9; operator reset (opctl) at T0+10. MARK lines (faultinj mark)
#                           timestamp the reset request on the target's monotonic clock. (A killed and restarted server cannot be used for a
#                           recovery measurement: the running clients hold no reconnect logic, see docs/safety_policy.md.)
# Env: BIN (default .)  LOGDIR (default /dev/shmem/edgert on QNX, /tmp/edgert_fault on Linux)  RT (default 1 on QNX only)  REARM (default 1; 0 disables --state-dir, item 9)
CASE=$1
case "$CASE" in riskd_motiond_delay|safetyd_actuatord_kill|safetyd_actuatord_freeze|recover_riskd_freeze|recover_motiond_freeze|recover_safetyd_freeze|recover_actuatord_freeze|rearm_double_restart) ;; *) echo "usage: qnx_combo.sh CASE (see header)"; exit 2;; esac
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
if [ -n "$RT" ]; then P_TELE="--prio 20"; P_DRIVE="--prio 62"; P_SAFE="--prio 60"; P_ACT="--prio 61"; P_RISK="--prio 50"; P_MOT="--prio 50"; P_SENS="--prio 30"; fi
case "$CASE" in recover_*|rearm_*) NAME="$CASE";; *) NAME="fault_combo_$CASE";; esac
# names: unsuffixed = default (REARM on); _norearm = disabled. The item 9 case always says which one it was.
case "$CASE" in   # concurrent cases restart nothing, so the flag does not change them and their names stay comparable
  recover_*|rearm_*) if [ "$REARM" = 0 ]; then NAME="${NAME}_norearm"; elif [ "$CASE" = rearm_double_restart ]; then NAME="${NAME}_rearm"; fi;;
esac
RUN=$(date +%Y%m%d-%H%M%S 2>/dev/null)
echo "@@EDGERT-CAPTURE-BEGIN name=$NAME run=$RUN"
echo "@@INFO uname=$(uname -a)"
echo "@@INFO target_clock=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null) (guest clock, not verified)"
echo "@@INFO scenario=$CSV rt=${RT:-0} case=$CASE fault_at_s=8 observe_until_s=14 rearm=$REARM"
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
"$BIN/sensor_replayd" $P_SENS --csv "$CSV" --tail-ms 1500 > "$LOGDIR/sensor.log" 2>&1 & PX=$!
sleep 8
EXTRA=""
case "$CASE" in
  riskd_motiond_delay)
    "$BIN/faultinj" delay $PM motiond 80 & PJ=$!
    "$BIN/faultinj" kill $PR riskd
    wait $PJ
    sleep 6 ;;
  safetyd_actuatord_kill)
    "$BIN/faultinj" kill $PS safetyd
    "$BIN/faultinj" kill $PA actuatord
    sleep 6 ;;
  safetyd_actuatord_freeze)
    "$BIN/faultinj" stop $PS safetyd
    "$BIN/faultinj" stop $PA actuatord
    sleep 6 ;;
  recover_*_freeze)
    case "$CASE" in recover_riskd_freeze) TP=$PR; TL=riskd;; recover_motiond_freeze) TP=$PM; TL=motiond;; recover_safetyd_freeze) TP=$PS; TL=safetyd;; *) TP=$PA; TL=actuatord;; esac
    "$BIN/faultinj" stop $TP $TL
    sleep 1
    "$BIN/faultinj" cont $TP $TL
    sleep 1 ;;
  rearm_double_restart)
    "$BIN/faultinj" kill $PM motiond
    sleep 1
    "$BIN/faultinj" mark restart_all
    kill -9 $PX $PA $PS 2>/dev/null
    "$BIN/actuatord" --drive $SD $P_ACT > "$LOGDIR/actuatord2.log" 2>&1 & PA2=$!
    "$BIN/safetyd" $SD $P_SAFE --grace-ms 4000 > "$LOGDIR/safetyd2.log" 2>&1 & PS2=$!
    "$BIN/motiond" $SD $P_MOT > "$LOGDIR/motiond2.log" 2>&1 & PM2=$!
    sleep 1
    "$BIN/sensor_replayd" $P_SENS --csv "$CSV" --tail-ms 1500 > "$LOGDIR/sensor2.log" 2>&1 & PX2=$!
    EXTRA="actuatord2 safetyd2 motiond2 sensor2"
    sleep 4 ;;
esac
case "$CASE" in recover_*|rearm_*)
  "$BIN/faultinj" mark reset_request
  "$BIN/opctl" reset > "$LOGDIR/opctl.log" 2>&1; ORC=$?
  "$BIN/faultinj" mark reset_returned
  echo "OPCTL rc=$ORC" >> "$LOGDIR/opctl.log"
  sleep 4 ;;
esac
case "$CASE" in recover_*|rearm_*) EXTRA="$EXTRA opctl";; esac
for p in $PX $PX2 $PM $PM2 $PR $PS $PA $PS2 $PA2 $PD $PT; do kill -9 $p 2>/dev/null; done
sleep 1
for f in actuatord $EXTRA drive_sim safetyd riskd motiond sensor; do [ -f "$LOGDIR/$f.log" ] && { echo "--- $f"; cat "$LOGDIR/$f.log"; }; done
echo "--- telemetry ($(wc -l < "$LOGDIR/telemetry.jsonl") events)"; cat "$LOGDIR/telemetryd.log"
echo "@@STACKLOG-END rc=0"
echo "@@TELEMETRY-BEGIN"
cat "$LOGDIR/telemetry.jsonl"
echo "@@TELEMETRY-END lines=$(wc -l < "$LOGDIR/telemetry.jsonl") bytes=$(wc -c < "$LOGDIR/telemetry.jsonl")"
echo "@@EDGERT-CAPTURE-END name=$NAME"
