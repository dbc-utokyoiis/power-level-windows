"""Generate TPC-H with the DuckDB tpch extension and copy each table group to a DB file on its volume.

usage: venv/bin/python gen_split.py SF [THREADS]
  1. dbgen creates all tables in $CS2_DATA/v3/staging/sf{SF}_all.duckdb (temp in the same directory).
  2. v1 = 6 dimension tables (nation, region, part, partsupp, supplier, customer), v2 = orders, v3 = lineitem:
     CREATE TABLE ... AS FROM into $CS2_DATA/vN/sf{SF}_{dims,orders,lineitem}.duckdb (keeps the dbgen row order).
  3. Print row counts per table and file sizes.
Each step is skipped if its output already exists.
"""
import os
import sys
import time

import duckdb

sf = int(sys.argv[1])
threads = int(sys.argv[2]) if len(sys.argv) > 2 else 28
DATA = os.environ.get("CS2_DATA", "/mnt/cs2")
stage = f"{DATA}/v3/staging"
gen_db = f"{stage}/sf{sf}_all.duckdb"
tmp = f"{stage}/tmp"
groups = {
    "dims": (f"{DATA}/v1", ["nation", "region", "part", "partsupp", "supplier", "customer"]),
    "orders": (f"{DATA}/v2", ["orders"]),
    "lineitem": (f"{DATA}/v3", ["lineitem"]),
}
os.makedirs(tmp, exist_ok=True)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def setup(con):
    con.execute(f"SET threads={threads}")
    con.execute("SET memory_limit='64GB'")
    con.execute(f"SET temp_directory='{tmp}'")


if not os.path.exists(gen_db):
    log(f"dbgen sf={sf} -> {gen_db}")
    con = duckdb.connect(gen_db + ".part")
    setup(con)
    con.execute("INSTALL tpch")
    con.execute("LOAD tpch")
    t = time.time()
    con.execute(f"CALL dbgen(sf={sf})")
    con.execute("CHECKPOINT")
    con.close()
    os.rename(gen_db + ".part", gen_db)
    log(f"dbgen done {time.time() - t:.0f}s, {os.path.getsize(gen_db) / 2**30:.1f} GiB")

for name, (vol, tables) in groups.items():
    dst = f"{vol}/sf{sf}_{name}.duckdb"
    if os.path.exists(dst):
        log(f"skip {dst}")
        continue
    log(f"copy {tables} -> {dst}")
    t = time.time()
    con = duckdb.connect(dst + ".part")
    setup(con)
    con.execute("SET preserve_insertion_order=true")
    con.execute(f"ATTACH '{gen_db}' AS src (READ_ONLY)")
    for tb in tables:
        con.execute(f"CREATE TABLE {tb} AS FROM src.{tb}")
    con.execute("CHECKPOINT")
    con.close()
    os.rename(dst + ".part", dst)
    log(f"copied {time.time() - t:.0f}s, {os.path.getsize(dst) / 2**30:.1f} GiB")

con = duckdb.connect()
for name, (vol, tables) in groups.items():
    dst = f"{vol}/sf{sf}_{name}.duckdb"
    con.execute(f"ATTACH '{dst}' AS {name} (READ_ONLY)")
    for tb in tables:
        n = con.execute(f"SELECT count(*) FROM {name}.{tb}").fetchone()[0]
        log(f"{name}.{tb}: {n} rows")
    log(f"{dst}: {os.path.getsize(dst) / 2**30:.1f} GiB")
