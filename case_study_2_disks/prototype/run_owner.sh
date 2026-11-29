#!/bin/bash
# One measurement with the window adapter (owner.py) as a separate process and one or two dispatchers.
# usage: run_owner.sh LABEL TRACE_A [TRACE_B|-] [extra dispatch.py arguments...]
#   The dispatchers A (and B) issue no power commands; they send power-level windows to owner.py (dispatch.py --owner).
#   Result: $CS2_RESULTS/runs/LABEL/{events.log, owner.log, sampler.csv, A/, B/}.
#   Merge with merge_owner_run.py (LABEL/merged) before analysis.
# Environment:
#   IDLE=30            idle time before and after [sec]
#   OWNER_FAKE=1       the owner does not touch the disks (dry run)
#   OWNER_MODE=comb|uncomb  how the owner combines tenants (default comb; see owner.py)
#   KILL_AFTER=sec     fail-safe test: once KILL_AFTER sec have passed from the arrival base and the owner has stopped
#                      some volume, SIGKILL dispatcher A; then record POST_KILL sec (default 60) and finish
#   PERFMONGER=1|0     perfmonger recording (default 1; same as run_trace.sh)
set -u
. "$(dirname "$0")/../config.sh"
label=$1; tra=$2; trb=$3; shift 3
IDLE=${IDLE:-30}
POST_KILL=${POST_KILL:-60}
SOCK=/tmp/cs2owner.sock     # Unix socket paths are limited to 108 bytes
out=$CS2_RESULTS/runs/$label
[ -e "$out" ] && { echo "$out exists" >&2; exit 1; }
[ "${PERFMONGER:-1}" = 1 ] && ! command -v "$CS2_PERFMONGER" > /dev/null && { echo "perfmonger not found" >&2; exit 4; }
bad=$(sudo -n "$CS2_PERCCLI" /c0/vall show < /dev/null | grep -E "^[0-9]+/[0-9]+ " | grep -v " Optl " || true)
[ -n "$bad" ] && { echo "VD not optimal, abort: $bad" >&2; exit 2; }
mkdir -p "$out/A"
cd "$CS2_HOME"
P=prototype/profiles.json
cp "$tra" "$out/traceA.csv"; cp "$P" "$out/profiles.json"
if [ "$trb" != "-" ]; then mkdir -p "$out/B"; cp "$trb" "$out/traceB.csv"; fi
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
ev "run_owner start label=$label traceA=$tra traceB=$trb args=$* fake=${OWNER_FAKE:-0} mode=${OWNER_MODE:-comb} kill_after=${KILL_AFTER:-} data_dids=[$DATA_DIDS] wake_wait=$WAKE_WAIT cs2_vols=${CS2_VOLS:-} cs2_layout=${CS2_LAYOUT:-}"
bash hdd/hddctl.sh start $DATA_DIDS
sleep "$WAKE_WAIT"
sudo -n bash sys/sysprep.sh start "$out/sysprep.state" < /dev/null
sudo -n taskset -c 55 python3 -I prototype/sampler.py "$out/sampler.csv" < /dev/null > "$out/sampler.err" 2>&1 &
pm_start
sleep 2
fake=""; [ "${OWNER_FAKE:-0}" = 1 ] && fake="--fake"
taskset -c 54 "$CS2_PYTHON" -I prototype/owner.py $SOCK "$out/owner.log" --lam 35 --margin 5 $fake \
  --mode "${OWNER_MODE:-comb}" > "$out/owner.err" 2>&1 &
OWNER_PID=$!
cleanup() {
  pm_stop quiet   # only still running if the run ended early
  # stop leftover workers in the cgroup (they can outlive a SIGKILLed dispatcher)
  if [ -s $CS2_CGROUP/cgroup.procs ]; then
    sudo -n sh -c 'for p in $(cat '"$CS2_CGROUP"'/cgroup.procs); do kill $p; done' < /dev/null
  fi
  kill -TERM $OWNER_PID 2> /dev/null && wait $OWNER_PID   # the owner spins up all volumes before exiting
  [ -s "$out/sampler.csv.pid" ] && sudo -n kill "$(cat "$out/sampler.csv.pid")" < /dev/null
  sudo -n bash sys/sysprep.sh stop "$out/sysprep.state" < /dev/null
  bash hdd/hddctl.sh start $DATA_DIDS
}
trap cleanup EXIT
sleep 2
[ -S $SOCK ] || { ev "owner did not start"; exit 3; }
sleep "$IDLE"
ev "idle_pre end"
TB=$(python3 -c 'import time; print(f"{time.time() + 5:.3f}")')
"$CS2_PYTHON" -I prototype/dispatch.py "$out/A" --trace "$out/traceA.csv" --profiles "$out/profiles.json" \
  --owner $SOCK --client A --t-base "$TB" "$@" > "$out/A/dispatch.log" 2>&1 &
PA=$!
PB=""
if [ "$trb" != "-" ]; then
  "$CS2_PYTHON" -I prototype/dispatch.py "$out/B" --trace "$out/traceB.csv" --profiles "$out/profiles.json" \
    --owner $SOCK --client B --t-base "$TB" "$@" > "$out/B/dispatch.log" 2>&1 &
  PB=$!
fi
ev "dispatchers started t_base=$TB pidA=$PA pidB=$PB"
if [ -n "${KILL_AFTER:-}" ]; then
  while kill -0 $PA 2> /dev/null; do
    now=$(date +%s)
    if [ "$now" -ge "$(python3 -c "print(int($TB + $KILL_AFTER))")" ] && grep -q " vol_stop_end " "$out/owner.log"; then
      ev "kill_dispatcher_A pid=$(cat "$out/A/dispatch.pid")"
      kill -9 "$(cat "$out/A/dispatch.pid")"
      break
    fi
    sleep 1
  done
  sleep "$POST_KILL"
  ev "post_kill end"
else
  wait $PA; ev "dispatcher A exit rc=$?"
  if [ -n "$PB" ]; then wait $PB; ev "dispatcher B exit rc=$?"; fi
fi
sleep "$IDLE"
pm_stop
ev "run_owner end"
