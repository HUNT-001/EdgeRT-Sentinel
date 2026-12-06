#!/usr/bin/env bash
# Stop or restore the QNX login console on the Raspberry Pi's /dev/ser1 (mini UART, GPIO14/15), so that the port can carry the
# external-deadman link. Nothing on the Pi is edited: the console is the SLM component "console" of the read-only boot image, and
# stopping it lasts until the next reboot (which brings the console back by itself).
#   bash scripts/pi_ser1_console.sh status|disable|enable        PI_HOST (default edgert-pi)
H=${PI_HOST:-edgert-pi}
slm() { ssh -o BatchMode=yes "$H" "printf '%s\nquit\n' '$1' | sudo slmctl -n /dev/slm-init 2>&1"; }
holders() { ssh -o BatchMode=yes "$H" 'sudo pidin fd 2>/dev/null | awk "/^ *[0-9]+ +[a-zA-Z\/<]/ && !/^\t/ {h=\$0} /\/dev\/ser1/ {print h}" | sort | uniq -c'; }
case "$1" in
  disable) slm "stop console"; sleep 15 ;;
  enable)  slm "start console"; sleep 5 ;;
  status) ;;
  *) echo "usage: $0 status|disable|enable"; exit 2 ;;
esac
echo "console component inactive?  $(ssh -o BatchMode=yes "$H" 'sudo slmctl -n /dev/slm-init inactive 2>&1' | grep -c '^console')   (1 = stopped)"
echo "holders of /dev/ser1:"; holders
