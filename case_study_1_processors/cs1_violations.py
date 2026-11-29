"""Case Study 1: slowdown-bound violations with R_q per query as defined in Section III.
R_q of each query (tenant, idx) = its mean response time over the three runs without power control (B) on the same
trace. Violations of the eps = 0.2 sets are counted against 1.2 R_q, and also against 1.2 R^_q (per kind,
RESULTS/p3_rhat_B.json) for comparison. Energy saved against B is read from DATA_DIR/rqB_baseB_cs1.json (cs1_energy.py).
Prints the table and writes DATA_DIR/rqB_baseB_pq_cs1.json, the points of Fig. 3 (cs1_fig.py --data rqB_baseB_pq).

  python3 cs1_violations.py --res RESULTS --r3 D,D (eps 0.2 sets) --b3 D,D (B sets) --out OUT_MD [--data-dir DIR]
"""
import argparse
import csv
import glob
import json
import os
import statistics as st

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = [("T", "Off-the-shelf"), ("K2", "1.7 GHz cap"), ("K4", "1.8 GHz cap"), ("K5", "2.0 GHz cap"), ("K6", "2.2 GHz cap"),
        ("L0.2", "Load watcher"), ("W0.2", "Own-socket windows"), ("X0.2", "Power-level windows")]


def rows(d):
    return [r for f in sorted(glob.glob(d + "/queries_[A-Z].csv")) for r in csv.DictReader(open(f))]


def main():
    ap = argparse.ArgumentParser()
    for k in ("res", "r3", "b3", "out"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--data-dir", default=os.path.join(HERE, "data"), help="where the JSON rows are read and written")
    a = ap.parse_args()
    DATA = a.data_dir
    R = lambda d: os.path.join(a.res, d)  # noqa: E731
    r3, b3 = a.r3.split(","), a.b3.split(",")
    rkind = json.load(open(R("p3_rhat_B.json")))
    base = json.load(open(os.path.join(DATA, "rqB_baseB_cs1.json")))
    saved = {k: e for k, _, _, e, _ in base["load"]}
    kinds = {k: t for k, _, t, _, _ in base["load"]}
    res = {}
    for i, (d, b) in enumerate(zip(r3, b3)):
        rb = {}
        for r in rows(R(b)):
            rb.setdefault((r["tenant"], r["idx"]), []).append(float(r["response_s"]))
        assert all(len(v) == 3 for v in rb.values()), "three B runs per query"
        rq = {k: st.mean(v) for k, v in rb.items()}
        for r in rows(R(d)):
            p = r["policy"]
            if p not in dict(SPEC):
                continue
            x = res.setdefault(p, {"n": [0, 0], "kind": [0, 0], "pq": [0, 0]})
            x["n"][i] += 1
            resp = float(r["response_s"])
            x["kind"][i] += resp > 1.2 * rkind[r["query"]]
            x["pq"][i] += resp > 1.2 * rq[(r["tenant"], r["idx"])]
    L = ["| Case | Saved against B (mean) | Violation ratio, per-kind R^_q, trace 1 / 2 (mean) | Violation ratio, per-query R_q, trace 1 / 2 (mean) | Count per kind -> per query (1 / 2) |",
         "|---|--:|--:|--:|--:|"]
    fig = {"eps": 0.2, "load": [], "one": []}
    for k, lab in SPEC:
        x = res[k]
        pk = [100 * x["kind"][i] / x["n"][i] for i in range(2)]
        pq = [100 * x["pq"][i] / x["n"][i] for i in range(2)]
        L.append(f"| {lab} | {saved[k]:.1f} | {pk[0]:.2f} / {pk[1]:.2f} ({st.mean(pk):.1f}) | {pq[0]:.2f} / {pq[1]:.2f} ({st.mean(pq):.1f}) | "
                 f"{x['kind'][0]} / {x['kind'][1]} -> {x['pq'][0]} / {x['pq'][1]} |")
        fig["load"].append([k, lab, kinds[k], saved[k], st.mean(pq)])
    json.dump(fig, open(os.path.join(DATA, "rqB_baseB_pq_cs1.json"), "w"), indent=1)
    open(a.out, "w").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
