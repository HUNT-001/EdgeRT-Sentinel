#!/usr/bin/env bash
# Run qnx_autorun.py jobs on the Raspberry Pi over SSH.   bash scripts/pi_run.sh [--deploy] JOB...
#   PI_HOST  ssh destination (default edgert-pi, an entry in ~/.ssh/config that carries the user, Ciphers and MACs)
#   PI_IP    use this address instead of the one in that entry (the hotspot can hand out a new one)
#   PI_DIR   directory on the Pi (default /data/home/qnxuser/edgert)
# Key login only. Build first: ARCH=aarch64le bash scripts/build_qnx.sh
cd "$(dirname "$0")/.." || exit 2
[ -f .venv/bin/activate ] && source .venv/bin/activate
exec python3 scripts/qnx_autorun.py --ssh "${PI_HOST:-edgert-pi}" ${PI_IP:+--ssh-opt "HostName=$PI_IP"} --ssh-dir "${PI_DIR:-/data/home/qnxuser/edgert}" \
  --ssh-arch aarch64le --target-label pi4 --target-desc "Raspberry Pi 4 (4 GB), measured over Wi-Fi SSH" "$@"
