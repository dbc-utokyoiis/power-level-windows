#!/bin/bash
# Run bench.py (sweep) or stream.py (dispatcher) with the power recorders, the root helper and the window adapters.
# Usage: run_policy.sh LABEL [--bench sweep|stream|stream2|streamN] [--adapter LEVELS_JSON[,...]] [--thp MODE] -- [bench options...]
#   sweep:   bench.py sweep on node 0.
#   stream:  one stream.py on node 0 with one adapter.
#   stream2: two tenants on socket 0 sharing one adapter. Env TENANT_A="CPUS SCHEDULE", TENANT_B="CPUS SCHEDULE", SPAN.
#   streamN: one tenant per package, each with its own adapter. --adapter takes a comma-separated list of LEVELS_JSON
#            (adapter i listens on $out/adapter<i>.sock). Env TENANTS="NAME:NODE:CPUS:SCHEDULE:ADAPTER_INDEX;..." and
#            SPAN (seconds). With REMOTE_NEED set, each tenant also gets the other packages' adapter sockets.
#   The first tenant reads RAPL through freqd.py. The bench options after -- are passed to every tenant.
# Results go to $WS/results/LABEL. Recorders: powersample.py (RAPL and BMC power, every PS_INTERVAL s), perfmonger
# (every 0.5 s) and freqd.py (settings, RAPL at segment boundaries, uncore log). Query processes are bound to their
# node (CPUs and memory; MEMPOL=interleave spreads memory over all nodes). Recorders run on LOGCPUS.
# Environment: WS (work directory, default: current directory), VENV (Python with DuckDB), LOGCPUS (CPUs for the
# recorders, default 79: the sibling thread of the last core of socket 0 on Testbed 1), PS (powersample.py),
# PM (perfmonger binary), PM_DEV (block device for perfmonger), NUMACTL, PS_INTERVAL, ADAPTER_LEAD.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
WS=${WS:-$(pwd)}
VENV=${VENV:-$WS/venv}
LOGCPUS=${LOGCPUS:-79}
PS=${PS:-$here/powersample.py}
PM=${PM:-perfmonger}
PM_DEV=${PM_DEV:-sda}
NUMACTL=${NUMACTL:-numactl}
memopt() { if [ "${MEMPOL:-bind}" = interleave ]; then echo "--interleave=all"; else echo "--membind=$1"; fi; }
label=${1:?usage: run_policy.sh LABEL [--bench sweep|stream] [--adapter LEVELS_JSON] [--thp MODE] -- [bench options]}
shift
bench=sweep
adapter=""
thp=""
while [ $# -gt 0 ]; do
    case $1 in
        --bench) bench=$2; shift 2 ;;
        --adapter) adapter=$2; shift 2 ;;
        --thp) thp=$2; shift 2 ;;
        --) shift; break ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
    esac
done
out=$WS/results/$label
[ -e "$out" ] && { echo "$out already exists" >&2; exit 1; }
# anchored at the start of the command line, so that a shell whose command text names these files does not match
if pgrep -af "^(python3 -I \S*(powersample|freqd|adapter)\.py|\S*perfmonger record)" >&2; then
    echo "recorders or helpers of another run are still running (above); stop them first" >&2
    exit 1
fi
mkdir -p "$out" "$WS/tmp"
mkfifo -m 600 "$out/cmd.fifo" "$out/ack.fifo"
{
    date -Is
    "$VENV/bin/python" -c "import duckdb; print('duckdb', duckdb.__version__)"
    uname -r
    echo "bench=$bench adapter=${adapter:-none} lead=${ADAPTER_LEAD:-0.002} thp=${thp:-unchanged} mempol=${MEMPOL:-bind} pm=$PM args=$*"
    cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_driver 2>/dev/null || echo "no cpufreq driver"
    cat /sys/devices/system/cpu/intel_pstate/status 2>/dev/null || true
    echo "governor=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor) epp=$(cat /sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference 2>/dev/null)"
    echo "hwp_flags=$(grep -c ' hwp ' /proc/cpuinfo)"
    echo "cpuidle=$(cat /sys/devices/system/cpu/cpuidle/current_driver)"
    cat /sys/kernel/mm/transparent_hugepage/enabled
} > "$out/env.txt"

# sudo relays stdin into a pty (use_pty): every sudo here reads /dev/null so that a background one is not stopped
sudo "$here/sysprep.sh" start "$out/sysprep.state" ${thp:+$thp} < /dev/null >> "$out/env.txt" 2>&1

# Root processes are started as "sudo sh -c 'echo $$ > PIDFILE; exec CMD...'", so PIDFILE holds the PID of the
# process itself, and they are stopped by that PID (a signal to the sudo parent is not relayed).
root_start() { # pidfile cmd...   (runs in the background)
    local pf=$1; shift
    rm -f "$pf"
    sudo sh -c 'echo $$ > "$0"; exec "$@"' "$pf" "$@" < /dev/null &
}
root_alive() { local p; p=$(cat "$1" 2>/dev/null) || return 1; [ -n "$p" ] || return 1; ps -p "$p" > /dev/null; }
# the process may have ended already: a failed kill must not end a caller that runs under "set -e"
root_kill() { local p; p=$(cat "$1" 2>/dev/null) || return 0; [ -n "$p" ] || return 0; sudo kill -"$2" "$p" < /dev/null 2>/dev/null || true; }
wait_gone() { # seconds pidfile...  -> 0 when none of them is alive
    local n=$1 i f; shift
    for i in $(seq 1 $((n * 2))); do
        local any=0
        for f in "$@"; do root_alive "$f" && any=1; done
        [ $any = 0 ] && return 0
        sleep 0.5
    done
    return 1
}

cleanup() {
    set +e   # every step must run
    # freqd.py and adapter.py reset the settings on SIGTERM; the recorders just stop. KILL only as the last step.
    root_kill "$out/power.pid" TERM
    root_kill "$out/adapter.pid" TERM
    for f in "$out"/adapter[0-9]*.pid; do [ -e "$f" ] && root_kill "$f" TERM; done
    root_kill "$out/freqd.pid" TERM
    [ -n "${pm_pid:-}" ] && kill -INT "$pm_pid" 2>/dev/null || true
    if ! wait_gone 10 "$out/power.pid" "$out/adapter.pid" "$out/freqd.pid" "$out"/adapter[0-9]*.pid; then
        for f in "$out"/adapter[0-9]*.pid; do
            [ -e "$f" ] && root_alive "$f" && { echo "WARN $f still alive, KILL (check cpu_settings)" | tee -a "$out/env.txt" >&2; root_kill "$f" KILL; }
        done
        for f in power adapter freqd; do
            if root_alive "$out/$f.pid"; then
                echo "WARN $f of $label still alive 10 s after SIGTERM, sending KILL" | tee -a "$out/env.txt" >&2
                [ "$f" != power ] && echo "WARN $f was killed without its reset: check cpu_settings.sh" | tee -a "$out/env.txt" >&2
                root_kill "$out/$f.pid" KILL
            fi
        done
        sleep 1
    fi
    [ -n "${pm_pid:-}" ] && ps -p "$pm_pid" > /dev/null && kill -KILL "$pm_pid" 2>/dev/null
    for f in power adapter freqd; do
        root_alive "$out/$f.pid" && echo "ERROR $f of $label is still running (pid $(cat "$out/$f.pid"))" | tee -a "$out/env.txt" >&2
    done
    sudo "$here/sysprep.sh" stop "$out/sysprep.state" < /dev/null >> "$out/env.txt" 2>&1 || true
    rm -f "$out/cmd.fifo" "$out/ack.fifo"
}
trap cleanup EXIT

# The BMC is polled every 1.0 s by default: faster polling keeps CPUs awake and raises the idle power. The RAPL energy
# of each segment or run comes from freqd.py at its boundaries.
root_start "$out/power.pid" taskset -c "$LOGCPUS" python3 -I "$PS" --out "$out/power.csv" --interval "${PS_INTERVAL:-1.0}" \
    2> "$out/power.err"
taskset -c "$LOGCPUS" "$PM" record -i 0.5 --no-interval-backoff -d "$PM_DEV" -l "$out/perfmonger.pgr.gz" > /dev/null 2>&1 &
pm_pid=$!
root_start "$out/freqd.pid" taskset -c "$LOGCPUS" python3 -I "$here/freqd.py" "$out/cmd.fifo" "$out/ack.fifo" \
    "$out/uncore.log" > "$out/freqd.log" 2>&1
extra=()
adapter_pids=()
if [ -n "$adapter" ] && [ "$bench" = streamN ]; then
    IFS=, read -r -a alist <<< "$adapter"
    for i in "${!alist[@]}"; do
        root_start "$out/adapter$i.pid" taskset -c "$LOGCPUS" python3 -I "$here/adapter.py" --levels "${alist[$i]}" \
            --sock "$out/adapter$i.sock" --log "$out/adapter$i.log" --lead "${ADAPTER_LEAD:-0.002}" > "$out/adapter$i.out" 2>&1
        adapter_pids+=("$out/adapter$i.pid")
    done
    for i in "${!alist[@]}"; do
        for _ in $(seq 1 50); do [ -S "$out/adapter$i.sock" ] && break; sleep 0.1; done
        [ -S "$out/adapter$i.sock" ] || { echo "adapter $i did not start" >&2; cat "$out/adapter$i.out" >&2; exit 1; }
    done
elif [ -n "$adapter" ]; then
    root_start "$out/adapter.pid" taskset -c "$LOGCPUS" python3 -I "$here/adapter.py" --levels "$adapter" \
        --sock "$out/adapter.sock" --log "$out/adapter.log" --lead "${ADAPTER_LEAD:-0.002}" > "$out/adapter.out" 2>&1
    for _ in $(seq 1 50); do [ -S "$out/adapter.sock" ] && break; sleep 0.1; done
    [ -S "$out/adapter.sock" ] || { echo "adapter did not start" >&2; cat "$out/adapter.out" >&2; exit 1; }
    extra=(--adapter-sock "$out/adapter.sock")
fi
for _ in $(seq 1 20); do [ -s "$out/power.pid" ] && [ -s "$out/freqd.pid" ] && break; sleep 0.25; done
sleep 2   # let the recorders take a few idle samples

rc=0
case $bench in
    sweep) prog=("$here/bench.py" sweep) ;;
    stream|stream2) prog=("$here/stream.py" run "${extra[@]}") ;;
    streamN) prog=("$here/stream.py" run) ;;
    *) echo "unknown bench $bench" >&2; exit 2 ;;
esac
if [ "$bench" = streamN ]; then
    IFS=';' read -r -a tlist <<< "${TENANTS:?TENANTS=NAME:NODE:CPUS:SCHEDULE:ADAPTER_INDEX;...}"
    two=(--barrier "$out/barrier" --parties "${#tlist[@]}" --span "${SPAN:?SPAN}")
    bg=()
    for j in "${!tlist[@]}"; do
        IFS=: read -r tn node cpus sched ai <<< "${tlist[$j]}"
        targs=(--tenant "$tn" --cores "$cpus" --schedule "$sched" --adapter-sock "$out/adapter$ai.sock"
               --levels "${alist[$ai]}" --out "$out" --temp-dir "$WS/tmp" "${two[@]}")
        if [ -n "${REMOTE_NEED:-}" ]; then   # policy X: the other packages' adapters
            rs=""
            for k in "${!alist[@]}"; do [ "$k" != "$ai" ] && rs="$rs${rs:+,}$out/adapter$k.sock"; done
            targs+=(--remote-socks "$rs" --remote-need "$REMOTE_NEED")
        fi
        if [ "$j" = 0 ]; then
            first=("$NUMACTL" --cpunodebind="$node" "$(memopt "$node")" "$VENV/bin/python" "${prog[@]}" "${targs[@]}"
                   --cmd "$out/cmd.fifo" --ack "$out/ack.fifo" "$@")
        else
            "$NUMACTL" --cpunodebind="$node" "$(memopt "$node")" "$VENV/bin/python" "${prog[@]}" "${targs[@]}" "$@" \
                > "$out/bench_$tn.log" 2>&1 &
            bg+=($!)
        fi
    done
    "${first[@]}" > "$out/bench.log" 2>&1 || rc=$?
    for pb in "${bg[@]}"; do wait "$pb" || rc=$((rc ? rc : 1)); done
elif [ "$bench" = stream2 ]; then
    read -r cpus_a sched_a <<< "${TENANT_A:?TENANT_A=\"CPUS SCHEDULE\"}"
    read -r cpus_b sched_b <<< "${TENANT_B:?TENANT_B=\"CPUS SCHEDULE\"}"
    two=(--barrier "$out/barrier" --parties 2 --span "${SPAN:?SPAN}")
    "$NUMACTL" --cpunodebind=0 --membind=0 "$VENV/bin/python" "${prog[@]}" --tenant B --cores "$cpus_b" \
        --schedule "$sched_b" --out "$out" --temp-dir "$WS/tmp" "${two[@]}" "$@" > "$out/bench_B.log" 2>&1 &
    pid_b=$!
    "$NUMACTL" --cpunodebind=0 --membind=0 "$VENV/bin/python" "${prog[@]}" --tenant A --cores "$cpus_a" \
        --schedule "$sched_a" --cmd "$out/cmd.fifo" --ack "$out/ack.fifo" \
        --out "$out" --temp-dir "$WS/tmp" "${two[@]}" "$@" > "$out/bench.log" 2>&1 || rc=$?
    wait "$pid_b" || rc=$((rc ? rc : 1))
else
"$NUMACTL" --cpunodebind=0 "$(memopt 0)" "$VENV/bin/python" "${prog[@]}" --cmd "$out/cmd.fifo" --ack "$out/ack.fifo" \
    --out "$out" --temp-dir "$WS/tmp" "$@" > "$out/bench.log" 2>&1 || rc=$?
fi
# The helper resets and exits when the driver closes its FIFO; if the driver died before opening the FIFOs,
# connect both ends once and send quit.
if ! wait_gone 3 "$out/freqd.pid"; then
    timeout 5 cat "$out/ack.fifo" > /dev/null &
    timeout 5 bash -c "echo quit > '$out/cmd.fifo'" || true
    wait_gone 5 "$out/freqd.pid" || root_kill "$out/freqd.pid" TERM   # SIGTERM also resets (freqd.py)
    wait_gone 5 "$out/freqd.pid" || echo "WARN freqd still alive after quit and SIGTERM" >&2
fi
sleep 2   # idle tail for the recorders
echo "$(date -Is) run_policy $label rc=$rc" | tee -a "$WS/results/run_policy.log"
exit $rc
