#!/bin/bash
# Quiet the machine for a measurement and put it back afterwards (run as root, from the run scripts).
# Usage: sysprep.sh start STATE_FILE [never|madvise|always]    sysprep.sh stop STATE_FILE
#   start  saves the current values to STATE_FILE, then: kernel.numa_balancing=0, stops the systemd timers
#          below that are active and cron (sysstat, e2scrub), and optionally sets the THP mode.
#   stop   restores what STATE_FILE recorded (timers and cron are started only if they were active).
set -euo pipefail
TIMERS="apt-daily.timer apt-daily-upgrade.timer plocate-updatedb.timer fwupd-refresh.timer man-db.timer
motd-news.timer update-notifier-download.timer update-notifier-motd.timer systemd-tmpfiles-clean.timer
dpkg-db-backup.timer logrotate.timer fstrim.timer e2scrub_all.timer"
THP=/sys/kernel/mm/transparent_hugepage/enabled
cmd=${1:?start|stop}
state=${2:?state file}

thp_mode() { sed -E 's/.*\[([a-z]+)\].*/\1/' "$THP"; }

case $cmd in
start)
    [ -e "$state" ] && { echo "$state exists" >&2; exit 1; }
    {
        echo "numa_balancing=$(cat /proc/sys/kernel/numa_balancing)"
        echo "thp=$(thp_mode)"
        echo "cron=$(systemctl is-active cron || true)"
        for t in $TIMERS; do
            [ "$(systemctl is-active "$t" || true)" = active ] && echo "timer=$t"
        done
    } > "$state"
    sysctl -q -w kernel.numa_balancing=0
    for t in $(sed -n 's/^timer=//p' "$state"); do systemctl stop "$t"; done
    systemctl stop cron
    if [ -n "${3:-}" ]; then
        case $3 in never|madvise|always) echo "$3" > "$THP" ;; *) echo "bad THP mode $3" >&2; exit 2 ;; esac
    fi
    echo "sysprep start: numa_balancing=0 thp=$(thp_mode) timers stopped: $(grep -c '^timer=' "$state" || true), cron stopped"
    ;;
stop)
    [ -e "$state" ] || { echo "no $state" >&2; exit 1; }
    sysctl -q -w kernel.numa_balancing="$(sed -n 's/^numa_balancing=//p' "$state")"
    mode=$(sed -n 's/^thp=//p' "$state")
    case $mode in never|madvise|always) echo "$mode" > "$THP" ;; esac
    [ "$(sed -n 's/^cron=//p' "$state")" = active ] && systemctl start cron
    for t in $(sed -n 's/^timer=//p' "$state"); do systemctl start "$t"; done
    echo "sysprep stop: numa_balancing=$(cat /proc/sys/kernel/numa_balancing) thp=$(thp_mode) cron=$(systemctl is-active cron || true)"
    ;;
*)
    echo "usage: sysprep.sh start|stop STATE_FILE [THP]" >&2
    exit 2
    ;;
esac
