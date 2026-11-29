#!/bin/bash
# One set of runs with one tenant per package, each with its own window adapter on that package's uncore.
# Writes the levels and the schedules, runs every policy REPS times through run_policy.sh (streamN), and summarizes.
# Policies (stream.py): T (Off-the-shelf), K<k> (static level k of the level list for the whole run),
# L<eps> (load watcher), W<eps> (Own-socket windows), X<eps> (Power-level windows; needs REMOTE_NEED), and others.
# Environment (defaults in brackets):
#   WS [current directory]   work directory with data/micro.duckdb and results/
#   REPS [2], N [40] queries per tenant, UTIL [0.25] busy share per tenant at the highest level,
#   SEEDS ["11 12 13 14"] one schedule seed per tenant, NT [4] tenants, POLICIES [T,F0.2,W0.2,F0.5,W0.5], PAUSE [30] s,
#   PROFILE [data/profile.json next to this script], MIX [comp:2,j5u:4,j8u:1,scan:6],
#   LVSPEC, ALIASES       level list (low to high) and profile aliases FROM=TO,
#   CAPAUTO [0]           1 adds the level os/1200000-1800000 (when LVSPEC is not set),
#   REMOTE_NEED           e.g. j8u:same: policy X also announces that kind's level to the other packages' adapters,
#   STREAM_ARGS, SCHED_ARGS more options for stream.py and make_schedule.py, PAIRS for compare_policies.py,
#   RUNTAG                suffix of the result directory names.
# Prints "X2 done <stamp>"; the results are in $WS/results/X2_multi_<stamp>.
set -euo pipefail
WS=${WS:-$(pwd)}
D=$(cd "$(dirname "$0")" && pwd)
cd "$WS"
stamp=$(date +%m%d_%H%M)${RUNTAG:-}
reps=${REPS:-2}; n=${N:-40}; util=${UTIL:-0.25}; seeds=(${SEEDS:-11 12 13 14}); nt=${NT:-4}
prof=${PROFILE:-$D/data/profile.json}
mix=${MIX:-comp:2,j5u:4,j8u:1,scan:6}
out=results/X2_inputs_$stamp; mkdir -p "$out"
if [ -n "${LVSPEC:-}" ]; then  # any level list; ALIASES="FROM=TO ..." copies profile entries
    cp "$prof" "$out/profile.json"
    for al in ${ALIASES:-}; do
        python3 "$D/profile_alias.py" "$out/profile.json" "$out/profile.json" "${al%%=*}" "${al#*=}"
    done
    lvspec="$LVSPEC"
elif [ "${CAPAUTO:-0}" = 1 ]; then
    python3 "$D/profile_alias.py" "$prof" "$out/profile.json" os/1800000-1800000 os/1200000-1800000
    lvspec="os/1200000-1200000 os/1800000-1800000 os/1200000-1800000 os/dyn"
else
    cp "$prof" "$out/profile.json"
    lvspec="os/1200000-1200000 os/1800000-1800000 os/dyn"
fi
names=(A B C D)
tenants=""; levels=""
for p in $(seq 0 $((nt - 1))); do
    cpus=$(grep -l "^$p\$" /sys/devices/system/cpu/cpu[0-9]*/topology/physical_package_id | sed -E 's#.*/cpu([0-9]+)/.*#\1#' | sort -n)
    first=$(echo "$cpus" | head -16 | paste -sd, -)      # the first sibling of each core (one thread per core)
    all=$(echo "$cpus" | paste -sd, -)
    python3 "$D/make_levels.py" "$out/levels_p$p.json" --cpus "$all" --package "$p" $lvspec
    python3 "$D/make_schedule.py" "$out/schedule_${names[$p]}.json" --profile "$out/profile.json" --mix "$mix" \
        --n "$n" --util "$util" --seed "${seeds[$p]}" ${SCHED_ARGS:-}
    tenants="$tenants${tenants:+;}${names[$p]}:$p:$first:$out/schedule_${names[$p]}.json:$p"
    levels="$levels${levels:+,}$out/levels_p$p.json"
done
span=$(python3 -c "import json,sys; print(max(json.load(open(f))['span_s'] for f in sys.argv[1:]))" "$out"/schedule_*.json)
echo "tenants=$tenants span=$span" | tee "$out/tenants.txt"
"$D/state.sh" save "results/Xstate_before_$stamp.txt"
TENANTS="$tenants" SPAN="$span" REMOTE_NEED="${REMOTE_NEED:-}" "$D/run_policy.sh" "X2_multi_$stamp" --bench streamN --adapter "$levels" -- \
    --profile "$out/profile.json" --policies "${POLICIES:-T,F0.2,W0.2,F0.5,W0.5}" --reps "$reps" \
    --pause "${PAUSE:-30}" --rule lowest --db "$WS/data/micro.duckdb" --qdir "$D/micro" --threads 16 ${STREAM_ARGS:-}
python3 "$D/analyze_stream.py" "results/X2_multi_$stamp" --eps 0.2,0.5 --md "results/X2_multi_$stamp/summary.md" \
    --csv "results/X2_multi_$stamp/runs_summary.csv"
python3 "$D/compare_policies.py" "results/X2_multi_$stamp" --pairs "${PAIRS:-W0.2:F0.2,W0.5:F0.5,W0.2:K2,W0.5:K2,X0.2:W0.2,X0.2:F0.2,X0.2:K2,G0.2:F0.2,W0.2:G0.2,G0.2:K2,L0.2:K2,L0.2:G0.2,W0.2:L0.2,X0.2:L0.2}" \
    --json "results/X2_multi_$stamp/compare.json" | tee "results/X2_multi_$stamp/compare.txt" || true
python3 "$D/outside_check.py" "results/X2_multi_$stamp" > "results/X2_multi_$stamp/outside.txt" 2>&1 || true
"$D/state.sh" save "results/Xstate_after_$stamp.txt"
"$D/state.sh" diff "results/Xstate_before_$stamp.txt" "results/Xstate_after_$stamp.txt" \
    && echo "settings restored (same as before)"
echo "X2 done $stamp"
