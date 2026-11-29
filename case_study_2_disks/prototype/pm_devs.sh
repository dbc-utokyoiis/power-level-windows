#!/bin/bash
# Print the comma-separated device list for perfmonger: each md in the volume table and its member disks
# (from /sys/block/mdN/slaves). Read-only; the controller is not queried.
# usage: pm_devs.sh [VOLUMES_TSV]
set -u
. "$(dirname "$0")/../config.sh"
tsv=${1:-$CS2_VOLUMES}
devs=()
while IFS=$'\t' read -r v md rest; do
  m=${md#/dev/}
  devs+=("$m")
  for s in /sys/block/"$m"/slaves/*; do [ -e "$s" ] && devs+=("$(basename "$s")"); done
done < <(awk -F'\t' 'NR > 1' "$tsv")
(IFS=,; echo "${devs[*]}")
