#!/usr/bin/env bash
# External-deadman runs with the board wired to the Raspberry Pi mini UART (/dev/ser1, GPIO14/15).   bash scripts/pi_esp32_runs.sh [--deploy] [--repeat N] esp32:CASE...
# Cases: healthy freeze_actuatord kill_drive stack_stop (stack_stop = SIGSTOP of the whole stack for 8 s; the Pi has no hypervisor pause).
# Does, in order: (1) stops the QNX console on /dev/ser1 (scripts/pi_ser1_console.sh disable; do it again after every Pi reboot) and refuses to go on
# if anything but the serial driver still holds the port; (2) starts ONE host reader on the board USB-UART (BOARD_DEV, default /dev/ttyACM0) that
# stays open for the whole set; (3) runs the jobs; (4) stops the reader. Press BOOT once per run when the LED blinks blue.
#   READER_PY  python with pyserial (default the PlatformIO venv)   BOARD_DEV  host device of the board USB-UART   PI_HOST / PI_IP as for pi_run.sh   READER_LOG  host reader output (default ~/esp32_host_reader_<time>.txt)
cd "$(dirname "$0")/.." || exit 2
source .venv/bin/activate
H=${PI_HOST:-edgert-pi}; BOARD_DEV=${BOARD_DEV:-/dev/ttyACM0}; READER_LOG=${READER_LOG:-$HOME/esp32_host_reader_$(date +%Y%m%d-%H%M%S).txt}
[ -r "$BOARD_DEV" ] && [ -w "$BOARD_DEV" ] || { echo "board USB-UART $BOARD_DEV not usable (attached? no monitor open?)"; exit 2; }
bash scripts/pi_ser1_console.sh disable || exit 2
holders=$(ssh -o BatchMode=yes "$H" 'sudo pidin fd 2>/dev/null | awk "/^ *[0-9]+ +[a-zA-Z\/<]/ && !/^\t/ {h=\$0} /\/dev\/ser1/ {print h}" | grep -vc "devc-serminiuart"; true')
[ "${holders:-1}" = 0 ] || { echo "something besides devc-serminiuart still holds /dev/ser1"; exit 2; }
${READER_PY:-$HOME/.edgert-pio/bin/python} scripts/esp32_host_reader.py "$BOARD_DEV" "$READER_LOG" & RP=$!
trap 'kill $RP 2>/dev/null; wait $RP 2>/dev/null; echo "host reader log: $READER_LOG"' EXIT
sleep 4; kill -0 $RP 2>/dev/null || { echo "host reader did not start"; exit 2; }
ESP_TARGET=pi4 bash scripts/pi_run.sh --esp32 /dev/ser1 "$@"
