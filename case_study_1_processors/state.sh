#!/bin/bash
# Record / compare the settings that the experiment may touch, to check that a run put them back.
#   state.sh save FILE        cpu_settings.sh save (governor, range, EPP, EPB, intel_pstate, uncore of every
#                             package) + every CPU's cpuidle state disable flags + numa_balancing + THP +
#                             cron and the systemd timers that sysprep.sh stops
#   state.sh diff FILE1 FILE2 nothing printed and exit 0 when they are the same
# Reading only (no root needed).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
C=/sys/devices/system/cpu
case ${1:?save|diff} in
save)
    f=${2:?file}
    bash "$here/cpu_settings.sh" save "$f.cpu"
    {
        cat "$f.cpu"
        for d in $C/cpu[0-9]*/cpuidle; do
            n=${d%/cpuidle}; n=${n##*/}
            echo "cidle $n $(cat $d/state*/disable | tr -d '\n')"
        done
        echo "numa_balancing $(cat /proc/sys/kernel/numa_balancing)"
        echo "thp $(cat /sys/kernel/mm/transparent_hugepage/enabled)"
        echo "cron $(systemctl is-active cron || true)"
        for t in apt-daily.timer apt-daily-upgrade.timer plocate-updatedb.timer fwupd-refresh.timer man-db.timer \
                 motd-news.timer update-notifier-download.timer update-notifier-motd.timer systemd-tmpfiles-clean.timer \
                 dpkg-db-backup.timer logrotate.timer fstrim.timer e2scrub_all.timer; do
            echo "timer $t $(systemctl is-active "$t" || true)"
        done
    } > "$f"
    rm -f "$f.cpu"
    echo "saved $f ($(wc -l < "$f") lines)"
    ;;
diff)
    diff "${2:?file1}" "${3:?file2}"
    ;;
*) echo "usage: state.sh save FILE | diff FILE1 FILE2" >&2; exit 2 ;;
esac
