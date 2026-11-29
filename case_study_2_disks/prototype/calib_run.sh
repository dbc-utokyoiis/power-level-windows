#!/bin/bash
# Calibration set: run calib.py for each configuration while sampler.py records.
# usage: calib_run.sh OUTDIR "CONFIG..." QUERIES [REPS=1]
#   e.g. calib_run.sh $CS2_RESULTS/calib "L S0" 1-22 1
# Spins up the data volumes, quiets the machine (sys/sysprep.sh), runs calib.py per configuration, then restores the machine.
set -u
. "$(dirname "$0")/../config.sh"
out=$1; cfgs=$2; qs=$3; reps=${4:-1}
mkdir -p "$out"
cd "$CS2_HOME"
ev() { printf '%s %s\n' "$(date +%s.%N)" "$*" >> "$out/events.log"; echo "$(date +%T) $*"; }
DATA_DIDS=$(awk -F'\t' 'NR > 1 {print $5}' "$CS2_VOLUMES" | tr '\n' ' ')
# Spin-up wait: the controller wakes disks in groups of 13; 40 sec for up to 2 groups, +15 sec per extra group.
# Override with WAKE_WAIT.
NDATA=$(wc -w <<< "$DATA_DIDS"); NGRP=$(( (NDATA + 12) / 13 ))
WAKE_WAIT=${WAKE_WAIT:-$(( NGRP <= 2 ? 40 : 40 + 15 * (NGRP - 2) ))}
ev "calib_run start cfgs=[$cfgs] queries=$qs reps=$reps data_dids=[$DATA_DIDS] wake_wait=$WAKE_WAIT cs2_vols=${CS2_VOLS:-} cs2_layout=${CS2_LAYOUT:-}"
bash hdd/hddctl.sh start $DATA_DIDS
sleep "$WAKE_WAIT"
sudo -n bash sys/sysprep.sh start "$out/sysprep.state" < /dev/null
trap 'sudo -n bash sys/sysprep.sh stop "$out/sysprep.state" < /dev/null; [ -s "$out/sampler.csv.pid" ] && sudo -n kill "$(cat "$out/sampler.csv.pid")" < /dev/null' EXIT
sudo -n taskset -c 55 python3 -I prototype/sampler.py "$out/sampler.csv" < /dev/null > "$out/sampler.err" 2>&1 &
sleep 10
for c in $cfgs; do
  ev "config $c begin"
  "$CS2_PYTHON" -I prototype/calib.py "$out" --queries "$qs" --config "$c" --reps "$reps"
  ev "config $c end"
done
sleep 10
ev "calib_run end"
