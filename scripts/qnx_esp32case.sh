#!/bin/sh
# External deadman (ESP32-S3) runs. The board must be attached to the guest as a serial port (qnx_autorun.py --esp32 DEV).
#   sh ./qnx_esp32case.sh healthy|freeze_actuatord|kill_drive|guest_stop|stack_stop|load_equal|cpu_hog|cpu_hog_all|load_56
# load_equal: hold_far.csv; 2 s after the sensor replay starts (board already armed), 4 SCHED_FIFO busy loops at priority 50 (the priority
#   of motiond's control threads and riskd) for 10 s. cpu_hog: 3 s after, ONE busy loop at priority 63 (above every stack thread) for 8 s.
#   cpu_hog_all: as cpu_hog but 4 loops, one for every core of the Pi. load_56: as load_equal but at priority 56.
#   All stop by themselves (loadgen --seconds, with its alarm fallback); nothing from the host is needed. While 4 loops run, this shell and
#   ssh (priority 10) get no CPU. Then 4 s of observation and "ESP-ALIVE" (which stack processes still run). Nothing restarts a process.
# The stack starts without sensor input; someone presses BOOT on the board (LED blinking blue). The case starts once the
# board reports "ESP armed". The ESP32's own timestamps (t_us) are the evidence; ESPRX t_ms is the guest time the line was READ.
# healthy: approach scenario. freeze_actuatord / kill_drive: hold_far.csv, fault at 5 s. guest_stop: prints @@ESP-STOP-NOW and
# the runner on the host stops the whole virtual machine through the QEMU monitor.
# stack_stop (a real target has no hypervisor to pause): SIGSTOP to every stack process at once (drive_sim included) for 8 s, then SIGCONT.
# The kernel keeps running; this is NOT a frozen OS. Marks: before_stack_stop / after_stack_stop.
# Env: ESPDEV (default /dev/ser2)  ARM_WAIT_S (default 90)  BIN  LOGDIR  RT  REARM
# LOAD=N (default 0) runs N "loadgen burn" CPU burners at SCHED_FIFO priority LOAD_PRIO (default 5, below every stack process
# and the shell) from before the BOOT prompt to the end of the case. They are killed on every exit path (trap). stack_stop does not stop them.
CASE=$1
HOG_N=0
case "$CASE" in healthy) CSV=approach_stop.csv;; freeze_actuatord|kill_drive|guest_stop|stack_stop) CSV=hold_far.csv;;
  load_equal) CSV=hold_far.csv; HOG_N=4; HOG_PRIO=50; HOG_S=${HOG_S:-10}; HOG_LEAD=2;;
  cpu_hog) CSV=hold_far.csv; HOG_N=1; HOG_PRIO=63; HOG_S=${HOG_S:-8}; HOG_LEAD=3;;
  cpu_hog_all) CSV=hold_far.csv; HOG_N=4; HOG_PRIO=63; HOG_S=${HOG_S:-8}; HOG_LEAD=3;;
  load_56) CSV=hold_far.csv; HOG_N=4; HOG_PRIO=56; HOG_S=${HOG_S:-10}; HOG_LEAD=2;;
  *) echo "usage: qnx_esp32case.sh healthy|freeze_actuatord|kill_drive|guest_stop|stack_stop|load_equal|cpu_hog|cpu_hog_all|load_56"; exit 2;; esac
BIN=${BIN:-.}; ESPDEV=${ESPDEV:-/dev/ser2}; ARM_WAIT_S=${ARM_WAIT_S:-90}
LOAD=${LOAD:-0}; LOAD_PRIO=${LOAD_PRIO:-5}; LOAD_PIDS=""
case "$LOAD$LOAD_PRIO" in *[!0-9]*) echo "LOAD and LOAD_PRIO must be numbers"; exit 2;; esac
[ "$HOG_N" = 0 ] || [ "$LOAD" = 0 ] || { echo "LOAD does not go with $CASE"; exit 2; }
[ "$LOAD$HOG_N" = 00 ] || [ -x "$BIN/loadgen" ] || { echo "missing $BIN/loadgen"; echo "@@EDGERT-CAPTURE-END name=esp32_$CASE"; exit 2; }
stop_load() { [ -n "$LOAD_PIDS" ] && { kill $LOAD_PIDS 2>/dev/null; sleep 1; kill -9 $LOAD_PIDS 2>/dev/null; LOAD_PIDS=""; }; return 0; }
trap stop_load EXIT
trap 'exit 129' HUP; trap 'exit 130' INT; trap 'exit 143' TERM
[ -x "$BIN/motiond" ] && [ -x "$BIN/faultinj" ] && [ -f "$CSV" ] || { echo "missing binaries or $CSV"; exit 2; }
[ -e "$ESPDEV" ] || { echo "ESP32-NO-PORT $ESPDEV"; echo "@@EDGERT-CAPTURE-END name=esp32_$CASE"; exit 2; }
if [ "$(uname -s)" = "QNX" ]; then RT=${RT:-1}; LOGDIR=${LOGDIR:-/dev/shmem/edgert}; else LOGDIR=${LOGDIR:-/tmp/edgert_fault}; fi
export RT LOGDIR
mkdir -p "$LOGDIR" && rm -f "$LOGDIR"/*.log "$LOGDIR"/*.jsonl
REARM=${REARM:-1}; SD=""
rm -f "$LOGDIR"/hog[1-4].log "$LOGDIR/state/actuatord.started" "$LOGDIR/state/safetyd.started" "$LOGDIR/state/motiond.started"
if [ "$REARM" != 0 ]; then mkdir -p "$LOGDIR/state" 2>/dev/null; SD="--state-dir $LOGDIR/state"; fi
if [ -n "$RT" ]; then P_TELE="--prio 20"; P_DRIVE="--prio 62"; P_SAFE="--prio 60"; P_ACT="--prio 61"; P_RISK="--prio 50"; P_MOT="--prio 50"; P_SENS="--prio 30"; fi
NAME="esp32_$CASE"; RUN=$(date +%Y%m%d-%H%M%S 2>/dev/null)
echo "@@EDGERT-CAPTURE-BEGIN name=$NAME run=$RUN"
echo "@@INFO uname=$(uname -a)"
echo "@@INFO target_clock=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null) (guest clock, not verified)"
echo "@@INFO scenario=$CSV rt=${RT:-0} case=$CASE espdev=$ESPDEV rearm=$REARM"
[ "$LOAD" = 0 ] || echo "@@INFO load=${LOAD}x_loadgen_burn prio=$LOAD_PRIO"
[ "$HOG_N" = 0 ] || echo "@@INFO hog=${HOG_N}x_loadgen_burn prio=$HOG_PRIO policy=SCHED_FIFO seconds=$HOG_S start_after_sensor_s=$HOG_LEAD"
echo "@@STACKLOG-BEGIN"
"$BIN/telemetryd" $P_TELE > "$LOGDIR/telemetry.jsonl" 2> "$LOGDIR/telemetryd.log" & PT=$!
sleep 1
"$BIN/drive_sim" $P_DRIVE --esp32 "$ESPDEV" > "$LOGDIR/drive_sim.log" 2>&1 & PD=$!
sleep 1
"$BIN/actuatord" --drive $SD $P_ACT > "$LOGDIR/actuatord.log" 2>&1 & PA=$!
"$BIN/safetyd" $SD $P_SAFE --grace-ms 4000 > "$LOGDIR/safetyd.log" 2>&1 & PS=$!
"$BIN/riskd" $P_RISK --persist > "$LOGDIR/riskd.log" 2>&1 & PR=$!
sleep 1
"$BIN/motiond" $SD $P_MOT > "$LOGDIR/motiond.log" 2>&1 & PM=$!
sleep 1
i=0
while [ $i -lt "$LOAD" ]; do
  i=$((i + 1))
  "$BIN/loadgen" burn --prio "$LOAD_PRIO" > "$LOGDIR/load$i.log" 2>&1 & LOAD_PIDS="$LOAD_PIDS $!"
done
# ask for the press only when the board itself reports that it is latched and being sent keepalives (LED blinking blue)
i=0; WAITING=0
while [ $i -lt "${BOARD_WAIT_S:-10}" ]; do
  case "$(grep "ESP status" "$LOGDIR/drive_sim.log" 2>/dev/null | tail -1)" in *state=LATCHED*) WAITING=1; break;; *state=ARMED*) break;; esac
  sleep 1; i=$((i + 1))
done
if [ "$WAITING" = 1 ]; then echo "@@ESP-ARM-NOW case=$CASE (press BOOT while the LED blinks blue)"; else echo "@@ESP-BOARD-NOT-WAITING case=$CASE"; fi
i=0; ARMED=0
while [ $i -lt "$ARM_WAIT_S" ]; do
  if grep -q "ESP armed" "$LOGDIR/drive_sim.log"; then ARMED=1; break; fi
  sleep 1; i=$((i + 1))
done
echo "ESP-ARMED-WAIT armed=$ARMED waited_s=$i"
PX=""
if [ "$ARMED" = 1 ]; then
  "$BIN/sensor_replayd" $P_SENS --csv "$CSV" --tail-ms 1500 > "$LOGDIR/sensor.log" 2>&1 & PX=$!
  case "$CASE" in
    healthy) wait $PX; "$BIN/faultinj" mark scenario_done;;
    freeze_actuatord) sleep 5; "$BIN/faultinj" stop $PA actuatord; sleep 3;;
    kill_drive) sleep 5; "$BIN/faultinj" kill $PD drive_sim; sleep 2
                echo "--- esp reports after drive_sim was killed" ; "$BIN/drive_sim" --esp32 "$ESPDEV" --listen-ms 1500;;
    stack_stop) sleep 5; "$BIN/faultinj" mark before_stack_stop; kill -STOP $PD $PA $PS $PR $PM $PX $PT; sleep 8; kill -CONT $PD $PA $PS $PR $PM $PX $PT; "$BIN/faultinj" mark after_stack_stop; sleep 3;;
    load_equal|cpu_hog|cpu_hog_all|load_56)
      sleep $HOG_LEAD
      if command -v pidin >/dev/null; then echo "--- pidin before the load"; pidin | grep -E "safetyd|motiond|actuatord|riskd|telemetryd|drive_sim|sensor_replayd"; fi
      "$BIN/faultinj" mark load_start
      n=0; HOGS=""
      while [ $n -lt $HOG_N ]; do
        n=$((n + 1))
        "$BIN/loadgen" burn --prio $HOG_PRIO --seconds $HOG_S > "$LOGDIR/hog$n.log" 2>&1 & HOGS="$HOGS $!"; LOAD_PIDS="$LOAD_PIDS $!"
      done
      if [ "$CASE" = cpu_hog ] && command -v pidin >/dev/null; then sleep 2; echo "--- pidin during the hog"; pidin | grep -E "loadgen|safetyd|motiond|actuatord|riskd|telemetryd|drive_sim|sensor_replayd"; fi
      wait $HOGS; LOAD_PIDS=""
      "$BIN/faultinj" mark load_end; sleep ${HOG_POST:-4}
      alive="ESP-ALIVE"
      for p in telemetryd:$PT drive_sim:$PD actuatord:$PA safetyd:$PS riskd:$PR motiond:$PM sensor_replayd:$PX; do
        if kill -0 ${p#*:} 2>/dev/null; then alive="$alive ${p%:*}=1"; else alive="$alive ${p%:*}=0"; fi
      done
      echo "$alive"; "$BIN/faultinj" mark before_teardown;;
    guest_stop) sleep 5; "$BIN/faultinj" mark before_guest_stop; echo "@@ESP-STOP-NOW"; sleep 8; "$BIN/faultinj" mark after_guest_stop;;
  esac
fi
if [ "$LOAD" != 0 ]; then   # count the burners still running at the end of the case, then stop them
  n=0; for p in $LOAD_PIDS; do kill -0 $p 2>/dev/null && n=$((n + 1)); done
  echo "ESP-LOAD alive_at_end=$n of=$LOAD"
  stop_load
fi
kill $PM $PS 2>/dev/null; sleep 1
kill $PD $PA 2>/dev/null; sleep 1
for p in $PX $PM $PR $PS $PA $PD $PT; do kill -9 $p 2>/dev/null; done
sleep 1
for f in actuatord drive_sim safetyd riskd motiond sensor; do echo "--- $f"; cat "$LOGDIR/$f.log" 2>/dev/null; done
i=0; while [ $i -lt "$LOAD" ]; do i=$((i + 1)); echo "--- load$i"; cat "$LOGDIR/load$i.log" 2>/dev/null; done
i=0; while [ $i -lt $HOG_N ]; do i=$((i + 1)); echo "--- hog$i"; cat "$LOGDIR/hog$i.log" 2>/dev/null; done
echo "--- telemetry ($(wc -l < "$LOGDIR/telemetry.jsonl") events)"; cat "$LOGDIR/telemetryd.log"
echo "@@STACKLOG-END rc=0"
echo "@@TELEMETRY-BEGIN"
cat "$LOGDIR/telemetry.jsonl"
echo "@@TELEMETRY-END lines=$(wc -l < "$LOGDIR/telemetry.jsonl") bytes=$(wc -c < "$LOGDIR/telemetry.jsonl")"
echo "@@EDGERT-CAPTURE-END name=$NAME"
