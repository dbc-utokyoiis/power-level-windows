"""Generate an arrival trace.

usage: python3 -I gen_trace.py OUT.csv --kind s1|s4 [--queries 1,3,6,...] [--n 30] [--gap 60] [--seed 1]
  s4: each query in --queries once, all arriving at 0 sec (order shuffled by --seed; --seed 0 keeps the given order)
  s1: --n queries drawn uniformly from --queries, Poisson arrivals with mean gap --gap sec (first at 0 sec)
output columns: arrival, q
"""
import argparse
import random


def qlist(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--kind", choices=["s1", "s4"], required=True)
ap.add_argument("--queries", default="1-22")
ap.add_argument("--n", type=int, default=30)
ap.add_argument("--gap", type=float, default=60)
ap.add_argument("--seed", type=int, default=1)
a = ap.parse_args()
qs = qlist(a.queries)
rng = random.Random(a.seed)
rows = []
if a.kind == "s4":
    if a.seed:
        rng.shuffle(qs)
    rows = [(0.0, q) for q in qs]
else:
    t = 0.0
    for i in range(a.n):
        rows.append((round(t, 1), rng.choice(qs)))
        t += rng.expovariate(1.0 / a.gap)
with open(a.out, "w") as f:
    f.write("arrival,q\n")
    for t, q in rows:
        f.write(f"{t},{q}\n")
print(f"{a.out}: {len(rows)} queries, last arrival {rows[-1][0]} s")
