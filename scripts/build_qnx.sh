#!/usr/bin/env bash
# Build the QNX 8.0 binaries (x86_64 by default). Run inside the Ubuntu VM.
set -euo pipefail

QNX_SDP="${QNX_SDP:-$HOME/qnx800}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if [[ -z "${QNX_TARGET:-}" ]]; then
  [[ -f "$QNX_SDP/qnxsdp-env.sh" ]] || { echo "error: $QNX_SDP/qnxsdp-env.sh not found (set QNX_SDP)"; exit 2; }
  # shellcheck disable=SC1091
  source "$QNX_SDP/qnxsdp-env.sh" >/dev/null
fi
command -v q++ >/dev/null || { echo "error: q++ not on PATH after sourcing SDP env"; exit 2; }

ARCH="${ARCH:-x86_64}"   # ARCH=aarch64le cross-builds for a Raspberry Pi into qnx/build/qnx-aarch64le
make -C "$ROOT/qnx/gate1" ARCH="$ARCH"
make -C "$ROOT/qnx/runtime" ARCH="$ARCH"
case "$ARCH" in aarch64le) V=gcc_ntoaarch64le;; *) V=gcc_ntox86_64;; esac
qcc -V"$V" -O2 -Wall -Wextra -o "$ROOT/qnx/build/qnx-$ARCH/kstop" "$ROOT/qnx/repro/kstop.c"   # kernel-shutdown reproduction; uses no EdgeRT code
file "$ROOT"/qnx/build/qnx-"$ARCH"/* 2>/dev/null || ls -l "$ROOT"/qnx/build/qnx-"$ARCH"/
