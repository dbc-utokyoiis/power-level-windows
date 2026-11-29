"""Results of one set of runs (stream.py): AC and RAPL energy per run, and queries over the bound.

  python3 analyze_stream.py RESULT_DIR [--eps 0.2,0.5] [--lag 1.0] [--md OUT.md] [--csv OUT.csv]
                            [--ref T] [--base T]
--ref: the policy whose runs give the per-kind reference time (default T; if the set has no such runs, its first
policy). --base: the policy the energies are compared with (default T).

Per run: AC energy = DCMI power (power.csv) integrated over [t0 + lag, t1 + lag] (DCMI follows a change in about
1-1.5 s); RAPL energy of all packages (runs.csv, from freqd). Energies are compared with the T run of the same
repetition (paired), then averaged over repetitions (min and max shown).
Per query: R_q = the mean execution time of that query type in the --ref runs (measured, not the profile);
response = end - arrival (includes waits behind earlier queries and at the gate); over eps when
response > (1 + eps) R_q.
"""
import argparse
import sys
import csv
import glob
import os
import statistics as st
from collections import defaultdict


def integrate(power, a, b):
    pts = [(t, w) for t, w in power if a <= t <= b]
    if len(pts) < 2:
        return float("nan")
    e = sum((t1 - t0) * w0 for (t0, w0), (t1, _) in zip(pts, pts[1:]))
    return e * (b - a) / (pts[-1][0] - pts[0][0])  # scale to the exact window


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--eps", default="0.2,0.5")
    ap.add_argument("--lag", type=float, default=1.0)
    ap.add_argument("--md")
    ap.add_argument("--csv")
    ap.add_argument("--ref", default="T")
    ap.add_argument("--base", default="T")
    a = ap.parse_args()
    eps_list = [float(x) for x in a.eps.split(",")]
    power = []
    for r in csv.DictReader(open(os.path.join(a.dir, "power.csv"))):
        if r.get("dcmi_cur"):
            power.append((float(r["t_unix"]), float(r["dcmi_cur"])))
    # one tenant: runs.csv / queries.csv; several (stream2): runs_A.csv ... (only one of them has RAPL)
    runs, qs = [], []
    for f in sorted(glob.glob(os.path.join(a.dir, "runs*.csv"))):
        runs += list(csv.DictReader(open(f)))
    for f in sorted(glob.glob(os.path.join(a.dir, "queries*.csv"))):
        qs += list(csv.DictReader(open(f)))
    best = {}
    for r in runs:  # per (policy, rep), keep the row with RAPL
        k = (r["policy"], r["rep"])
        has = any(r[c] for c in r if c.endswith("_uj"))
        if k not in best or has:
            best[k] = r
    runs = list(best.values())

    rq = defaultdict(list)
    for r in qs:
        if r["policy"] == a.ref:
            rq[r["query"]].append(float(r["exec_s"]))
    rq = {q: st.mean(v) for q, v in rq.items()}
    if not rq:  # a set without the reference policy: use its first policy
        ref = next(r["policy"] for r in qs)
        print(f"note: no {a.ref} runs; the reference is {ref}", file=sys.stderr)
        for r in qs:
            if r["policy"] == ref:
                rq.setdefault(r["query"], []).append(float(r["exec_s"]))
        rq = {q: st.mean(v) for q, v in rq.items()}

    per = {}
    for r in runs:
        t0, t1 = float(r["t0"]), float(r["t1"])
        e_ac = integrate(power, t0 + a.lag, t1 + a.lag)
        e_rapl = sum(int(r[k]) for k in r if k.endswith("_uj") and r[k]) / 1e6
        rows = [x for x in qs if x["policy"] == r["policy"] and x["rep"] == r["rep"]]
        slow = [float(x["response_s"]) / rq[x["query"]] for x in rows]
        per[(r["policy"], r["rep"])] = {
            "e_ac": e_ac, "e_rapl": e_rapl, "secs": t1 - t0, "n": len(rows),
            "over": {e: sum(s > 1 + e for s in slow) for e in eps_list},
            "mean_slow": st.mean(slow), "max_slow": max(slow),
            "levels": defaultdict(int, {}),
            # the part of the AC input that RAPL does not see, and the AC just before the run (its starting state)
            "nonrapl_w": (e_ac - e_rapl) / (t1 - t0),
            "pre_ac_w": (st.mean(w for t, w in power if t0 - 5 + a.lag <= t <= t0 + a.lag)
                         if any(t0 - 5 + a.lag <= t <= t0 + a.lag for t, _ in power) else float("nan")),
        }
        for x in rows:
            per[(r["policy"], r["rep"])]["levels"][x["level_name"]] += 1

    policies = sorted({p for p, _ in per}, key=lambda p: (p != a.base, p))
    B = a.base
    reps = sorted({rp for _, rp in per})
    out = ["| policy | AC [kJ] | AC vs base | RAPL [kJ] | RAPL vs base | AC−RAPL [W] | AC before [W] | mean slow | max slow | "
           + " | ".join(f"over ε={e} (of n)" for e in eps_list) + " | levels used |",
           "|---|--:|--:|--:|--:|--:|--:|--:|--:|" + "--:|" * len(eps_list) + "---|"]
    rows_csv = []
    for p in policies:
        rs = [per[(p, rp)] for rp in reps if (p, rp) in per]
        d_ac = [100 * (per[(p, rp)]["e_ac"] / per[(B, rp)]["e_ac"] - 1) for rp in reps if (p, rp) in per and (B, rp) in per]
        d_rp = [100 * (per[(p, rp)]["e_rapl"] / per[(B, rp)]["e_rapl"] - 1) for rp in reps
                if (p, rp) in per and (B, rp) in per and per[(B, rp)]["e_rapl"] > 0]
        lv = defaultdict(int)
        for r in rs:
            for k, v in r["levels"].items():
                lv[k] += v
        rng = lambda xs: f"{st.mean(xs):+.1f}% ({min(xs):+.1f}..{max(xs):+.1f})" if xs else ""
        out.append(f"| {p} | {st.mean(r['e_ac'] for r in rs) / 1e3:.1f} | {rng(d_ac)} | {st.mean(r['e_rapl'] for r in rs) / 1e3:.1f} "
                   f"| {rng(d_rp)} | {st.mean(r['nonrapl_w'] for r in rs):.0f} | {st.mean(r['pre_ac_w'] for r in rs):.0f} "
                   f"| {st.mean(r['mean_slow'] for r in rs):.2f} | {max(r['max_slow'] for r in rs):.2f} | "
                   + " | ".join(f"{st.mean(r['over'][e] for r in rs):.1f} (of {rs[0]['n']})" for e in eps_list)
                   + " | " + ", ".join(f"{k}:{v}" for k, v in sorted(lv.items())) + " |")
        for rp in reps:
            if (p, rp) in per:
                r = per[(p, rp)]
                rows_csv.append({"policy": p, "rep": rp, "secs": round(r["secs"], 2), "e_ac_j": round(r["e_ac"], 1),
                                 "e_rapl_j": round(r["e_rapl"], 1), "nonrapl_w": round(r["nonrapl_w"], 1),
                                 "pre_ac_w": round(r["pre_ac_w"], 1), "mean_slow": round(r["mean_slow"], 3),
                                 "max_slow": round(r["max_slow"], 3),
                                 **{f"over_{e}": r["over"][e] for e in eps_list}})
    text = f"R_q ({a.ref} runs), energy vs {B}: " + ", ".join(f"{q} {t:.3f}s" for q, t in sorted(rq.items())) + "\n\n" + "\n".join(out)
    print(text)
    if a.md:
        open(a.md, "w").write(text + "\n")
    if a.csv and rows_csv:
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, list(rows_csv[0]))
            w.writeheader()
            w.writerows(rows_csv)


if __name__ == "__main__":
    main()
