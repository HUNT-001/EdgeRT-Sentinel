#!/usr/bin/env bash
# External-deadman runs with the board wired to the Raspberry Pi mini UART (/dev/ser1, GPIO14/15).   bash scripts/pi_esp32_runs.sh [--load N] [--deploy] [--repeat N] esp32:CASE...
# Cases: healthy freeze_actuatord kill_drive stack_stop (stack_stop = SIGSTOP of the whole stack for 8 s; the Pi has no hypervisor pause).
# Does, in order: (1) stops the QNX console on /dev/ser1 (scripts/pi_ser1_console.sh disable; do it again after every Pi reboot) and refuses to go on
# if anything but the serial driver still holds the port; (2) starts ONE host reader on the board USB-UART (BOARD_DEV, default /dev/ttyACM0) that
# stays open for the whole set; (3) runs the jobs; (4) stops the reader. Press BOOT once per run when the LED blinks blue.
# --load N (first argument): N CPU burners (loadgen burn, SCHED_FIFO priority ESP_LOAD_PRIO, default 5) on the Pi during every run; the case
# script starts and stops them, and this script kills any left over on exit, also after a failure.
# Each run's results are saved under docs/results/esp32/ as soon as it finishes.
# esp32:load_equal / esp32:cpu_hog / esp32:cpu_hog_all / esp32:load_56 (busy loops at or above the stack's priority, see qnx_esp32case.sh): the board's result is read from the
# host reader; if the Pi stops answering the set ends at once, with no reconnect (power-cycle the Pi).
#   READER_PY  python with pyserial (default the PlatformIO venv)   BOARD_DEV  host device of the board USB-UART   PI_HOST / PI_IP as for pi_run.sh   READER_LOG  host reader output (default ~/esp32_host_reader_<time>.txt)
cd "$(dirname "$0")/.." || exit 2
source .venv/bin/activate
LOAD=0
if [ "$1" = --load ]; then
  case "$2" in ""|*[!0-9]*) echo "--load needs a number of processes"; exit 2;; esac
  LOAD=$2; shift 2; export ESP_LOAD=$LOAD ESP_LOAD_PRIO=${ESP_LOAD_PRIO:-5}
fi
H=${PI_HOST:-edgert-pi}; BOARD_DEV=${BOARD_DEV:-/dev/ttyACM0}; READER_LOG=${READER_LOG:-$HOME/esp32_host_reader_$(date +%Y%m%d-%H%M%S).txt}
[ -r "$BOARD_DEV" ] && [ -w "$BOARD_DEV" ] || { echo "board USB-UART $BOARD_DEV not usable (attached? no monitor open?)"; exit 2; }
bash scripts/pi_ser1_console.sh disable || exit 2
holders=$(ssh -o BatchMode=yes "$H" 'sudo pidin fd 2>/dev/null | awk "/^ *[0-9]+ +[a-zA-Z\/<]/ && !/^\t/ {h=\$0} /\/dev\/ser1/ {print h}" | grep -vc "devc-serminiuart"; true')
[ "${holders:-1}" = 0 ] || { echo "something besides devc-serminiuart still holds /dev/ser1"; exit 2; }
echo ">>> WAIT - do not press (opening the board's USB port, which resets the board)"
${READER_PY:-$HOME/.edgert-pio/bin/python} scripts/esp32_host_reader.py "$BOARD_DEV" "$READER_LOG" & RP=$!
stop_pi_load() {   # exit 1 from the remote test = a loadgen is still there; retried because the Wi-Fi may be down for a moment
  [ "$LOAD" = 0 ] && return 0
  for try in 1 2 3 4 5; do
    if ssh -o BatchMode=yes -o ConnectTimeout=10 ${PI_IP:+-o HostName=$PI_IP} "$H" 'slay -f -s SIGKILL loadgen >/dev/null 2>&1; sleep 1; ! pidin -F %N | grep -q loadgen'; then
      echo "no load process left on the Pi"; return 0
    fi
    sleep $((try * ${LOAD_STOP_WAIT_S:-5}))
  done
  echo "WARNING: could not confirm that loadgen is stopped on the Pi; run: ssh $H slay -f -s SIGKILL loadgen"
}
trap 'kill $RP 2>/dev/null; wait $RP 2>/dev/null; stop_pi_load; echo "host reader log: $READER_LOG"' EXIT
sleep 4; kill -0 $RP 2>/dev/null || { echo "host reader did not start"; exit 2; }
HOGOPTS=""
case " $* " in *" esp32:load_equal "*|*" esp32:cpu_hog "*|*" esp32:cpu_hog_all "*|*" esp32:load_56 "*) HOGOPTS="--reconnect-tries 1 --ssh-opt ServerAliveCountMax=12";; esac   # ssh may get no CPU for 10 s
ESP_TARGET=pi4 ESP_READER_LOG="$READER_LOG" bash scripts/pi_run.sh --esp32 /dev/ser1 $HOGOPTS "$@"
