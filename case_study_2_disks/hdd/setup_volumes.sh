#!/bin/bash
# Build one md RAID-0 array per volume on single-disk RAID-0 virtual drives, make ext4 and mount it at $CS2_DATA/vN.
# Volumes (disk lists in config.sh): v1 = dimension tables (4 disks), v2 = orders (8), v3 = lineitem (12), v4 = a copy of the dimension tables for the second tenant (4).
#
# Safety checks (any failure stops the script without changes):
#   - the device does not match the VD name from the current mapping (hdd/diskmap.sh), the model is not CS2_VD_MODEL
#     (if set), or the capacity is outside CS2_DISK_MIN_BYTES..CS2_DISK_MAX_BYTES
#   - a VD is not Optimal, or its physical disk is not Onln
#   - a disk is not spinning (smartctl -i pass-through reports NOT READY or becoming ready)
#   - the device has partitions, is mounted, is an md member, or has an md superblock (mdadm --examine)
#   - the device is the root disk
#   - a filesystem or partition-table signature exists (blkid TYPE, PTTYPE); with --wipe the signatures are removed
#     with wipefs -a before creation
# I/O to stopped or spinning-up disks can make the controller fail the disk, so before reading the targets all target disks
# receive ACTIVE and the script waits WAKE_WAIT sec (default 40).
# usage: setup_volumes.sh [--vols "v4"]                   check only (without --vols: v1 to v4)
#        setup_volumes.sh [--vols "v4"] --apply [--wipe]  create ([wipefs], mdadm --create, mkfs.ext4, mount)
#   volumes.tsv gets a row per created volume (a row of the same name is replaced; the old file is kept as volumes.tsv.bak.DATE).
set -euo pipefail
. "$(dirname "$0")/../config.sh"
cd "$CS2_HOME"
OUT=$CS2_VOLUMES
P=$CS2_PERCCLI
WAKE_WAIT=${WAKE_WAIT:-40}
S() { echo "+ $*"; sudo -n "$@" < /dev/null; }
Sq() { sudo -n "$@" < /dev/null; }
declare -A VOLS=( [v1]="$CS2_V1_DISKS" [v2]="$CS2_V2_DISKS" [v3]="$CS2_V3_DISKS" [v4]="$CS2_V4_DISKS" )
declare -A MD=( [v1]=$CS2_V1_MD [v2]=$CS2_V2_MD [v3]=$CS2_V3_MD [v4]=$CS2_V4_MD )
apply=0; wipe=0; sel="v1 v2 v3 v4"
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) apply=1 ;;
    --wipe) wipe=1 ;;
    --vols) sel=$2; shift ;;
    *) echo "unknown arg $1"; exit 2 ;;
  esac
  shift
done
for v in $sel; do [ -n "${VOLS[$v]:-}" ] || { echo "unknown volume $v"; exit 2; }; done
declare -a TOWIPE=()

rootdisk=/dev/$(lsblk -no PKNAME "$(findmnt -no SOURCE /boot)")
map=$(bash hdd/diskmap.sh)          # current VD, DID and /dev mapping (/dev names change across reboots)
dev_of() { awk -F'\t' -v n="$1" '$2 == n {print $6}' <<< "$map"; }
did_of() { awk -F'\t' -v n="$1" '$2 == n {print $4}' <<< "$map"; }

ng=0
bad=$(Sq $P /c0/vall show | grep -E "^[0-9]+/[0-9]+ " | grep -v " Optl " || true)
[ -z "$bad" ] || { echo "NG: VD not Optimal: $bad"; ng=1; }
pds=$(Sq $P /c0/eall/sall show | grep -E "^$CS2_ENCLOSURE:")

# wake the target disks before reading them
alldids=""
for v in $sel; do for n in ${VOLS[$v]}; do alldids="$alldids $(did_of "$n")"; done; done
echo "== sending ACTIVE: DID$alldids (waiting ${WAKE_WAIT} sec)"
bash hdd/hddctl.sh start $alldids
sleep "$WAKE_WAIT"

for v in $sel; do
  [ -e "${MD[$v]}" ] && { echo "NG: ${MD[$v]} already exists"; ng=1; }
  for n in ${VOLS[$v]}; do
    d=$(dev_of "$n"); did=$(did_of "$n")
    [ -n "$d" ] && [ -b "$d" ] || { echo "NG: device of $n not found"; ng=1; continue; }
    model=$(lsblk -dno MODEL "$d" | xargs); size=$(lsblk -dbno SIZE "$d")
    [ "$d" = "$rootdisk" ] && { echo "NG: $n=$d is the root disk"; ng=1; }
    [ -z "$CS2_VD_MODEL" ] || [[ "$model" == "$CS2_VD_MODEL" ]] || { echo "NG: $n=$d model is '$model'"; ng=1; }
    [ "$size" -gt "$CS2_DISK_MIN_BYTES" ] && [ "$size" -lt "$CS2_DISK_MAX_BYTES" ] || { echo "NG: $n=$d capacity $size"; ng=1; }
    st=$(awk -v d="$did" '$2 == d {print $3}' <<< "$pds")
    [ "$st" = Onln ] || { echo "NG: physical disk of $n (DID $did) is not Onln ($st)"; ng=1; }
    si=$(Sq smartctl -i -d megaraid,"$did" "$CS2_RAID_DEV" 2>&1 || true)
    if grep -qiE "not ready|becoming ready" <<< "$si" || ! grep -q "^Serial number" <<< "$si"; then
      echo "NG: $n (DID $did) is not spinning yet"; ng=1; continue
    fi
    [ "$(lsblk -no NAME "$d" | wc -l)" -eq 1 ] || { echo "NG: $n=$d has partitions or child devices"; ng=1; }
    sig=$(Sq blkid -p -o export "$d" 2>/dev/null | grep -E '^(TYPE|PTTYPE)=' | tr '\n' ' ' || true)
    if [ -n "$sig" ]; then
      if [ "$wipe" = 1 ]; then echo "wipe: removing signatures of $n=$d ($sig)"; TOWIPE+=("$d")
      else echo "NG: $n=$d has signatures ($sig); --wipe removes them"; ng=1; fi
    fi
    wsig=$(Sq wipefs -n "$d" 2>/dev/null | tail -n +2 || true)
    [ -z "$wsig" ] || [ "$wipe" = 1 ] || { echo "NG: $n=$d has wipefs signatures: $wsig"; ng=1; }
    ex=$(Sq mdadm --examine "$d" 2>&1 || true)
    grep -qE "Magic : a92b4efc|Array UUID" <<< "$ex" && { echo "NG: $n=$d has an md superblock"; ng=1; }
    # leftover data can end in 55 aa, which mdadm --examine reports as "MBR Magic" (blkid, wipefs and the kernel do not
    # see a partition table); it is outside the md superblock and data area, so only warn
    grep -q "MBR Magic" <<< "$ex" && echo "warn: first sector of $n=$d ends with 55 aa (MBR mark); blkid sees no partition table"
    grep -q "^$d " /proc/mounts && { echo "NG: $n=$d is mounted"; ng=1; }
    grep -qw "$(basename "$d")" /proc/mdstat && { echo "NG: $n=$d is an md member"; ng=1; }
    echo "ok  $v $n did=$did $d $model $((size / 1000000000)) GB pd=$st"
  done
done
[ "$ng" = 0 ] || { echo "stopping: check found NG"; exit 1; }
[ "$apply" = 1 ] || { echo "== check only (use --apply to create)"; exit 0; }

for d in "${TOWIPE[@]}"; do S wipefs -a "$d"; done
tmp=$(mktemp)
if [ -s "$OUT" ]; then
  cp "$OUT" "$OUT.bak.$(date +%Y%m%d%H%M%S)"
  awk -F'\t' -v sel=" $sel " 'NR == 1 || index(sel, " " $1 " ") == 0' "$OUT" > "$tmp"
else
  printf 'vol\tmd\tmount\tnames\tdids\tdevs\n' > "$tmp"
fi
for v in $sel; do
  devs=(); dids=()
  for n in ${VOLS[$v]}; do devs+=("$(dev_of "$n")"); dids+=("$(did_of "$n")"); done
  echo "== $v: ${MD[$v]} <- ${devs[*]}"
  S mdadm --create "${MD[$v]}" --run --level=0 --chunk=512 --raid-devices=${#devs[@]} --name="cs2$v" "${devs[@]}"
  # no lazy init: avoids background ext4lazyinit writes after mount that would wake stopped disks
  # -T largefile4: only a few large files are stored, so fewer inodes and less initialization I/O
  S mkfs.ext4 -q -F -m 0 -T largefile4 -L "cs2$v" -E lazy_itable_init=0,lazy_journal_init=0 "${MD[$v]}"
  S mkdir -p "$CS2_DATA/$v"
  S mount -o noatime,nodiratime "${MD[$v]}" "$CS2_DATA/$v"
  S chown "$(id -u):$(id -g)" "$CS2_DATA/$v"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$v" "${MD[$v]}" "$CS2_DATA/$v" "${VOLS[$v]}" "${dids[*]}" "${devs[*]}" >> "$tmp"
done
# sort by vol name (header stays first)
{ head -1 "$tmp"; tail -n +2 "$tmp" | sort -t$'\t' -k1,1; } > "$OUT"
rm -f "$tmp"
cat /proc/mdstat
df -h "$CS2_DATA"/v*
cat "$OUT"
