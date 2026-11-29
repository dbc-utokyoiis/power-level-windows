#!/bin/bash
# Run the lines of a plan file in order, with health checks before and after each run.
# usage: run_plan.sh PLAN_FILE
#   One line = one run: "kind label args...". kind is trace (run_trace.sh LABEL TRACE POLICY PROFILES args...) or
#   owner ([OWNER_MODE=...] run_owner.sh LABEL TRACE_A TRACE_B args...). Lines starting with # and empty lines are skipped.
#   e.g. trace s1g60_x28e1_L_s1 prototype/traces/s1_g60_n30_seed1_x28.csv L prototype/profiles.json --mpl 2
#        owner s1g60_x28e2_comb_s1 OWNER_MODE=comb prototype/traces/..._A.csv prototype/traces/..._B.csv --policy Dd ...
# Before and after each run, hdd/health.sh checks VD, PD and md state, Media Error Count, controller events of class > 0
# and dmesg, and UNSAFE_READ is counted. On NG, $CS2_RESULTS/STOP_BATCH is created and the remaining runs are not started
# (the disks are left spinning). The batch also stops if STOP_BATCH exists or NO_START_AFTER (epoch sec) has passed.
#   The plan file is re-read for every run, so later lines can be added or removed while it runs
#   (finished runs are skipped by their marks in the results).
# Before each run, wait up to QUIET_MAX sec (default 900) while systemd maintenance services (apt-daily etc.) are active
# (read-only: systemctl is-active); the waited time and service names are written to batch_x28.log.
set -u
. "$(dirname "$0")/../config.sh"
cd "$CS2_HOME"
plan=$1
R=$CS2_RESULTS
H=$R/health_x28
mkdir -p "$H"
NO_START_AFTER=${NO_START_AFTER:-9999999999}
IDLE=${IDLE:-60}
log() { echo "$(date +%T) $*" | tee -a "$R/batch_x28.log"; }
QUIET_MAX=${QUIET_MAX:-900}
SVCS="apt-daily.service apt-daily-upgrade.service plocate-updatedb.service fwupd-refresh.service man-db.service
motd-news.service update-notifier-download.service update-notifier-motd.service systemd-tmpfiles-clean.service
dpkg-db-backup.service logrotate.service fstrim.service e2scrub_all.service"
busy_svcs() { local s; for s in $SVCS; do case $(systemctl is-active "$s" 2> /dev/null) in
  active|activating|deactivating|reloading) printf '%s ' "$s" ;; esac; done; }
quiet_wait() {   # wait for maintenance services to finish (at most QUIET_MAX sec); log the wait
  local t0 b first=""; t0=$(date +%s)
  while b=$(busy_svcs); [ -n "$b" ]; do
    [ -n "$first" ] || { first=$b; log "quiet_wait: busy [$b] before $1"; }
    [ $(( $(date +%s) - t0 )) -lt "$QUIET_MAX" ] || { log "quiet_wait: still busy [$b] after ${QUIET_MAX}s; starting $1 anyway"; return; }
    sleep 5
  done
  [ -z "$first" ] || log "quiet_wait: waited $(( $(date +%s) - t0 ))s for [$first] before $1"
}
log "batch start plan=$plan no_start_after=$(date -d @"$NO_START_AFTER" +%T) idle=$IDLE"
while :; do
  line=$(grep -vE '^\s*(#|$)' "$plan" | while read -r k l rest; do
           [ -e "$R/runs/$l" ] || [ -e "$H/$l.done" ] || { echo "$k $l $rest"; break; }; done)
  [ -n "$line" ] || { log "plan finished"; break; }
  read -r kind label rest <<< "$line"
  [ -e "$R/STOP_BATCH" ] && { log "STOP_BATCH present; not starting $label"; break; }
  [ "$(date +%s)" -le "$NO_START_AFTER" ] || { log "past no-start time; not starting $label"; break; }
  quiet_wait "$label"
  ERRS=1 bash hdd/health.sh snap "$H/$label.pre" > /dev/null
  pre=$(ERRS=1 bash hdd/health.sh check "$H/$label.pre" "$H/$label.pre2" 2>&1 | tr '\n' ' ')
  if ! grep -q "health ok" <<< "$pre"; then log "pre-check NG for $label: $pre"; touch "$R/STOP_BATCH"; break; fi
  log "start $kind $label $rest"
  if [ "$kind" = trace ]; then
    # shellcheck disable=SC2086
    IDLE=$IDLE bash prototype/run_trace.sh "$label" $rest > "$H/$label.out" 2>&1
  elif [ "$kind" = owner ]; then
    mode=""; set -- $rest
    if [[ "${1:-}" == OWNER_MODE=* ]]; then mode=${1#OWNER_MODE=}; shift; fi
    OWNER_MODE=$mode IDLE=$IDLE bash prototype/run_owner.sh "$label" "$@" > "$H/$label.out" 2>&1
  else
    log "unknown kind $kind"; touch "$H/$label.done"; continue
  fi
  rc=$?
  touch "$H/$label.done"
  sleep 20
  post=$(ERRS=1 bash hdd/health.sh check "$H/$label.pre" "$H/$label.post" 2>&1 | tr '\n' ' ')
  unsafe=$(cat "$R/runs/$label"/events.log "$R/runs/$label"/*/events.log "$R/runs/$label"/owner.log 2>/dev/null | grep -c UNSAFE_READ)
  lowers=$(grep -c " lower " "$R/runs/$label/owner.log" 2>/dev/null || true)
  log "end $label rc=$rc unsafe=$unsafe lowers=${lowers:--} health: $post"
  if [ "$unsafe" != 0 ] || ! grep -q "health ok" <<< "$post"; then
    log "STOP: $label unsafe=$unsafe or health NG"; touch "$R/STOP_BATCH"; break
  fi
done
log "batch end"
