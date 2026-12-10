#!/bin/sh
# Latch and release checks with latch_test, no sensor input: (1) real actuatord + safetyd, (2) actuatord alone refuses a release,
# (3) a fake actuatord makes safetyd reject the operator reset unless the release is acknowledged.
#   sh ./qnx_latchcase.sh        Env: BIN (default .)  LOGDIR (default /dev/shmem/edgert on QNX, /tmp/edgert_latch on Linux)
BIN=${BIN:-.}
[ -x "$BIN/latch_test" ] && [ -x "$BIN/actuatord" ] && [ -x "$BIN/safetyd" ] || { echo "missing binaries"; exit 2; }
if [ "$(uname -s)" = "QNX" ]; then LOGDIR=${LOGDIR:-/dev/shmem/edgert}; PA_P="--prio 61"; PS_P="--prio 60"; else LOGDIR=${LOGDIR:-/tmp/edgert_latch}; fi
mkdir -p "$LOGDIR"
echo "@@EDGERT-CAPTURE-BEGIN name=latch run=$(date +%Y%m%d-%H%M%S 2>/dev/null)"
echo "@@INFO uname=$(uname -a)"
show() { for f in "$@"; do echo "--- $f"; cat "$LOGDIR/latch_$f.log"; done; }
end_procs() { kill "$@" 2>/dev/null; sleep 1; }

echo "== 1: real actuatord and safetyd"
"$BIN/actuatord" $PA_P > "$LOGDIR/latch_actuatord.log" 2>&1 & PA=$!
"$BIN/safetyd" $PS_P --grace-ms 4000 > "$LOGDIR/latch_safetyd.log" 2>&1 & PS=$!
sleep 1
"$BIN/latch_test"; echo "latch_test rc=$?"
end_procs $PS $PA; show actuatord safetyd

echo "== 2: actuatord alone, release without supervisor pulses"
"$BIN/actuatord" $PA_P > "$LOGDIR/latch_actuatord.log" 2>&1 & PA=$!
sleep 1
"$BIN/latch_test" --refused; echo "latch_test --refused rc=$?"
end_procs $PA; show actuatord

echo "== 3: fake actuatord, safetyd must count only a matching acknowledgement"
"$BIN/latch_test" --fake-actuatord > "$LOGDIR/latch_fake.log" 2>&1 & PF=$!
sleep 1
"$BIN/safetyd" $PS_P --grace-ms 4000 > "$LOGDIR/latch_safetyd.log" 2>&1 & PS=$!
wait $PF; echo "latch_test --fake-actuatord rc=$?"
end_procs $PS; show fake safetyd
echo "@@EDGERT-CAPTURE-END name=latch"
