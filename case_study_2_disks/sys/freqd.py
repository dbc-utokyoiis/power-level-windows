"""Root helper for the dispatcher: core / uncore frequency, RAPL power limit, RAPL energy.

Run:  sudo python3 -I freqd.py CMD_FIFO ACK_FIFO [UNCORE_LOG]
Reads one command per line from CMD_FIFO and answers each with one line on ACK_FIFO ("ok ..." or "err ...").
  gov NAME [CPUS]       scaling_governor NAME on CPUS (default: all), full min/max range
  freq KHZ [CPUS]       performance governor with scaling_min_freq = scaling_max_freq = KHZ on CPUS
  fmax KHZ [CPUS]       powersave governor with scaling_min_freq = lowest and scaling_max_freq = KHZ on CPUS (a cap)
  turbo on|off          intel_pstate/no_turbo (or cpufreq/boost)
  uncore MIN MAX [PKG]  uncore ratio range [kHz] of package PKG (default: both); "uncore dyn" = initial range
  pl WATTS [PKG]        RAPL long-term limit (PL1) of package PKG (default: both); "pl dyn" = initial limit
  rapl                  "ok PKG0 PKG1 DRAM0 DRAM1 PKG_MAX DRAM_MAX" (cumulative uJ and the wrap points)
  state                 one-line summary of the current settings
  reset                 everything back to the state found at start
  quit                  reset and exit
CPUS is a list such as "0,2,4" or "0-27". When the writer closes CMD_FIFO, the helper resets and exits.
Only the fixed sysfs files and MSR 0x620 below are written, and every value is checked against the hardware range.
With UNCORE_LOG, a thread appends "UNIX_TIME UNC0_MHZ UNC1_MHZ" every 0.5 s (MSR 0x621, read only).
"""
import glob
import os
import re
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
RAPL = {p: f"/sys/class/powercap/intel-rapl:{p}" for p in PKGS}
DRAM = {p: f"/sys/class/powercap/intel-rapl:{p}:0" for p in PKGS}
NO_TURBO = f"{SYS}/intel_pstate/no_turbo"
BOOST = f"{SYS}/cpufreq/boost"
MSR_UNCORE_LIMIT, MSR_UNCORE_STATUS = 0x620, 0x621
PL_MIN_W, PL_MAX_W = 40, 140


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
    "no_turbo": rd(NO_TURBO) if os.path.exists(NO_TURBO) else None,
    "boost": rd(BOOST) if os.path.exists(BOOST) else None,
    "pl": {p: int(rd(RAPL[p] + "/constraint_0_power_limit_uw")) for p in PKGS},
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


def set_pl(pkgs, uw):
    for p in pkgs:
        wr(RAPL[p] + "/constraint_0_power_limit_uw", uw if uw else INIT["pl"][p])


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
    set_pl(PKGS, 0)


def state():
    parts = [f"unc_mode={UNC_MODE}"]
    if CPUFREQ:
        parts.append("gov=" + ",".join(sorted({rd(p + "/scaling_governor") for p in CPUFREQ.values()})))
        parts.append("range=" + ",".join(sorted({rd(p + "/scaling_min_freq") + "-" + rd(p + "/scaling_max_freq")
                                                 for p in CPUFREQ.values()})))
    if INIT["no_turbo"] is not None:
        parts.append("no_turbo=" + rd(NO_TURBO))
    for p in PKGS:
        v = rdmsr(FIRST_CPU[p], MSR_UNCORE_LIMIT)
        parts.append(f"unc{p}={((v >> 8) & 0x7F) * 100}-{(v & 0x7F) * 100}MHz")
        parts.append(f"pl{p}={int(rd(RAPL[p] + '/constraint_0_power_limit_uw')) // 1000000}W")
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
    if f[0] == "pl" and len(f) in (2, 3) and (f[1] == "dyn" or re.fullmatch(r"\d{2,3}", f[1])):
        pk = pkgs_arg(f, 2)
        if f[1] == "dyn":
            set_pl(pk, 0)
        else:
            w = int(f[1])
            if not PL_MIN_W <= w <= PL_MAX_W:
                return f"err pl {w} outside {PL_MIN_W}-{PL_MAX_W} W"
            set_pl(pk, w * 1000000)
        return "ok pl " + " ".join(rd(RAPL[p] + "/constraint_0_power_limit_uw") for p in pk)
    if f[0] == "rapl" and len(f) == 1:
        vals = [rd(RAPL[p] + "/energy_uj") for p in PKGS] + [rd(DRAM[p] + "/energy_uj") for p in PKGS]
        return "ok " + " ".join(vals) + f" {rd(RAPL[0] + '/max_energy_range_uj')} {rd(DRAM[0] + '/max_energy_range_uj')}"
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
    stop = threading.Event()
    if len(sys.argv) > 3:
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
