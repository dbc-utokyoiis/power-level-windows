# Settings shared by the shell scripts. Override any value from the environment.
# Work directory (this directory by default).
: "${CS2_HOME:=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
# Run results: results/runs/<label>/.
: "${CS2_RESULTS:=$CS2_HOME/results}"
# Volume table (vol, md, mount, names, dids, devs; tab-separated).
: "${CS2_VOLUMES:=$CS2_HOME/hdd/volumes.tsv}"
# Mount base of the volumes v1..v4.
: "${CS2_DATA:=/mnt/cs2}"
# Device addressed by "smartctl -d megaraid,N".
: "${CS2_RAID_DEV:=/dev/sda}"
# RAID controller CLI.
: "${CS2_PERCCLI:=perccli64}"
# perfmonger binary (optional recorder).
: "${CS2_PERFMONGER:=perfmonger}"
# cgroup holding the query workers.
: "${CS2_CGROUP:=/sys/fs/cgroup/cs2}"
# Python interpreter for the dispatcher.
: "${CS2_PYTHON:=$CS2_HOME/venv/bin/python}"
# Enclosure ID of the disk backplane as shown by perccli ("e:s" in /c0/eall/sall).
: "${CS2_ENCLOSURE:=64}"
# Expected controller VD model (setup_volumes.sh); empty = do not check.
: "${CS2_VD_MODEL:=}"
# Expected disk capacity range in bytes (setup_volumes.sh).
: "${CS2_DISK_MIN_BYTES:=1000000000000}"
: "${CS2_DISK_MAX_BYTES:=1300000000000}"
# Volume layout used by setup_volumes.sh: disk names per volume, as printed by hdd/diskmap.sh (4/8/12/4 disks).
: "${CS2_V1_DISKS:=d00 d01 d02 d03}"
: "${CS2_V2_DISKS:=d04 d05 d06 d07 d08 d09 d10 d11}"
: "${CS2_V3_DISKS:=d12 d13 d14 d15 d16 d17 d18 d19 d20 d21 d22 d23}"
: "${CS2_V4_DISKS:=d28 d29 d30 d31}"
# md device per volume.
: "${CS2_V1_MD:=/dev/md101}"
: "${CS2_V2_MD:=/dev/md102}"
: "${CS2_V3_MD:=/dev/md103}"
: "${CS2_V4_MD:=/dev/md104}"
# Controller slot numbers of the data disks (health.sh checks only these slots).
: "${CS2_DATA_SLOTS:=0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 28 29 30 31}"
export CS2_DATA_SLOTS CS2_ENCLOSURE CS2_VD_MODEL CS2_DISK_MIN_BYTES CS2_DISK_MAX_BYTES
export CS2_V1_DISKS CS2_V2_DISKS CS2_V3_DISKS CS2_V4_DISKS CS2_V1_MD CS2_V2_MD CS2_V3_MD CS2_V4_MD
export CS2_HOME CS2_RESULTS CS2_VOLUMES CS2_DATA CS2_RAID_DEV CS2_PERCCLI CS2_PERFMONGER CS2_CGROUP CS2_PYTHON
