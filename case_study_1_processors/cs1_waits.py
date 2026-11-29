"""Case Study 1: of the queries over the bound under Power-level windows (policy X0.2), the share that ran at the highest
level (os/dyn) and had waited behind earlier queries (response time minus execution time above 20 ms).
R_q per query as in cs1_violations.py: the mean response time of the query over the three runs without power control
on the same trace.

  python3 cs1_waits.py --res RESULTS --r3 D,D (eps 0.2 sets) --b3 D,D (B sets) [--policy X0.2] [--eps 0.2] [--wait 0.02]
"""
import argparse
import csv
import glob
import os
import statistics as st


def rows(d):
    return [r for f in sorted(glob.glob(d + "/queries_[A-Z].csv")) for r in csv.DictReader(open(f))]


def main():
    ap = argparse.ArgumentParser()
    for k in ("res", "r3", "b3"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--policy", default="X0.2")
    ap.add_argument("--eps", type=float, default=0.2)
    ap.add_argument("--wait", type=float, default=0.02, help="seconds of waiting that count as a wait")
    ap.add_argument("--top", default="os/dyn", help="name of the highest level")
    a = ap.parse_args()
    R = lambda d: os.path.join(a.res, d)  # noqa: E731
    over = waited = 0
    for d, b in zip(a.r3.split(","), a.b3.split(",")):
        rb = {}
        for r in rows(R(b)):
            rb.setdefault((r["tenant"], r["idx"]), []).append(float(r["response_s"]))
        rq = {k: st.mean(v) for k, v in rb.items()}
        o = w = 0
        for r in rows(R(d)):
            if r["policy"] != a.policy or float(r["response_s"]) <= (1 + a.eps) * rq[(r["tenant"], r["idx"])]:
                continue
            o += 1
            w += r["level_name"] == a.top and float(r["response_s"]) - float(r["exec_s"]) > a.wait
        print(f"{d}: {o} over the bound, {w} of them at the highest level after a wait")
        over, waited = over + o, waited + w
    print(f"total: {waited} of {over} ({100 * waited / over:.0f}%)")


if __name__ == "__main__":
    main()
