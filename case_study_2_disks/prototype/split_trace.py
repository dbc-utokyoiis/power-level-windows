"""Assign the queries of a trace to two tenants.

usage: python3 -I split_trace.py TRACE.csv
  TRACE.csv is written by gen_trace.py (columns arrival, q). Writes, next to it:
  TRACE_x28.csv    the same rows with a column dims (v1 for even positions, v4 for odd positions);
  TRACE_x28_A.csv  the even positions (tenant A, dimension tables on v1), with the original position in orig;
  TRACE_x28_B.csv  the odd positions (tenant B, dimension tables on v4).
"""
import csv
import sys

src = sys.argv[1]
base = src[:-4] if src.endswith(".csv") else src
rows = list(csv.DictReader(open(src)))
with open(base + "_x28.csv", "w") as f:
    f.write("arrival,q,dims\n")
    for i, r in enumerate(rows):
        f.write(f"{r['arrival']},{r['q']},{'v1' if i % 2 == 0 else 'v4'}\n")
for name, parity, vol in (("A", 0, "v1"), ("B", 1, "v4")):
    with open(f"{base}_x28_{name}.csv", "w") as f:
        f.write("arrival,q,orig,dims\n")
        for i, r in enumerate(rows):
            if i % 2 == parity:
                f.write(f"{r['arrival']},{r['q']},{i},{vol}\n")
