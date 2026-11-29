#!/bin/bash
# Print the map from controller virtual disks to physical disks and OS devices (tab-separated, with a header):
#   vd name slot did naa dev
#   vd = controller VD number, name = VD name (d00..d31), slot = ENCLOSURE:N, did = the number passed to
#   smartctl -d megaraid,DID, naa = SCSI NAA Id of the VD, dev = /dev/sdX that /dev/disk/by-id/wwn-0x<naa> points to.
# usage: diskmap.sh > diskmap.tsv
set -u
. "$(dirname "$0")/../config.sh"
P=$CS2_PERCCLI
printf 'vd\tname\tslot\tdid\tnaa\tdev\n'
sudo -n $P /c0/vall show all < /dev/null | awk -v e="$CS2_ENCLOSURE" '
  /^\/c0\/v[0-9]+ :/ { vd = $1; sub("/c0/v", "", vd); sub(" :", "", vd); inpd = 0; next }
  /^PDs for VD/ { inpd = 1; next }
  inpd && $1 ~ "^" e ":" { slot[vd] = $1; did[vd] = $2; next }
  /^Name *=/ { sub(/^Name *= */, ""); name[vd] = $0; next }
  /^SCSI NAA Id *=/ { naa[vd] = $NF; next }
  /^[0-9]+\/[0-9]+ / && !(vd in name) { split($1, a, "/"); n = $NF; if (n !~ /^[0-9.]+$/ && n != "TB" && n != "GB") name[a[2]] = n }
  END { for (v in slot) printf "%s\t%s\t%s\t%s\t%s\n", v, name[v], slot[v], did[v], naa[v] }' |
sort -n | while IFS=$'\t' read -r vd name slot did naa; do
  [ "$vd" = 0 ] && continue   # VD0 is the boot disk
  dev=$(readlink -f "/dev/disk/by-id/wwn-0x$naa" 2>/dev/null || echo "?")
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$vd" "$name" "$slot" "$did" "$naa" "$dev"
done
