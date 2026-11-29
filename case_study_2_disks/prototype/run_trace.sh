#!/bin/bash
# One measurement: run one arrival trace under one policy, with idle periods before and after.
# usage: run_trace.sh LABEL TRACE.csv POLICY PROFILES.json [extra dispatch.py arguments...]
# Result: $CS2_RESULTS/runs/LABEL. All data volumes are spun up at the start.
# IDLE sec (default 30) of idle time is recorded before and after.
# PERFMONGER=1 (default) records CPU utilization and IOPS with perfmonger (-i 0.5 --no-interval-backoff) next to
# sampler.py, for the devices in prototype/pm_devs.sh; the record is $out/perfmonger.pgr.gz. PERFMONGER=0 turns it off.
set -u
. "$(dirname "$0")/../config.sh"
label=$1; trace=$2; pol=$3; prof=$4; shift 4
IDLE=${IDLE:-30}
out=$CS2_RESULTS/runs/$label
[ -e "$out" ] && { echo "$out exists" >&2; exit 1; }
[ "${PERFMONGER:-1}" = 1 ] && ! command -v "$CS2_PERFMONGER" > /dev/null && { echo "perfmonger not found" >&2; exit 4; }
# Do not start unless all virtual drives are Optimal.
bad=$(sudo -n "$CS2_PERCCLI" /c0/vall show < /dev/null | grep -E "^[0-9]+/[0-9]+ " | grep -v " Optl " || true)
[ -n "$bad" ] && { echo "VD not optimal, abort: $bad" >&2; exit 2; }
mkdir -p "$out"
cd "$CS2_HOME"
cp "$trace" "$out/trace.csv"; cp "$prof" "$out/profiles.json"
ev() { printf '%s %s\n' "$(date +%s.%N)" "$*" >> "$out/events.log"; echo "$(date +%T) $*"; }
PM=$CS2_PERFMONGER
PM_PID=""
pm_start() {
  [ "${PERFMONGER:-1}" = 1 ] || { ev "perfmonger off"; return; }
  local devs
  devs=$(bash prototype/pm_devs.sh)
  taskset -c 55 "$PM" record -i 0.5 --no-interval-backoff -d "$devs" -l "$out/perfmonger.pgr.gz" < /dev/null \
    > "$out/perfmonger.err" 2>&1 &
  PM_PID=$!
  ev "perfmonger start pid=$PM_PID ver=$("$PM" --version | awk '{print $NF}') interval=0.5 no_interval_backoff=1 devs=$devs"
}
pm_stop() {   # stop with SIGINT and wait for it to close the record
  [ -n "$PM_PID" ] || return 0
  kill -INT "$PM_PID" 2> /dev/null; wait "$PM_PID"; local rc=$?; PM_PID=""
  [ "${1:-}" = quiet ] && return 0
  ev "perfmonger exit rc=$rc size=$(stat -c %s "$out/perfmonger.pgr.gz" 2> /dev/null || echo 0)"
}
DATA_DIDS=$(awk -F'\t' 'NR > 1 {print $5}' "$CS2_VOLUMES" | tr '\n' ' ')
# Spin-up wait: the controller wakes disks in groups of 13; 40 sec for up to 2 groups, +15 sec per extra group.
# Override with WAKE_WAIT.
NDATA=$(wc -w <<< "$DATA_DIDS"); NGRP=$(( (NDATA + 12) / 13 ))
WAKE_WAIT=${WAKE_WAIT:-$(( NGRP <= 2 ? 40 : 40 + 15 * (NGRP - 2) ))}
ev "run_trace start label=$label policy=$pol trace=$trace args=$* data_dids=[$DATA_DIDS] wake_wait=$WAKE_WAIT cs2_vols=${CS2_VOLS:-} cs2_layout=${CS2_LAYOUT:-}"
bash hdd/hddctl.sh start $DATA_DIDS
sleep "$WAKE_WAIT"
sudo -n bash sys/sysprep.sh start "$out/sysprep.state" < /dev/null
sudo -n taskset -c 55 python3 -I prototype/sampler.py "$out/sampler.csv" < /dev/null > "$out/sampler.err" 2>&1 &
pm_start
sleep 2
cleanup() {
  pm_stop quiet   # only still running if the run ended early
  # kill the python PID written by sampler.py (a signal to the sudo process does not reach the child)
  [ -s "$out/sampler.csv.pid" ] && sudo -n kill "$(cat "$out/sampler.csv.pid")" < /dev/null
  sudo -n bash sys/sysprep.sh stop "$out/sysprep.state" < /dev/null
  bash hdd/hddctl.sh start $DATA_DIDS
}
trap cleanup EXIT
sleep "$IDLE"
ev "idle_pre end"
cg_events() { ev "cg_events $1 $(tr '\n' ' ' < $CS2_CGROUP/memory.events 2> /dev/null)"; }   # OOM counters
cg_events before
"$CS2_PYTHON" -I prototype/dispatch.py "$out" --trace "$out/trace.csv" --policy "$pol" --profiles "$out/profiles.json" "$@" \
  > "$out/dispatch.log" 2>&1
ev "dispatch exit rc=$?"
cg_events after
sleep "$IDLE"
pm_stop
ev "run_trace end"
