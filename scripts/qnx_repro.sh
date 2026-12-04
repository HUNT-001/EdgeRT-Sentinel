#!/bin/sh
# One kernel-shutdown reproduction attempt (qnx/repro/kstop.c, no EdgeRT code), between capture markers.
#   sh ./qnx_repro.sh VARIANT CYCLE ITERATIONS [spawn]
NAME="repro_$1_$2${4:+_$4}"
echo "@@EDGERT-CAPTURE-BEGIN name=$NAME run=$(date +%Y%m%d-%H%M%S 2>/dev/null)"
echo "@@INFO uname=$(uname -a)"
./kstop "$1" "$2" "$3" 2 $4
echo "kstop rc=$?"
echo "@@EDGERT-CAPTURE-END name=$NAME"
