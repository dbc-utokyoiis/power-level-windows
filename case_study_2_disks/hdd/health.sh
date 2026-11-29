#!/bin/bash
# Health check of the RAID controller and md arrays around a run. Read-only.
# usage: health.sh snap OUT.snap        write the current state (VD and PD states, error counts of data PDs, latest
#                                       controller event number, state and mount of the md arrays, time)
#        health.sh check BEFORE.snap OUT.snap   write the state to OUT and compare with BEFORE; print the reasons and rc=1 on NG
# NG: a VD is not Optl; a data PD is not Onln; an md is not active or not mounted; Media Error Count of a data PD grew;
#   a controller event after BEFORE has Class > 0; the kernel log after BEFORE has reset, timeout or I/O error of sd or
#   megaraid. Unexpected sense (Class 0, logged on every ACTIVE) is only counted. Other Error Count grows on every
#   Unexpected sense (ACTIVE returns 2/04/11), so growth is only reported.
# Data PDs and md arrays are taken from the volume table ($CS2_VOLUMES).
# Note: per-PD error counts come from "perccli /c0/eall/sall show all", which makes the controller send MODE SENSE to every
#   disk and retry about 10 sec per stopped disk. Read it only while all disks spin (only with ERRS=1; default off).
set -u
. "$(dirname "$0")/../config.sh"
P=$CS2_PERCCLI
ENC=$CS2_ENCLOSURE
MDS=$(awk -F'\t' 'NR > 1 {sub("/dev/", "", $2); print $2}' "$CS2_VOLUMES")
DATA_SLOTS=" $CS2_DATA_SLOTS "
S() { sudo -n "$@" < /dev/null; }
snap() {
  local out=$1
  {
    echo "time $(date +%s.%N)"
    S $P /c0/vall show | awk '/^[0-9]+\/[0-9]+ / {print "vd", $1, $3}'
    S $P /c0/eall/sall show | awk -v e="$ENC" '$1 ~ "^" e ":" {print "pd", $1, $3}'
    [ "${ERRS:-0}" = 1 ] && S $P /c0/eall/sall show all | awk -v e="$ENC" '
      $0 ~ "^Drive /c0/e" e "/s[0-9]+ State :" {s = $2; sub("/c0/e" e "/s", "", s)}
      /^Media Error Count/ {m[s] = $NF} /^Other Error Count/ {o[s] = $NF}
      END {for (k in m) print "err", k, m[k], o[k]}' | sort -k2,2n
    h=$(S $P /c0 show events type=latest=1 | awk '/^seqNum/ {print $2}'); echo "seq $((h))"
    for m in $MDS; do
      st=$(cat /sys/block/$m/md/array_state 2>/dev/null || echo missing)
      mnt=$(findmnt -no TARGET /dev/$m 2>/dev/null || true)
      echo "md $m $st ${mnt:-unmounted}"
    done
  } > "$out"
}
data_slot() { [[ "$DATA_SLOTS" == *" $1 "* ]]; }
case "${1:-}" in
  snap) snap "$2"; cat "$2" | grep -vE "^(vd|pd|err) " ;;
  check)
    before=$2; out=$3
    snap "$out"
    ng=0
    while read -r k a b; do [ "$b" = Optl ] || { echo "NG: VD $a is $b"; ng=1; }; done < <(grep "^vd " "$out")
    while read -r k a b; do s=${a#$ENC:}; data_slot "$s" || continue; [ "$b" = Onln ] || { echo "NG: PD $a is $b"; ng=1; }; done < <(grep "^pd " "$out")
    while read -r k a b c; do
      [ "$b" = clean ] || [ "$b" = active ] || [ "$b" = "read-auto" ] || { echo "NG: $a is $b"; ng=1; }
      [ "$c" != unmounted ] || { echo "NG: $a is not mounted"; ng=1; }
    done < <(grep "^md " "$out")
    while read -r k s m o; do
      data_slot "$s" || continue
      read -r m0 o0 < <(awk -v s="$s" '$1 == "err" && $2 == s {print $3, $4}' "$before")
      [ -n "${m0:-}" ] || continue
      [ "$m0" = "$m" ] || { echo "NG: $ENC:$s Media Error Count grew ($m0 -> $m)"; ng=1; }
      [ "$o0" = "$o" ] || oinc="${oinc:-} $ENC:$s+$((o - o0))"
    done < <(grep "^err " "$out")
    [ -n "${oinc:-}" ] && echo "info: Other Error Count growth:$oinc"
    seq0=$(awk '$1 == "seq" {print $2}' "$before"); seq1=$(awk '$1 == "seq" {print $2}' "$out")
    n=$((seq1 - seq0))
    if [ "$n" -gt 0 ]; then
      ev=$(S $P /c0 show events type=latest=$((n < 20000 ? n : 20000)))
      cls=$(awk '/^Class:/ {print $2}' <<< "$ev" | sort | uniq -c | tr '\n' ' ')
      bad=$(awk '/^seqNum/ {q = $2} /^Class:/ {c = $2} /^Event Description/ {if (c + 0 > 0) print q, c, $0}' <<< "$ev" | head -20)
      echo "perc events: $n new (class counts: $cls)"
      [ -z "$bad" ] || { echo "NG: controller events of Class > 0:"; echo "$bad"; ng=1; }
    fi
    t0=$(awk '$1 == "time" {print int($2)}' "$before")
    dm=$(S journalctl -k --since "@$t0" --no-pager -q 2>/dev/null | grep -iE "(sd [0-9:]+|sd[a-z]+|megaraid).*(reset|timeout|timed out|I/O error)|blk_update_request" | head -10)
    [ -z "$dm" ] || { echo "NG: dmesg:"; echo "$dm"; ng=1; }
    [ "$ng" = 0 ] && echo "health ok ($(date +%T))"
    exit "$ng" ;;
  *) echo "usage: $0 snap OUT | check BEFORE OUT" >&2; exit 2 ;;
esac
