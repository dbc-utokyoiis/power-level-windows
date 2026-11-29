"""Paired comparisons of one set of runs: every policy against a base policy of the same rep.

  python3 compare_policies.py RESULT_DIR [--base T] [--pairs W0.2:F0.2,N:K3] [--json OUT.json]

Reads runs_summary.csv (analyze_stream.py --csv). For each policy: AC and RAPL energy as the mean of the per-rep %
differences against the base policy of the same rep, with a 95 % t interval (n = reps); the over-eps counts summed
over the reps (columns over_<eps>); mean and max slowdown. --pairs adds A against B for chosen pairs.
"""
import argparse
import csv
import json
import os
import statistics as st

T95 = {2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262}


def ci(xs):
    m = st.mean(xs)
    h = T95[len(xs)] * st.stdev(xs) / len(xs) ** 0.5 if len(xs) > 1 else float("nan")
    return m, h


def pct(runs, a, b, key, reps):
    return [100 * (float(runs[(a, r)][key]) / float(runs[(b, r)][key]) - 1) for r in reps
            if (a, r) in runs and (b, r) in runs and float(runs[(b, r)][key]) > 0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--base", default="T")
    ap.add_argument("--pairs", default="")
    ap.add_argument("--json")
    a = ap.parse_args()
    rows = list(csv.DictReader(open(os.path.join(a.dir, "runs_summary.csv"))))
    runs = {(r["policy"], r["rep"]): r for r in rows}
    reps = sorted({r["rep"] for r in rows}, key=int)
    pols = sorted({r["policy"] for r in rows}, key=lambda p: (p != a.base, p))
    overs = [k for k in rows[0] if k.startswith("over_")]
    out = {"dir": a.dir, "base": a.base, "reps": len(reps), "policies": {}, "pairs": {}}
    print(f"== {a.dir} (base {a.base}, {len(reps)} reps)")
    for p in pols:
        rs = [runs[(p, r)] for r in reps if (p, r) in runs]
        d_ac, d_rp = pct(runs, p, a.base, "e_ac_j", reps), pct(runs, p, a.base, "e_rapl_j", reps)
        rec = {"ac_kj": st.mean(float(r["e_ac_j"]) for r in rs) / 1e3,
               "rapl_kj": st.mean(float(r["e_rapl_j"]) for r in rs) / 1e3,
               "d_ac": ci(d_ac) if len(d_ac) > 1 else None, "d_rapl": ci(d_rp) if len(d_rp) > 1 else None,
               "over": {k[5:]: sum(int(r[k]) for r in rs) for k in overs},
               "over_per_rep": {k[5:]: [int(r[k]) for r in rs] for k in overs},
               "mean_slow": st.mean(float(r["mean_slow"]) for r in rs),
               "max_slow": max(float(r["max_slow"]) for r in rs), "n_reps": len(rs)}
        out["policies"][p] = rec
        f = lambda x: f"{x[0]:+5.1f} ± {x[1]:4.1f}%" if x else "    —        "
        print(f"  {p:6} AC {rec['ac_kj']:6.2f} kJ {f(rec['d_ac'])}  RAPL {rec['rapl_kj']:6.2f} kJ {f(rec['d_rapl'])}  "
              f"slow {rec['mean_slow']:.2f}/{rec['max_slow']:.2f}  over " +
              " ".join(f"ε{e}:{v}{rec['over_per_rep'][e]}" for e, v in rec["over"].items()))
    for pair in filter(None, a.pairs.split(",")):
        x, y = pair.split(":")
        d_ac, d_rp = pct(runs, x, y, "e_ac_j", reps), pct(runs, x, y, "e_rapl_j", reps)
        if len(d_rp) < 2:
            print(f"  {x} vs {y}: fewer than 2 paired reps")
            continue
        out["pairs"][pair] = {"d_ac": ci(d_ac), "d_rapl": ci(d_rp)}
        print(f"  {x} vs {y}: AC {ci(d_ac)[0]:+.1f} ± {ci(d_ac)[1]:.1f}%  RAPL {ci(d_rp)[0]:+.1f} ± {ci(d_rp)[1]:.1f}%")
    if a.json:
        json.dump(out, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
