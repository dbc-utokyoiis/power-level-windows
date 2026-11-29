"""Root helper for bench.py: sets core / uncore frequencies and reads RAPL energy for all packages.

RAPL domains are found by their "name" file; MSR reads are optional (only the uncore log and the state line use them).

Run:  sudo python3 -I freqd.py CMD_FIFO ACK_FIFO [UNCORE_LOG]
Reads one command per line from CMD_FIFO and answers each with one line on ACK_FIFO ("ok ..." or "err ...").
  gov NAME [CPUS]       scaling_governor NAME on CPUS (default: all), full min/max range
  freq KHZ [CPUS]       performance governor with scaling_min_freq = scaling_max_freq = KHZ on CPUS
  fmax KHZ [CPUS]       powersave governor with scaling_min_freq = lowest and scaling_max_freq = KHZ on CPUS (a cap:
                        under HWP the hardware still picks the frequency below it)
  turbo on|off          intel_pstate/no_turbo (or cpufreq/boost)
  uncore MIN MAX [PKG]  uncore ratio range [kHz] of package PKG (default: all); "uncore dyn" = initial range
  fmin KHZ [CPUS]       powersave governor with scaling_min_freq = KHZ (a floor) and scaling_max_freq = highest
  epp VAL [CPUS]        energy_performance_preference (a name or 0-255; needs the powersave governor)
  epb N [CPUS]          energy_perf_bias 0-15
  cmax K [CPUS]         cpuidle: allow states 0..K, disable the deeper ones
  rapl                  "ok PKG0 .. PKGn DRAM0 .. DRAMn PKG_MAX DRAM_MAX" (cumulative uJ and the wrap points)
  state                 one-line summary of the current settings
  reset                 everything back to the state found at start
  quit                  reset and exit
CPUS is a list such as "0,2,4" or "0-27". When the writer closes CMD_FIFO, the helper resets and exits.
Only the fixed sysfs files and MSR 0x620 below are written, and every value is checked against the hardware range.
With UNCORE_LOG, a thread appends "UNIX_TIME UNC0_MHZ UNC1_MHZ ..." every 0.5 s (MSR 0x621, read only).
"""
import glob
import os
import re
import signal
import struct
import sys
import threading
import time

SYS = "/sys/devices/system/cpu"
CPUFREQ = {int(re.search(r"cpu(\d+)/", p).group(1)): p
           for p in glob.glob(f"{SYS}/cpu[0-9]*/cpufreq") if os.path.exists(p + "/scaling_governor")}
NCPU = len(glob.glob(f"{SYS}/cpu[0-9]*/topology"))
PKG_OF = {c: int(open(f"{SYS}/cpu{c}/topology/physical_package_id").read()) for c in range(NCPU)}
PKGS = sorted(set(PKG_OF.values()))
FIRST_CPU = {p: min(c for c in PKG_OF if PKG_OF[c] == p) for p in PKGS}
UNC_SYSFS = {p: f"{SYS}/intel_uncore_frequency/package_{p:02d}_die_00" for p in PKGS}
EPB = {c: f"{SYS}/cpu{c}/power/energy_perf_bias" for c in range(NCPU)
       if os.path.exists(f"{SYS}/cpu{c}/power/energy_perf_bias")}
CIDLE = {c: sorted(glob.glob(f"{SYS}/cpu{c}/cpuidle/state[0-9]*"), key=lambda d: int(d.rsplit("state", 1)[1]))
         for c in range(NCPU)}
EPP_NAMES = ("default", "performance", "balance_performance", "balance_power", "power")


def _rapl_domains():
    pkg, dram = {}, {}
    for d in glob.glob("/sys/class/powercap/intel-rapl:*"):
        name = open(d + "/name").read().strip()
        if name.startswith("package-") and d.count(":") == 1:
            pkg[int(name.split("-")[1])] = d
    for p, d in pkg.items():
        for sub in glob.glob(d + ":*"):
            if open(sub + "/name").read().strip() == "dram":
                dram[p] = sub
    return pkg, dram


RAPL, DRAM = _rapl_domains()
NO_TURBO = f"{SYS}/intel_pstate/no_turbo"
BOOST = f"{SYS}/cpufreq/boost"
MSR_UNCORE_LIMIT, MSR_UNCORE_STATUS = 0x620, 0x621
HAVE_MSR = os.path.exists("/dev/cpu/0/msr")


def rd(path):
    with open(path) as f:
        return f.read().strip()


def wr(path, val):
    with open(path, "w") as f:
        f.write(str(val))


def rdmsr(cpu, reg):
    with open(f"/dev/cpu/{cpu}/msr", "rb") as f:
        f.seek(reg)
        return struct.unpack("<Q", f.read(8))[0]


def wrmsr(cpu, reg, val):
    with open(f"/dev/cpu/{cpu}/msr", "r+b", buffering=0) as f:
        f.seek(reg)
        f.write(struct.pack("<Q", val))


def cpulist(s):
    out = set()
    for part in s.split(","):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ValueError(s)
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        out.update(range(lo, hi + 1))
    if not out or not out <= set(CPUFREQ):
        raise ValueError(s)
    return sorted(out)


# ---- the state found at start (restored by reset) ----
INIT = {
    "gov": {c: rd(p + "/scaling_governor") for c, p in CPUFREQ.items()},
    "min": {c: int(rd(p + "/scaling_min_freq")) for c, p in CPUFREQ.items()},
    "max": {c: int(rd(p + "/scaling_max_freq")) for c, p in CPUFREQ.items()},
    # EPP: the performance governor forces EPP 0, so the value found at start is written back after the governor
    "epp": {c: rd(p + "/energy_performance_preference") for c, p in CPUFREQ.items()
            if os.path.exists(p + "/energy_performance_preference")},
    "no_turbo": rd(NO_TURBO) if os.path.exists(NO_TURBO) else None,
    "epb": {c: rd(p) for c, p in EPB.items()},
    "cidle": {d: rd(d + "/disable") for c in CIDLE for d in CIDLE[c]},
    "boost": rd(BOOST) if os.path.exists(BOOST) else None,
}
if CPUFREQ:
    c0 = CPUFREQ[min(CPUFREQ)]
    FMIN, FMAX = int(rd(c0 + "/cpuinfo_min_freq")), int(rd(c0 + "/cpuinfo_max_freq"))
    GOVS = set(rd(c0 + "/scaling_available_governors").split())
UNC_MODE = "sysfs" if all(os.path.isdir(d) for d in UNC_SYSFS.values()) else "msr"
if UNC_MODE == "sysfs":
    INIT["unc"] = {p: (int(rd(UNC_SYSFS[p] + "/initial_min_freq_khz")), int(rd(UNC_SYSFS[p] + "/initial_max_freq_khz")))
                   for p in PKGS}
    INIT["unc_cur"] = {p: (int(rd(UNC_SYSFS[p] + "/min_freq_khz")), int(rd(UNC_SYSFS[p] + "/max_freq_khz")))
                       for p in PKGS}
else:
    INIT["unc_msr"] = {p: rdmsr(FIRST_CPU[p], MSR_UNCORE_LIMIT) for p in PKGS}
    INIT["unc"] = {p: (((v >> 8) & 0x7F) * 100000, (v & 0x7F) * 100000) for p, v in INIT["unc_msr"].items()}


def need_cpufreq():
    if not CPUFREQ:
        raise OSError("no cpufreq driver")


def set_range(cpus, lo, hi):
    for c in cpus:  # widen first so that neither write is rejected
        p = CPUFREQ[c]
        wr(p + "/scaling_max_freq", FMAX)
        wr(p + "/scaling_min_freq", FMIN)
        wr(p + "/scaling_min_freq", lo)
        wr(p + "/scaling_max_freq", hi)


def set_uncore(pkgs, lo, hi):
    for p in pkgs:
        if UNC_MODE == "sysfs":
            d = UNC_SYSFS[p]
            wr(d + "/max_freq_khz", INIT["unc"][p][1])
            wr(d + "/min_freq_khz", INIT["unc"][p][0])
            wr(d + "/min_freq_khz", lo)
            wr(d + "/max_freq_khz", hi)
        else:
            v = INIT["unc_msr"][p] & ~0x7F7F
            wrmsr(FIRST_CPU[p], MSR_UNCORE_LIMIT, v | ((lo // 100000) << 8) | (hi // 100000))


def set_turbo(on):
    if INIT["no_turbo"] is not None:
        wr(NO_TURBO, 0 if on else 1)
    elif INIT["boost"] is not None:
        wr(BOOST, 1 if on else 0)
    else:
        raise OSError("no turbo switch")


def reset():
    if CPUFREQ:
        for c in CPUFREQ:
            wr(CPUFREQ[c] + "/scaling_governor", INIT["gov"][c])
        for c in CPUFREQ:
            set_range([c], INIT["min"][c], INIT["max"][c])
        for c, v in INIT["epp"].items():
            if rd(CPUFREQ[c] + "/energy_performance_preference") != v:
                wr(CPUFREQ[c] + "/energy_performance_preference", v)
    for c, v in INIT["epb"].items():
        if rd(EPB[c]) != v:
            wr(EPB[c], v)
    for d, v in INIT["cidle"].items():
        if rd(d + "/disable") != v:
            wr(d + "/disable", v)
    if INIT["no_turbo"] is not None:
        wr(NO_TURBO, INIT["no_turbo"])
    if INIT["boost"] is not None:
        wr(BOOST, INIT["boost"])
    if UNC_MODE == "sysfs":
        for p in PKGS:
            set_uncore([p], *INIT["unc_cur"][p])
    else:
        for p in PKGS:
            wrmsr(FIRST_CPU[p], MSR_UNCORE_LIMIT, INIT["unc_msr"][p])


def state():
    parts = [f"unc_mode={UNC_MODE}"]
    if CPUFREQ:
        parts.append("gov=" + ",".join(sorted({rd(p + "/scaling_governor") for p in CPUFREQ.values()})))
        parts.append("range=" + ",".join(sorted({rd(p + "/scaling_min_freq") + "-" + rd(p + "/scaling_max_freq")
                                                 for p in CPUFREQ.values()})))
        if INIT["epp"]:
            parts.append("epp=" + ",".join(sorted({rd(CPUFREQ[c] + "/energy_performance_preference") for c in INIT["epp"]})))
    if EPB:
        parts.append("epb=" + ",".join(sorted({rd(p) for p in EPB.values()})))
    if CIDLE.get(0):
        dis = {"".join(rd(d + "/disable") for d in CIDLE[c]) for c in CIDLE if CIDLE[c]}
        parts.append("cidle_disable=" + ",".join(sorted(dis)))
    if INIT["no_turbo"] is not None:
        parts.append("no_turbo=" + rd(NO_TURBO))
    for p in PKGS:
        if UNC_MODE == "sysfs":
            d = UNC_SYSFS[p]
            parts.append(f"unc{p}={int(rd(d + '/min_freq_khz')) // 1000}-{int(rd(d + '/max_freq_khz')) // 1000}MHz")
        elif HAVE_MSR:
            v = rdmsr(FIRST_CPU[p], MSR_UNCORE_LIMIT)
            parts.append(f"unc{p}={((v >> 8) & 0x7F) * 100}-{(v & 0x7F) * 100}MHz")
    return " ".join(parts)


def pkgs_arg(f, i):
    if len(f) > i:
        p = int(f[i])
        if p not in PKGS:
            raise ValueError(f[i])
        return [p]
    return PKGS


def handle(line):
    f = line.split()
    if not f:
        return "err empty"
    if f[0] == "gov" and len(f) in (2, 3):
        need_cpufreq()
        if f[1] not in GOVS:
            return "err governor " + f[1]
        cpus = cpulist(f[2]) if len(f) == 3 else sorted(CPUFREQ)
        for c in cpus:
            wr(CPUFREQ[c] + "/scaling_governor", f[1])
        set_range(cpus, FMIN, FMAX)
        return f"ok gov {f[1]} ncpu={len(cpus)}"
    if f[0] == "freq" and len(f) in (2, 3) and re.fullmatch(r"\d{6,7}", f[1]):
        need_cpufreq()
        k = int(f[1])
        if not FMIN <= k <= FMAX:
            return f"err freq {k} outside {FMIN}-{FMAX}"
        cpus = cpulist(f[2]) if len(f) == 3 else sorted(CPUFREQ)
        for c in cpus:
            wr(CPUFREQ[c] + "/scaling_governor", "performance")
        set_range(cpus, k, k)
        return f"ok freq {k} ncpu={len(cpus)} cur={rd(CPUFREQ[cpus[0]] + '/scaling_cur_freq')}"
    if f[0] == "fmax" and len(f) in (2, 3) and re.fullmatch(r"\d{6,7}", f[1]):
        need_cpufreq()
        k = int(f[1])
        if not FMIN <= k <= FMAX:
            return f"err fmax {k} outside {FMIN}-{FMAX}"
        cpus = cpulist(f[2]) if len(f) == 3 else sorted(CPUFREQ)
        for c in cpus:
            wr(CPUFREQ[c] + "/scaling_governor", "powersave")
        set_range(cpus, FMIN, k)
        return f"ok fmax {k} ncpu={len(cpus)}"
    if f[0] == "fmin" and len(f) in (2, 3) and re.fullmatch(r"\d{6,7}", f[1]):
        need_cpufreq()
        k = int(f[1])
        if not FMIN <= k <= FMAX:
            return f"err fmin {k} outside {FMIN}-{FMAX}"
        cpus = cpulist(f[2]) if len(f) == 3 else sorted(CPUFREQ)
        for c in cpus:
            wr(CPUFREQ[c] + "/scaling_governor", "powersave")
        set_range(cpus, k, FMAX)
        return f"ok fmin {k} ncpu={len(cpus)}"
    if f[0] == "epp" and len(f) in (2, 3) and (f[1] in EPP_NAMES or (f[1].isdigit() and int(f[1]) <= 255)):
        need_cpufreq()
        cpus = cpulist(f[2]) if len(f) == 3 else sorted(CPUFREQ)
        for c in cpus:
            wr(CPUFREQ[c] + "/energy_performance_preference", f[1])
        return f"ok epp {f[1]} ncpu={len(cpus)}"
    if f[0] == "epb" and len(f) in (2, 3) and f[1].isdigit() and int(f[1]) <= 15:
        cpus = cpulist(f[2]) if len(f) == 3 else sorted(EPB)
        for c in cpus:
            wr(EPB[c], f[1])
        return f"ok epb {f[1]} ncpu={len(cpus)}"
    if f[0] == "cmax" and len(f) in (2, 3) and f[1].isdigit():
        k = int(f[1])
        cpus = cpulist(f[2]) if len(f) == 3 else sorted(CIDLE)
        for c in cpus:
            if not 0 <= k < len(CIDLE[c]):
                return f"err cmax {k}: cpu{c} has {len(CIDLE[c])} states"
            for i, d in enumerate(CIDLE[c]):
                v = "1" if i > k else "0"
                if rd(d + "/disable") != v:
                    wr(d + "/disable", v)
        return f"ok cmax {k} ncpu={len(cpus)}"
    if f[0] == "turbo" and len(f) == 2 and f[1] in ("on", "off"):
        set_turbo(f[1] == "on")
        return f"ok turbo {f[1]}"
    if f[0] == "uncore" and len(f) in (2, 3) and f[1] == "dyn":
        pk = pkgs_arg(f, 2)
        for p in pk:
            set_uncore([p], *INIT["unc"][p])
        return "ok uncore dyn"
    if f[0] == "uncore" and len(f) in (3, 4) and all(re.fullmatch(r"\d{7}", x) for x in f[1:3]):
        lo, hi = int(f[1]), int(f[2])
        pk = pkgs_arg(f, 3)
        if not all(INIT["unc"][p][0] <= lo <= hi <= INIT["unc"][p][1] for p in pk) or lo % 100000 or hi % 100000:
            return f"err uncore {lo}-{hi} outside the initial range"
        set_uncore(pk, lo, hi)
        return f"ok uncore {lo} {hi}"
    if f[0] == "rapl" and len(f) == 1:
        vals = [rd(RAPL[p] + "/energy_uj") for p in PKGS] + [rd(DRAM[p] + "/energy_uj") for p in PKGS]
        return "ok " + " ".join(vals) + f" {rd(RAPL[PKGS[0]] + '/max_energy_range_uj')} {rd(DRAM[PKGS[0]] + '/max_energy_range_uj')}"
    if f[0] == "state" and len(f) == 1:
        return "ok " + state()
    if f[0] in ("reset", "quit") and len(f) == 1:
        reset()
        return "ok reset"
    return "err " + line[:80]


def uncore_logger(path, stop):
    with open(path, "a", buffering=1) as log:
        while not stop.is_set():
            mhz = [(rdmsr(FIRST_CPU[p], MSR_UNCORE_STATUS) & 0x7F) * 100 for p in PKGS]
            log.write(f"{time.time():.3f} " + " ".join(map(str, mhz)) + "\n")
            stop.wait(0.5)


def main():
    cmd_path, ack_path = sys.argv[1], sys.argv[2]
    # SIGTERM / SIGINT end the helper through the finally clause below, which resets the settings
    # (without a handler, Python dies on SIGTERM without running it)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *x: sys.exit(1))
    stop = threading.Event()
    if len(sys.argv) > 3 and HAVE_MSR:
        threading.Thread(target=uncore_logger, args=(sys.argv[3], stop), daemon=True).start()
    print("start:", state(), flush=True)
    try:
        with open(cmd_path) as cmd, open(ack_path, "w", buffering=1) as ack:
            for line in cmd:
                try:
                    out = handle(line.strip())
                except (OSError, ValueError) as e:
                    out = f"err {e}"
                ack.write(out + "\n")
                print(f"{time.time():.3f}", line.strip(), "->", out, flush=True)
                if line.strip() == "quit":
                    return
    finally:
        stop.set()
        reset()
        print("reset on exit:", state(), flush=True)


if __name__ == "__main__":
    main()
