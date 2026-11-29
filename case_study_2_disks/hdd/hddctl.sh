#!/bin/bash
# Spin down / up one HDD at a time behind a RAID controller (same effect as "hdparm -y" / "-S0" on plain disks).
# Sends START STOP UNIT (POWER CONDITION) through the megaraid pass-through; works for RAID-0 VD members.
#   stop  = smartctl -s standby,now  STANDBY; returns when the platters stop (about 6.6 sec per disk); disks run in parallel
#   start = smartctl -s standby,off  ACTIVE; returns after 0.1 sec (an "SSU(ACTIVE) command failed" message is expected),
#                                    readable after 10-15 sec; a read on a stopped disk waits 10-12 sec and succeeds
# Do not use smartctl -n standby (power state query): it wakes the disk.
# usage: hddctl.sh stop|start DID...      (DID: the DID column of "perccli /c0/eall/sall show")
set -u
. "$(dirname "$0")/../config.sh"
case "${1:-}" in
  stop) mode=now ;;
  start) mode=off ;;
  *) echo "usage: $0 stop|start DID..." >&2; exit 2 ;;
esac
shift
for d in "$@"; do
  sudo -n smartctl -s "standby,$mode" -d megaraid,"$d" "$CS2_RAID_DEV" < /dev/null > /dev/null 2>&1 &
done
wait
