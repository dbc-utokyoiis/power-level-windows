#!/bin/bash
# Case Study 1 from start to end: the runs behind Fig. 3 and the numbers in the text, then the analysis.
# Run from the work directory WS (default: current directory) after prep.sh. Needs sudo (see README.md).
#   1. Runs without power control (B) on schedules spaced with the initial per-kind estimate (data/p3_rhat_T.json),
#      2 traces x 3 runs; the dispatcher's per-kind estimate R^_q = their mean execution time per kind
#      (results/p3_rhat_B.json).
#   2. The eight cases (static caps 1.7, 1.8, 2.0, 2.2 GHz, Off-the-shelf, load watcher, Own-socket windows,
#      Power-level windows) on schedules spaced with R^_q, 2 traces x 3 runs.
#   3. B again on the schedules of step 2, 2 traces x 3 runs: the energy baseline and R_q per query.
#   4. Analysis into results/cs1/: energy saved against B, violation ratios, the waits, and Fig. 3.
# Environment: PROFILE (per-kind, per-level times; default data/profile.json, or PROFILE_SWEEP=1 to measure it first),
# RHAT0 (default data/p3_rhat_T.json), PM (perfmonger binary), FIG_PYTHON (Python with matplotlib and fontTools).
set -euo pipefail
D=$(cd "$(dirname "$0")" && pwd)
WS=${WS:-$(pwd)}
export WS
cd "$WS"
mkdir -p results
PROFILE=${PROFILE:-$D/data/profile.json}
RHAT0=${RHAT0:-$D/data/p3_rhat_T.json}
SEED_SETS=("11 12 13 14" "21 22 23 24")   # one schedule seed per tenant; one trace per set
"$D/state.sh" save results/state_initial.txt

if [ "${PROFILE_SWEEP:-0}" = 1 ]; then
    # Times and powers of each query kind at each fixed uncore clock, on socket 0 (16 cores)
    stamp=$(date +%m%d_%H%M)
    "$D/run_policy.sh" "X7_sweep_$stamp" -- --db "$WS/data/micro.duckdb" --qdir "$D/micro" \
        --queries comp,j5u,j8u,scan --seg 5 --rounds 2 --idle 15 --load-threads 16 \
        --configs "os/16,os/16/1200000-1200000,os/16/1400000-1400000,os/16/1500000-1500000,os/16/1600000-1600000,os/16/1700000-1700000,os/16/1800000-1800000"
    python3 "$D/summarize.py" "results/X7_sweep_$stamp" --md "results/X7_sweep_$stamp/summary.md" --ref os/16 \
        --eps 0.14,0.2 --profile "results/X7_sweep_$stamp/profile.json"
    PROFILE=results/X7_sweep_$stamp/profile.json
fi

# Levels of the window adapters, from low to high (uncore min-max in kHz; "!s" = for static cases only; os/dyn =
# the range found at start, where the processor's automatic control chooses). Aliases copy profile entries.
B2="os+fmin3700000/2400000-2400000!s"      # B: cores' floor 3.7 GHz, uncore fixed at 2.4 GHz
AL6="os/1700000-1700000=os/1200000-1700000 os/1800000-1800000=os/1200000-1800000"
LV8="os/1200000-1200000 os/1700000-1700000 os/1200000-1700000 os/1800000-1800000 os/1200000-1800000 os/1200000-2000000!s os/1200000-2200000!s os/dyn"
AL8="$AL6 os/dyn=os/1200000-2000000 os/dyn=os/1200000-2200000"
LV9="os/1200000-1200000 os/1700000-1700000 os/1200000-1700000 os/1800000-1800000 os/1200000-1800000 os/1200000-2000000!s os/1200000-2200000!s $B2 os/dyn"
AL9="$AL8 os/dyn=os+fmin3700000/2400000-2400000"
# Policies: K<k> = static level k of the list; with LV8: K2 = 1.7 GHz cap, K4 = 1.8 GHz cap, K5 = 2.0 GHz cap,
# K6 = 2.2 GHz cap; T = Off-the-shelf (2.4 GHz); L0.2 = load watcher; W0.2 = Own-socket windows; X0.2 = Power-level
# windows. With LV9, K7 = B.
COMMON=(REMOTE_NEED=j8u:same REPS=3 PAUSE=20 N=100 UTIL=0.6)

run_set() {   # TAG SEEDS ENV... -> prints the result directory name
    local tag=$1 seeds=$2 log name
    shift 2
    log=results/run${tag}_${seeds%% *}.log
    sleep 30
    env "${COMMON[@]}" RUNTAG="$tag" PROFILE="$PROFILE" SEEDS="$seeds" "$@" "$D/run_tenants.sh" > "$log" 2>&1
    name=$(grep -o 'X2 done [0-9_a-zA-Z]*' "$log" | awk '{print "X2_multi_" $3}')
    [ -n "$name" ] || { echo "the set failed, see $log" >&2; return 1; }
    echo "$name"
}

# 1. B on schedules spaced with RHAT0, then R^_q
B1=()
for s in "${SEED_SETS[@]}"; do
    B1+=("$(run_set _rqB "$s" LVSPEC="$LV9" ALIASES="$AL9" POLICIES=K7 PAIRS=K7:K7 \
        STREAM_ARGS="--passive-poll 0.1 --passive-hold 1" SCHED_ARGS="--rhat-json $RHAT0 --phases 0.9,0.3,20")")
done
R3=$WS/results/p3_rhat_B.json
python3 "$D/rhat_from_runs.py" "$R3" K7 "${B1[@]/#/results/}"

# 2. The eight cases
MAIN=()
for s in "${SEED_SETS[@]}"; do
    MAIN+=("$(run_set _rqBrun "$s" LVSPEC="$LV8" ALIASES="$AL8" POLICIES=K2,W0.2,T,X0.2,K4,L0.2,K5,K6 \
        PAIRS=X0.2:K2,X0.2:K4,X0.2:K5,X0.2:K6,X0.2:T,W0.2:K2,L0.2:K2 \
        STREAM_ARGS="--passive-poll 0.1 --passive-hold 1 --rhat-json $R3" SCHED_ARGS="--rhat-json $R3 --phases 0.9,0.3,20")")
done

# 3. B on the schedules of step 2
BASE=()
for s in "${SEED_SETS[@]}"; do
    BASE+=("$(run_set _rqB_base "$s" LVSPEC="$LV9" ALIASES="$AL9" POLICIES=K7 PAIRS=K7:K7 \
        STREAM_ARGS="--passive-poll 0.1 --passive-hold 1 --rhat-json $R3" SCHED_ARGS="--rhat-json $R3 --phases 0.9,0.3,20")")
done
"$D/state.sh" save results/state_final.txt
"$D/state.sh" diff results/state_initial.txt results/state_final.txt && echo "settings equal to the initial ones"

# 4. Analysis
M=$(IFS=,; echo "${MAIN[*]}"); B=$(IFS=,; echo "${BASE[*]}")
out=results/cs1
mkdir -p "$out"
python3 "$D/cs1_energy.py" --res results --r3 "$M" --b3 "$B" --out "$out/energy.md" --data-dir "$out"
python3 "$D/cs1_violations.py" --res results --r3 "$M" --b3 "$B" --out "$out/violations.md" --data-dir "$out"
python3 "$D/cs1_waits.py" --res results --r3 "$M" --b3 "$B" | tee "$out/waits.txt"
for d in "${MAIN[@]}"; do grep "X0.2 vs K5\|X0.2 vs K6" "results/$d/compare.txt"; done | tee "$out/paired.txt"
"${FIG_PYTHON:-python3}" "$D/cs1_fig.py" --data rqB_baseB_pq --paper --data-dir "$out" --out-dir "$out/figs"
echo "Case Study 1 done: $out"
