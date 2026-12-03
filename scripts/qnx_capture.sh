#!/bin/sh
# Run one scenario through the full stack on the QNX target and print everything needed as evidence between markers.
# Run on the QNX console (POSIX sh). The console output is saved on the host and imported with scripts/import_qnx_capture.py.
#   sh ./qnx_capture.sh NAME SCENARIO.csv [motiond args, e.g. --crash-after 40]
#   SOAK=1 sh ./qnx_capture.sh soak soak_10min.csv        # summary only: no telemetry dump (too large for a console)
# Env: RT (default 1)  LOGDIR (default /dev/shmem/edgert: RAM. Logging to the QEMU disk stalled the whole stack in 10-minute runs)
NAME=$1; CSV=$2
[ -n "$NAME" ] && [ -f "$CSV" ] || { echo "usage: qnx_capture.sh NAME SCENARIO.csv [motiond args]"; exit 2; }
shift 2
export RT=${RT:-1} LOGDIR=${LOGDIR:-/dev/shmem/edgert}
RUN=$(date +%Y%m%d-%H%M%S 2>/dev/null)
echo "@@EDGERT-CAPTURE-BEGIN name=$NAME run=$RUN"
echo "@@INFO uname=$(uname -a)"
echo "@@INFO target_clock=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null) (guest clock, not verified)"
echo "@@INFO scenario=$CSV rt=$RT soak=${SOAK:-0} motiond_args=$* rearm=${REARM:-1}"
echo "@@STACKLOG-BEGIN"
sh ./stack_run.sh . "$CSV" "$@" 2>&1
RC=$?
echo "@@STACKLOG-END rc=$RC"
if [ -n "$SOAK" ]; then
  echo "@@SUMMARY telemetry_lines=$(wc -l < "$LOGDIR/telemetry.jsonl") telemetry_bytes=$(wc -c < "$LOGDIR/telemetry.jsonl")"
else
  echo "@@TELEMETRY-BEGIN"
  cat "$LOGDIR/telemetry.jsonl"
  echo "@@TELEMETRY-END lines=$(wc -l < "$LOGDIR/telemetry.jsonl") bytes=$(wc -c < "$LOGDIR/telemetry.jsonl")"
fi
echo "@@EDGERT-CAPTURE-END name=$NAME"
