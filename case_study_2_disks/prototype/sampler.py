"""Recorder for power and I/O (run as root). Writes one CSV row every 0.5 s.

usage: sudo python3 -I sampler.py OUT.csv [--interval 0.5] [--fan-every 60]
columns: t (epoch sec), ac_w (ipmitool dcmi Instantaneous), pkg0_uj, pkg1_uj, dram0_uj, dram1_uj (cumulative RAPL
    energy; wrap-around is handled by the analysis), <md>_rs for each md device (cumulative sectors read from
    /sys/block/<md>/stat; empty if the device is missing), fan_rpm (every --fan-every sec, otherwise empty)
Stops on SIGTERM / SIGINT. Writes its PID to OUT.csv.pid.
"""
import argparse
import glob
import os
import signal
import subprocess
import sys
import threading
import time

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--interval", type=float, default=0.5)
ap.add_argument("--fan-every", type=float, default=60)
a = ap.parse_args()

RAPL = [p + "/energy_uj" for p in sorted(glob.glob("/sys/class/powercap/intel-rapl:[01]"))] + \
       [p + "/energy_uj" for p in sorted(glob.glob("/sys/class/powercap/intel-rapl:[01]:0"))]
MDS = ["md101", "md102", "md103", "md104"]
_voltsv = os.environ.get("CS2_VOLUMES", os.path.join(os.environ.get(
    "CS2_HOME", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "hdd", "volumes.tsv"))
if os.path.exists(_voltsv):
    with open(_voltsv) as _f:
        next(_f)
        MDS = [os.path.basename(_l.split("\t")[1]) for _l in _f if _l.strip()]
stop = False


def bye(*_):
    global stop
    stop = True


signal.signal(signal.SIGTERM, bye)
signal.signal(signal.SIGINT, bye)
with open(a.out + ".pid", "w") as pf:
    pf.write(f"{os.getpid()}\n")


def dcmi():
    try:
        out = subprocess.run(["ipmitool", "dcmi", "power", "reading"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, timeout=5).stdout
        for line in out.splitlines():
            if "Instantaneous" in line:
                return line.split()[-2]
    except Exception:
        pass
    return ""


def fan():
    try:
        out = subprocess.run(["ipmitool", "sdr", "type", "Fan"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, timeout=10).stdout
        rpm = [float(l.split("|")[-1].split()[0]) for l in out.splitlines() if "RPM" in l]
        return f"{sum(rpm) / len(rpm):.0f}" if rpm else ""
    except Exception:
        return ""


def mdrs(md):
    try:
        return open(f"/sys/block/{md}/stat").read().split()[2]
    except OSError:
        return ""


fan_new = []   # fan reading takes 2-3 sec: read in a separate thread and written on a later row


def fan_loop():
    while not stop:
        fan_new.append(fan())
        for _ in range(int(a.fan_every * 10)):
            if stop:
                return
            time.sleep(0.1)


threading.Thread(target=fan_loop, daemon=True).start()
with open(a.out, "w", buffering=1) as f:
    f.write("t,ac_w,pkg0_uj,pkg1_uj,dram0_uj,dram1_uj," + ",".join(f"{m}_rs" for m in MDS) + ",fan_rpm\n")
    while not stop:
        t0 = time.time()
        w = dcmi()
        r = [open(p).read().strip() for p in RAPL]
        m = [mdrs(x) for x in MDS]
        fr = fan_new.pop() if fan_new else ""
        f.write(",".join([f"{t0:.3f}", w] + r + m + [fr]) + "\n")
        time.sleep(max(0.0, a.interval - (time.time() - t0)))
