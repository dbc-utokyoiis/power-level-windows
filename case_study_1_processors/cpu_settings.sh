#!/bin/bash
# Save / restore / show the CPU frequency settings that the experiment touches.
#   cpu_settings.sh save <file>     record per-CPU governor, scaling_min/max_freq, EPP and EPB, intel_pstate knobs,
#                                   and the uncore range of each package (when the intel_uncore_frequency sysfs is there)
#   cpu_settings.sh restore <file>  write them back (run as root)
#   cpu_settings.sh show            one-line summary (distinct values over all CPUs)
#   cpu_settings.sh set <kHz>|default   pin all CPUs to <kHz> (min=max=<kHz>), or back to 1000000..3700000
set -e
C=/sys/devices/system/cpu
P=$C/intel_pstate
U=$C/intel_uncore_frequency
cmd=$1; f=$2
case "$cmd" in
save)
  : > "$f"
  for d in $C/cpu[0-9]*; do
    n=${d##*/}
    [ -d $d/cpufreq ] || continue
    echo "$n $(cat $d/cpufreq/scaling_governor) $(cat $d/cpufreq/scaling_min_freq) $(cat $d/cpufreq/scaling_max_freq)" >> "$f"
  done
  for k in no_turbo min_perf_pct max_perf_pct; do echo "intel_pstate $k $(cat $P/$k)" >> "$f"; done
  for d in $C/cpu[0-9]*; do
    [ -f $d/cpufreq/energy_performance_preference ] && echo "epp ${d##*/} $(cat $d/cpufreq/energy_performance_preference)" >> "$f"
    [ -f $d/power/energy_perf_bias ] && echo "epb ${d##*/} $(cat $d/power/energy_perf_bias)" >> "$f"
  done
  for u in $U/package_*; do
    [ -d "$u" ] && echo "uncore ${u##*/} $(cat $u/min_freq_khz) $(cat $u/max_freq_khz)" >> "$f"
  done
  ;;
restore)
  echo "$(grep '^intel_pstate max_perf_pct' "$f" | cut -d' ' -f3)" > $P/max_perf_pct
  echo "$(grep '^intel_pstate min_perf_pct' "$f" | cut -d' ' -f3)" > $P/min_perf_pct
  echo "$(grep '^intel_pstate no_turbo' "$f" | cut -d' ' -f3)" > $P/no_turbo
  grep '^cpu' "$f" | while read n g lo hi; do
    d=$C/$n/cpufreq
    echo $g > $d/scaling_governor
    # write max before min when raising, min before max when lowering
    if [ "$(cat $d/scaling_max_freq)" -lt "$hi" ]; then echo $hi > $d/scaling_max_freq; echo $lo > $d/scaling_min_freq;
    else echo $lo > $d/scaling_min_freq; echo $hi > $d/scaling_max_freq; fi
  done
  # EPP after the governor (the performance governor forces EPP 0); EPB; uncore (widen to initial first)
  grep '^epp ' "$f" | while read _ n v; do echo $v > $C/$n/cpufreq/energy_performance_preference; done
  grep '^epb ' "$f" | while read _ n v; do echo $v > $C/$n/power/energy_perf_bias; done
  grep '^uncore ' "$f" | while read _ n lo hi; do
    u=$U/$n
    cat $u/initial_max_freq_khz > $u/max_freq_khz; cat $u/initial_min_freq_khz > $u/min_freq_khz
    echo $lo > $u/min_freq_khz; echo $hi > $u/max_freq_khz
  done
  ;;
show)
  echo "governor: $(cat $C/cpu*/cpufreq/scaling_governor | sort | uniq -c | tr '\n' ' ')"
  echo "min_freq: $(cat $C/cpu*/cpufreq/scaling_min_freq | sort | uniq -c | tr '\n' ' ')"
  echo "max_freq: $(cat $C/cpu*/cpufreq/scaling_max_freq | sort | uniq -c | tr '\n' ' ')"
  echo "intel_pstate: no_turbo=$(cat $P/no_turbo) min_perf_pct=$(cat $P/min_perf_pct) max_perf_pct=$(cat $P/max_perf_pct)"
  echo "epp: $(cat $C/cpu*/cpufreq/energy_performance_preference 2>/dev/null | sort | uniq -c | tr '\n' ' ')"
  echo "epb: $(cat $C/cpu*/power/energy_perf_bias 2>/dev/null | sort | uniq -c | tr '\n' ' ')"
  for u in $U/package_*; do [ -d "$u" ] && echo "${u##*/}: $(cat $u/min_freq_khz)-$(cat $u/max_freq_khz)"; done
  ;;
set)
  if [ "$f" = default ]; then lo=1000000; hi=3700000; else lo=$f; hi=$f; fi
  for d in $C/cpu[0-9]*/cpufreq; do
    if [ "$(cat $d/scaling_max_freq)" -lt "$hi" ]; then echo $hi > $d/scaling_max_freq; echo $lo > $d/scaling_min_freq;
    else echo $lo > $d/scaling_min_freq; echo $hi > $d/scaling_max_freq; fi
  done
  ;;
*) echo "usage: $0 save|restore <file> | show | set <kHz>|default" >&2; exit 2;;
esac
