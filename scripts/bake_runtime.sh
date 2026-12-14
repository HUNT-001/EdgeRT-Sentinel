#!/usr/bin/env bash
# Put the runtime binaries and scenario CSVs into the QEMU image (sshd is not usable, so we bake).
# Run in the Ubuntu VM after scripts/build_qnx.sh. Rebuilds the image; then boot with run_qemu.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMG="${IMG:-${EDGERT_VM_DIR:-$HOME/edgert-qnxvm}}"   # the same directory qnx_autorun and run_qemu.sh boot
BIN="$ROOT/qnx/build/qnx-x86_64"
QNX_SDP="${QNX_SDP:-$HOME/qnx800}"

BINS="rt_probe link_probe riskd ipc_test actuatord safetyd motiond sensor_replayd telemetryd opctl latch_test faultinj drive_sim loadgen kstop"
for b in $BINS; do [[ -f "$BIN/$b" ]] || { echo "error: $BIN/$b missing; run scripts/build_qnx.sh"; exit 2; }; done
mkdir -p "$IMG"   # first run: mkqnximage --build below creates the image in it
[[ -n "${QNX_TARGET:-}" ]] || source "$QNX_SDP/qnxsdp-env.sh" >/dev/null

STAGE="$IMG/edgert_stage"; rm -rf "$STAGE"; mkdir -p "$STAGE"
for s in "$ROOT"/scenarios/*.yaml; do
  python3 -m edgert.cli scenario expand "$s" --format csv --out "$STAGE/$(basename "$s" .yaml).csv" >/dev/null
done

SNIP="$IMG/local/snippets/data_files.custom"; mkdir -p "$(dirname "$SNIP")"
{
  for b in $BINS; do echo "[uid=0 gid=0 perms=755] home/root/$b=$BIN/$b"; done
  echo "[uid=0 gid=0 perms=755] home/root/stack_run.sh=$ROOT/scripts/stack_run.sh"
  echo "[uid=0 gid=0 perms=755] home/root/qnx_capture.sh=$ROOT/scripts/qnx_capture.sh"
  echo "[uid=0 gid=0 perms=755] home/root/qnx_faultcase.sh=$ROOT/scripts/qnx_faultcase.sh"
  echo "[uid=0 gid=0 perms=755] home/root/qnx_resetcase.sh=$ROOT/scripts/qnx_resetcase.sh"
  echo "[uid=0 gid=0 perms=755] home/root/qnx_latchcase.sh=$ROOT/scripts/qnx_latchcase.sh"
  echo "[uid=0 gid=0 perms=755] home/root/qnx_combo.sh=$ROOT/scripts/qnx_combo.sh"
  echo "[uid=0 gid=0 perms=755] home/root/qnx_repro.sh=$ROOT/scripts/qnx_repro.sh"
  echo "[uid=0 gid=0 perms=755] home/root/qnx_esp32case.sh=$ROOT/scripts/qnx_esp32case.sh"
  echo "[uid=0 gid=0 perms=755] home/root/qnx_demo.sh=$ROOT/scripts/qnx_demo.sh"
  for c in "$STAGE"/*.csv; do echo "[uid=0 gid=0 perms=644] home/root/$(basename "$c")=$c"; done
} > "$SNIP"
echo "snippet:"; cat "$SNIP"

cd "$IMG"
mkqnximage --type=qemu --arch=x86_64 --build
echo
echo "Image rebuilt. Boot: scripts/run_qemu.sh  then on the QNX console:  cd /data/home/root  (or ~)"
