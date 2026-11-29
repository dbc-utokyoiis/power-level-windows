"""Calibration: run each query alone from a cold state and record time and CPU use
(power and md read volume are recorded by sampler.py).

usage: venv/bin/python -I prototype/calib.py OUTDIR --queries 1-22 --config L|S0 [--reps 1] [--idle 5] [--mem 20GB]
  L : threads=56, no CPU pinning
  S0: threads=28, pinned to the 28 even-numbered logical CPUs of socket 0, memory on node 0 (numactl --membind=0)
Before each query: sync and drop the page cache (sudo), wait idle sec. Volumes stay spinning.
Workers run in a cgroup (CS2_CGROUP) whose memory.max includes the page cache.
Output (appended to OUTDIR): runs.csv, cpu.csv (cumulative CPU sec and /proc/PID/io read_bytes every 0.5 s), events.log
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cs_lib  # noqa: E402

CG = os.environ.get("CS2_CGROUP", "/sys/fs/cgroup/cs2")
PY = os.environ.get("CS2_PYTHON", f"{cs_lib.WS}/venv/bin/python")
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "worker.py")
TCK = os.sysconf("SC_CLK_TCK")
SOCK0 = ",".join(str(c) for c in range(0, 56, 2))


def sudo(*cmd):
    subprocess.run(["sudo", "-n", *cmd], stdin=subprocess.DEVNULL, check=True)


def cgroup_setup(limit):
    sudo("mkdir", "-p", CG)
    sudo("sh", "-c", f"echo {limit} > {CG}/memory.max; echo 0 > {CG}/memory.swap.max")


def cgroup_add(pid):
    sudo("sh", "-c", f"echo {pid} > {CG}/cgroup.procs")


def drop_caches():
    sudo("sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches")


def cpu_seconds(pid):
    try:
        f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
        return (int(f[11]) + int(f[12])) / TCK
    except (OSError, IndexError):
        return None


def read_bytes(pid):
    try:
        for line in open(f"/proc/{pid}/io"):
            if line.startswith("read_bytes:"):
                return int(line.split()[1])
    except OSError:
        pass
    return None


def qlist(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--queries", default="1-22")
    ap.add_argument("--config", choices=["L", "S0"], default="L")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--idle", type=float, default=5)
    ap.add_argument("--mem", default="20GB")
    ap.add_argument("--cg-limit", default="28G")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    cgroup_setup(a.cg_limit)
    evf = open(f"{a.outdir}/events.log", "a", buffering=1)

    def ev(*x):
        evf.write(f"{time.time():.3f} " + " ".join(str(y) for y in x) + "\n")

    new = not os.path.exists(f"{a.outdir}/runs.csv")
    runs = open(f"{a.outdir}/runs.csv", "a", newline="", buffering=1)
    rw = csv.writer(runs)
    if new:
        rw.writerow(["q", "rep", "config", "t_launch", "t0", "t_attach", "t_end", "dur", "rows", "hash", "vols",
                     "cpu_s", "rc"])
    cpuf = open(f"{a.outdir}/cpu.csv", "a", buffering=1)
    if new:
        cpuf.write("q,rep,config,t,cpu_s,read_bytes\n")
    for rep in range(a.reps):
        for q in qlist(a.queries):
            drop_caches()
            time.sleep(a.idle)
            if a.config == "L":
                cmd = [PY, "-I", WORKER, str(q), "--threads", "56", "--mem", a.mem]
            else:
                cmd = ["numactl", "--membind=0", PY, "-I", WORKER, str(q), "--threads", "28", "--mem", a.mem,
                       "--cpus", SOCK0]
            t_launch = time.time()
            ev("launch", q, rep, a.config)
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
            cgroup_add(p.pid)
            last = 0.0
            while p.poll() is None:
                c = cpu_seconds(p.pid)
                rb = read_bytes(p.pid)
                if c is not None:
                    last = c
                    cpuf.write(f"{q},{rep},{a.config},{time.time():.3f},{c:.2f},{rb if rb is not None else ''}\n")
                time.sleep(0.5)
            out = p.stdout.read().strip().splitlines()
            r = json.loads(out[-1]) if out and out[-1].startswith("{") else {}
            ev("end", q, rep, a.config, p.returncode)
            rw.writerow([q, rep, a.config, f"{t_launch:.3f}", r.get("t0", ""), r.get("t_attach", ""),
                         r.get("t_end", ""), f"{r['t_end'] - t_launch:.2f}" if r else "", r.get("rows", ""),
                         r.get("hash", ""), "+".join(r.get("vols", [])), f"{last:.1f}", p.returncode])
            print(f"q{q:02d} rep{rep} {a.config} rc={p.returncode} "
                  f"dur={r['t_end'] - t_launch:.1f}s cpu={last:.0f}s vols={r.get('vols')}" if r else
                  f"q{q:02d} rep{rep} {a.config} rc={p.returncode} FAILED", flush=True)


if __name__ == "__main__":
    main()
