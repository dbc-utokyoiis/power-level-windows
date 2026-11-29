"""Single-query sweep of DuckDB over frequency settings (run by run_policy.sh), and "mkdb" to build the micro-query database.

Data: a DuckDB file attached read only (--db: TPC-H, or the micro tables that "mkdb" writes from micro/setup.sql; the
blocks stay in DuckDB's buffer pool after the warm-up), or the in-memory tables that an SQL file creates (--setup).
Settings go through freqd.py (root) over two FIFOs; RAPL (all packages, package and DRAM) is read the same way.
The query runs on socket 0 only (run_policy.sh binds the process to node 0); the other sockets stay idle.

  sweep  for each round, CONFIG and QUERY: one warm-up (its result hash is kept), then the query back to back
         for SEG seconds (at least 3 times). Idle segments (IDLE seconds, the state found at start) open and
         close the run.
  mkdb   write the tables of --setup into the DuckDB file --db (once; then sweep with --db)
CONFIG = F/T[/U]
  F   os (the state found at start: intel_pstate + HWP, powersave, EPP as the OS left it) |
      turbo (performance governor, turbo on) |
      KHZ (performance governor, min = max = KHZ on every CPU: a fixed frequency) |
      cKHZ (powersave governor, max = KHZ on every CPU: a cap; HWP picks the frequency below it) |
      perf (performance governor on socket 0's CPUs only, full range)
      followed by modifiers joined by "+", applied to socket 0's CPUs (both HT siblings): fminKHZ (floor),
      eppNAME, epbN, cmaxK (cpuidle states deeper than K disabled), e.g. os+epb15, perf+cmax1 (see make_levels.py)
  T   N   N physical cores of socket 0 (one thread each)       Nh   N logical CPUs of socket 0 (HT pairs)
  U   dyn (initial range) | LO-HI in kHz of package 0's uncore, e.g. 1200000-1200000 (other packages untouched)
Outputs (in --out): segments.csv and events.txt ("UNIX_TIME kind label"), which summarize.py joins with the
power log of powersample.py (RAPL, BMC DCMI and SDR).
"""
import argparse
import csv
import hashlib
import os
import resource
import time

import duckdb

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_levels import parse_f  # noqa: E402

SYS = "/sys/devices/system/cpu"


class Freqd:
    def __init__(self, cmd, ack):
        self.cmd = open(cmd, "w", buffering=1)
        self.ack = open(ack)

    def __call__(self, line):
        self.cmd.write(line + "\n")
        out = self.ack.readline().strip()
        if not out.startswith("ok"):
            raise RuntimeError(f"freqd: {line} -> {out}")
        return out

    def rapl(self):
        return tuple(int(x) for x in self("rapl").split()[1:])


def rapl_diff(r0, r1):
    """Energy [uJ] (pkg0..pkgN, dram0..dramN) between two rapl() readings; the counters wrap."""
    n = (len(r0) - 2) // 2
    pmax, dmax = r0[-2], r0[-1]
    return tuple((b - a) % m for a, b, m in zip(r0[:2 * n], r1[:2 * n], [pmax] * n + [dmax] * n))


def topology():
    """{package: [[cpu, sibling], ...]} with cores in order of their first CPU."""
    pk = {}
    seen = set()
    for c in sorted(int(d[3:]) for d in os.listdir(SYS) if d[3:].isdigit() and d.startswith("cpu")):
        if c in seen:
            continue
        sib = []
        for part in open(f"{SYS}/cpu{c}/topology/thread_siblings_list").read().strip().split(","):
            lo, _, hi = part.partition("-")
            sib += range(int(lo), int(hi or lo) + 1)
        seen.update(sib)
        pk.setdefault(int(open(f"{SYS}/cpu{c}/topology/physical_package_id").read()), []).append(sorted(sib))
    return pk


TOPO = topology()


def cpuset(tok):
    """Threads and CPU set for a T token (see the module docstring)."""
    ht, two = tok.endswith("h"), "x" in tok
    n = int(tok.rstrip("hx"))
    per = [n // 2, n - n // 2] if two else [n]
    cpus = []
    for p, k in zip(sorted(TOPO), per):
        cores = TOPO[p]
        if ht:
            if k % 2 or k // 2 > len(cores):
                raise ValueError(tok)
            cpus += [c for core in cores[:k // 2] for c in core]
        else:
            if k > len(cores):
                raise ValueError(tok)
            cpus += [core[0] for core in cores[:k]]
    return n, sorted(cpus)


def pin_all_threads(cpus):
    for tid in os.listdir("/proc/self/task"):
        try:
            os.sched_setaffinity(int(tid), cpus)
        except OSError:  # a thread that has just exited
            pass


S0 = ",".join(str(c) for core in TOPO[0] for c in core)  # socket 0's CPUs, both siblings


def apply_config(fq, con, cfg):
    f, t, *rest = cfg.split("/")
    u = rest[0] if rest else "dyn"
    f, mods = parse_f(f)
    fq("reset")
    if f == "turbo":
        fq("gov performance")
        fq("turbo on")
    elif f == "perf":
        fq(f"gov performance {S0}")
    elif f.startswith("c"):
        fq(f"fmax {int(f[1:])}")
    elif f != "os":
        fq(f"freq {int(f)}")
    if "fmin" in mods:
        fq(f"fmin {mods['fmin']} {S0}")
    for key in ("epp", "epb", "cmax"):
        if key in mods:
            fq(f"{key} {mods[key]} {S0}")
    if "uo" in mods:  # the other packages' uncore range
        lo, hi = mods["uo"].split("-")
        for p in sorted(TOPO)[1:]:
            fq(f"uncore {lo} {hi} {p}")
    if u != "dyn":
        lo, hi = u.split("-")
        fq(f"uncore {lo} {hi} 0")
    n, cpus = cpuset(t)
    con.execute(f"SET threads={n}")
    pin_all_threads(cpus)
    return cpus, fq("state")[3:]


def mark(out, kind, label):
    with open(os.path.join(out, "events.txt"), "a") as f:
        f.write(f"{time.time():.6f} {kind} {label}\n")


def result_hash(rows):
    def norm(v):
        return f"{v:.9g}" if isinstance(v, float) else repr(v)
    return hashlib.sha1(repr([[norm(v) for v in r] for r in rows]).encode()).hexdigest()[:12]


def open_db(a):
    con = duckdb.connect(":memory:")
    con.execute(f"SET memory_limit='{a.memory_limit}'")
    con.execute(f"SET temp_directory='{a.temp_dir}'")
    con.execute(f"SET threads={a.load_threads}")
    pin_all_threads(cpuset(str(a.load_threads))[1])
    t = time.time()
    if a.db:
        con.execute(f"ATTACH '{a.db}' AS db (READ_ONLY)")
        con.execute("USE db")
    else:
        sql = "".join(l for l in open(a.setup) if not l.lstrip().startswith("--"))
        for stmt in sql.split(";"):
            if stmt.strip():
                con.execute(stmt)
    return con, time.time() - t


def queries(qdir, names):
    names = [f"q{int(n):02d}" if n.isdigit() else n for n in names]
    return {n: open(os.path.join(qdir, n + ".sql")).read() for n in names}


def usage():
    r = resource.getrusage(resource.RUSAGE_SELF)
    return r.ru_minflt, r.ru_majflt


NPKG = len(TOPO)
FIELDS = (["round", "config", "query", "cpus", "state", "t0", "t1", "runs", "mean_s", "min_s"]
          + [f"pkg{i}_uj" for i in range(NPKG)] + [f"dram{i}_uj" for i in range(NPKG)]
          + ["minflt", "majflt", "hash", "temp_bytes"])


def sweep(a, fq):
    con, load_s = open_db(a)
    print(f"load {load_s:.1f}s", flush=True)
    qs = queries(a.qdir, a.queries)
    path = os.path.join(a.out, "segments.csv")
    with open(path, "w", newline="") as f:
        csv.DictWriter(f, FIELDS).writeheader()

    def seg(rnd, cfg, q, cpus, st, r0, r1, t0, t1, lat, u0, u1, h=""):
        e = rapl_diff(r0, r1)
        tmp = con.execute("SELECT coalesce(sum(size), 0) FROM duckdb_temporary_files()").fetchone()[0]
        row = {"round": rnd, "config": cfg, "query": q, "cpus": len(cpus), "state": st,
               "t0": f"{t0:.6f}", "t1": f"{t1:.6f}", "runs": len(lat),
               "mean_s": f"{sum(lat) / len(lat):.5f}" if lat else "", "min_s": f"{min(lat):.5f}" if lat else "",
               **{f"pkg{i}_uj": e[i] for i in range(NPKG)}, **{f"dram{i}_uj": e[NPKG + i] for i in range(NPKG)},
               "minflt": u1[0] - u0[0], "majflt": u1[1] - u0[1], "hash": h, "temp_bytes": tmp}
        with open(path, "a", newline="") as f:
            csv.DictWriter(f, FIELDS).writerow(row)

    def idle(label):
        fq("reset")
        time.sleep(2)
        mark(a.out, "start", label)
        r0, t0, u0 = fq.rapl(), time.time(), usage()
        time.sleep(a.idle)
        r1, t1, u1 = fq.rapl(), time.time(), usage()
        mark(a.out, "end", label)
        seg(0, "idle", label, [], fq("state")[3:], r0, r1, t0, t1, [], u0, u1)

    idle("idle_open")
    hashes = {}
    for rnd in range(1, a.rounds + 1):
        for cfg in a.configs:
            cpus, st = apply_config(fq, con, cfg)
            mark(a.out, "config", f"{rnd}|{cfg}|{st}")
            time.sleep(1)
            for q, sql in qs.items():
                h = result_hash(con.execute(sql).fetchall())  # warm-up
                if hashes.setdefault(q, h) != h:
                    print(f"RESULT MISMATCH {q} {cfg}: {h} vs {hashes[q]}", flush=True)
                lat = []
                mark(a.out, "start", f"{rnd}|{cfg}|{q}")
                r0, t0, u0 = fq.rapl(), time.time(), usage()
                while time.time() - t0 < a.seg or len(lat) < 3:
                    s = time.perf_counter()
                    con.execute(sql).fetchall()
                    lat.append(time.perf_counter() - s)
                t1, r1, u1 = time.time(), fq.rapl(), usage()
                mark(a.out, "end", f"{rnd}|{cfg}|{q}")
                seg(rnd, cfg, q, cpus, st, r0, r1, t0, t1, lat, u0, u1, h)
                e = sum(rapl_diff(r0, r1)) / 1e6 / len(lat)
                print(f"{rnd} {cfg:34} {q:6} runs={len(lat):4d} mean={sum(lat) / len(lat):.4f}s "
                      f"E={e:.1f}J/q", flush=True)
    idle("idle_close")


def mkdb(a):
    if os.path.exists(a.db):
        raise SystemExit(f"{a.db} exists")
    con = duckdb.connect(a.db)
    con.execute(f"SET threads={a.load_threads}")
    con.execute(f"SET memory_limit='{a.memory_limit}'")
    con.execute(f"SET temp_directory='{a.temp_dir}'")
    t = time.time()
    sql = "".join(l for l in open(a.setup) if not l.lstrip().startswith("--"))
    for stmt in sql.split(";"):
        if stmt.strip():
            con.execute(stmt)
    con.execute("CHECKPOINT")
    con.close()
    print(f"mkdb {a.db} {time.time() - t:.1f}s {os.path.getsize(a.db) / 2**30:.1f} GiB", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["sweep", "mkdb"])
    ap.add_argument("--cmd")
    ap.add_argument("--ack")
    ap.add_argument("--out")
    ap.add_argument("--qdir")
    ap.add_argument("--queries", default="", help="TPC-H query numbers, or file stems in --qdir")
    ap.add_argument("--db", default="", help="DuckDB file attached read only (TPC-H)")
    ap.add_argument("--setup", default="", help="SQL file that creates in-memory tables instead of --db")
    ap.add_argument("--configs", default="os/16")
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--seg", type=float, default=6)
    ap.add_argument("--idle", type=float, default=30)
    ap.add_argument("--memory-limit", default="300GB")
    ap.add_argument("--temp-dir", required=True)
    ap.add_argument("--load-threads", type=int, default=16, help="threads (socket 0's cores) for loading / mkdb")
    a = ap.parse_args()
    if a.mode == "mkdb":
        if not (a.db and a.setup):
            ap.error("mkdb needs --db and --setup")
        mkdb(a)
        return
    if not (a.cmd and a.ack and a.out and a.qdir and a.queries):
        ap.error("sweep needs --cmd --ack --out --qdir --queries")
    if bool(a.db) == bool(a.setup):
        ap.error("give exactly one of --db and --setup")
    a.queries = a.queries.split(",")
    a.configs = a.configs.split(",")
    for cfg in a.configs:  # fail early on a malformed config
        cpuset(cfg.split("/")[1])
    fq = Freqd(a.cmd, a.ack)
    try:
        sweep(a, fq)
    finally:
        fq("reset")


if __name__ == "__main__":
    main()
