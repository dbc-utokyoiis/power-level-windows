#!/bin/bash
# prep.sh: set the machine up for the experiment (Ubuntu 24.04). Safe to run again (each step is skipped when its
# result is there). Nothing is installed in the system:
#   - tools come from "apt-get download" (no root) and are unpacked with dpkg-deb -x under $WS/tools/root;
#   - DuckDB 2.0.0 goes into a uv venv under $WS (uv's Python, cache and venv all under $WS);
#   - the only root actions are "modprobe" of intel_uncore_frequency, msr and ipmi_devintf (loadable modules).
# Then it builds $WS/data/micro.duckdb from micro/setup.sql and prints a summary of the settings the experiment uses.
# Usage: WS=DIR prep.sh     (WS defaults to the current directory)
set -euo pipefail
WS=${WS:-$(pwd)}
D=$(cd "$(dirname "$0")" && pwd)
T=$WS/tools
mkdir -p "$T/debs" "$T/root" "$WS/results" "$WS/data" "$WS/tmp"
log() { echo "[prep $(date +%T)] $*"; }

# ---- 1. tools (system ones first, else unpacked .deb)
need=()
command -v numactl > /dev/null || need+=(numactl libnuma1)
command -v ipmitool > /dev/null || need+=(ipmitool)
KV=$(uname -r)
[ -x "/usr/lib/linux-tools/$KV/turbostat" ] || [ -x "$T/root/usr/lib/linux-tools/$KV/turbostat" ] \
    || need+=("linux-tools-$KV" linux-tools-common)
if [ ${#need[@]} -gt 0 ]; then
    log "apt-get download ${need[*]}"
    (cd "$T/debs" && apt-get download "${need[@]}")
    for f in "$T"/debs/*.deb; do dpkg-deb -x "$f" "$T/root"; done
fi
# system tools first; the unpacked ones are a fallback
export PATH=$PATH:$T/root/usr/bin:$T/root/usr/sbin:$T/root/usr/lib/linux-tools/$KV
cat > "$WS/env.sh" <<EOF
# source this for the unpacked tools (made by prep.sh); system tools come first
export PATH=\$PATH:$T/root/usr/bin:$T/root/usr/sbin:$T/root/usr/lib/linux-tools/$KV
EOF
log "numactl=$(command -v numactl) ipmitool=$(command -v ipmitool) turbostat=$(command -v turbostat || echo none)"

# ---- 2. kernel modules (loadable; reversible with modprobe -r)
for m in intel_uncore_frequency msr ipmi_devintf; do sudo modprobe "$m" < /dev/null || log "modprobe $m failed"; done

# ---- 3. DuckDB 2.0.0
UV=$(command -v uv || true)
if [ -z "$UV" ]; then
    log "downloading uv (static) into $T/uv"
    mkdir -p "$T/uv" && curl -sSfL https://github.com/astral-sh/uv/releases/download/0.11.14/uv-x86_64-unknown-linux-musl.tar.gz \
        | tar -xz -C "$T/uv" --strip-components 1
    UV=$T/uv/uv
fi
export UV_PYTHON_INSTALL_DIR=$T/uv-python UV_CACHE_DIR=$WS/.cache/uv
if ! "$WS/venv/bin/python" -c "import duckdb; assert duckdb.__version__ == '2.0.0'" 2> /dev/null; then
    log "venv with duckdb 2.0.0"
    "$UV" python install 3.12
    "$UV" venv -q -p 3.12 "$WS/venv"
    "$UV" pip install -q -p "$WS/venv/bin/python" duckdb==2.0.0
fi
log "$("$WS/venv/bin/python" -c 'import duckdb; print("duckdb", duckdb.__version__)')"

# ---- 4. data
if [ ! -e "$WS/data/micro.duckdb" ]; then
    log "micro.duckdb (micro/setup.sql: probe 2e8 rows, builds up to 1e8)"
    numactl --cpunodebind=0 --membind=0 "$WS/venv/bin/python" "$D/bench.py" mkdb --db "$WS/data/micro.duckdb" \
        --setup "$D/micro/setup.sql" --temp-dir "$WS/tmp"
fi

# ---- 5. summary of what the experiment depends on
C=/sys/devices/system/cpu
log "driver=$(cat $C/cpu0/cpufreq/scaling_driver) status=$(cat $C/intel_pstate/status 2>/dev/null) \
gov=$(cat $C/cpu0/cpufreq/scaling_governor) epp=$(cat $C/cpu0/cpufreq/energy_performance_preference 2>/dev/null) \
hwp_cpus=$(grep -c ' hwp ' /proc/cpuinfo) range=$(cat $C/cpu0/cpufreq/cpuinfo_min_freq)-$(cat $C/cpu0/cpufreq/cpuinfo_max_freq)"
log "cpuidle=$(cat $C/cpuidle/current_driver) states=$(cat $C/cpu0/cpuidle/state*/name 2>/dev/null | tr '\n' ' ')"
U=$C/intel_uncore_frequency/package_00_die_00
[ -d "$U" ] && log "uncore pkg0: initial $(cat $U/initial_min_freq_khz)-$(cat $U/initial_max_freq_khz) now $(cat $U/min_freq_khz)-$(cat $U/max_freq_khz)" \
    || log "uncore sysfs missing"
for d in /sys/class/powercap/intel-rapl:*; do printf "%s=%s " "${d##*/}" "$(cat $d/name)"; done; echo
sudo test -r /dev/ipmi0 < /dev/null && log "/dev/ipmi0 present" || log "/dev/ipmi0 missing"
log "done"
