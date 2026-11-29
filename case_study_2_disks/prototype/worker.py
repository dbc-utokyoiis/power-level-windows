"""Run one TPC-H query in one DuckDB process.

usage: venv/bin/python -I worker.py Q --threads N [--mem 20GB] [--tmp DIR] [--cpus 0-55]
  --cpus pins this process (and its DuckDB threads) to the given CPUs (os.sched_setaffinity).
  Memory-node pinning is done by the parent with numactl.
Prints one JSON line: {"q", "vols", "t0" (start), "t_attach" (after ATTACH), "t_end", "rows", "hash", "pid", ...}
"""
import argparse
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cs_lib  # noqa: E402


def cpulist(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("q", type=int)
    ap.add_argument("--threads", type=int, default=56)
    ap.add_argument("--mem", default="20GB")
    ap.add_argument("--tmp", default=f"{cs_lib.WS}/tmp")
    ap.add_argument("--cpus", default="")
    a = ap.parse_args()
    t0 = time.time()
    if a.cpus:
        os.sched_setaffinity(0, cpulist(a.cpus))
    import duckdb
    vols = cs_lib.load_volumes()
    sql = cs_lib.query_sql(a.q)
    need = cs_lib.query_vols(sql)
    con = duckdb.connect()
    for line in cs_lib.init_sql(need, vols, a.threads, a.mem, a.tmp):
        con.execute(line)
    t_attach = time.time()
    rows = con.execute(sql).fetchall()
    t_end = time.time()
    h = hashlib.md5(repr(rows).encode()).hexdigest()[:12]
    print(json.dumps({"q": a.q, "vols": need, "t0": t0, "t_attach": t_attach, "t_end": t_end,
                      "rows": len(rows), "hash": h, "pid": os.getpid(), "threads": a.threads, "cpus": a.cpus}),
          flush=True)


if __name__ == "__main__":
    main()
