"""Case Study 1: energy saved against the runs without power control (B), and violation counts per policy.
Energy saved against B = 1 - E(case) / E(B), with E the mean RAPL energy [J] of the case's runs on one trace
(runs_summary.csv, e_rapl_j) and E(B) the mean of the B runs (static policy K7) on the same trace. The cases and B run
in different sets on the same schedules, so these are ratios of means, not paired differences. Violations: response
> (1 + eps) R^_q with the per-kind R^_q in RESULTS/p3_rhat_B.json. The paired difference against Off-the-shelf of
the same set (compare.json) is printed next to it.

  python3 cs1_energy.py --res RESULTS --r3 D,D (eps 0.2 sets) --b3 D,D (B sets) [--e3 D,D (eps 0.5 sets)] --out OUT_MD
                        [--data-dir DIR]
Writes DIR/rqB_baseB_cs1.json (and rqB_e05_baseB_cs1.json with --e3), the input of cs1_violations.py and cs1_fig.py.
"""
import argparse
import csv
import glob
import json
import os
import statistics as st

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = [("T", "Off-the-shelf", "static"), ("K2", "1.7 GHz cap", "static"), ("K4", "1.8 GHz cap", "static"), ("K5", "2.0 GHz cap", "static"),
        ("K6", "2.2 GHz cap", "static"), ("L", "Load watcher", "cmp"), ("W", "Own-socket windows", "win2"), ("X", "Power-level windows", "win")]
FIGKEY = {"L": "L0.2", "W": "W0.2", "X": "X0.2"}


def e_mean(d, pol):
    v = [float(r["e_rapl_j"]) for r in csv.DictReader(open(d + "/runs_summary.csv")) if r["policy"] == pol]
    assert v, (d, pol)
    return st.mean(v)


def over(d, pol, ref, eps):
    return sum(1 for f in glob.glob(d + "/queries_[A-Z].csv") for r in csv.DictReader(open(f))
               if r["policy"] == pol and float(r["response_s"]) > (1 + eps) * ref[r["query"]])


def paired_t(d, pol):
    return 0.0 if pol == "T" else -json.load(open(d + "/compare.json"))["policies"][pol]["d_rapl"][0]


def main():
    ap = argparse.ArgumentParser()
    for k in ("res", "r3", "b3", "out"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--e3", default=None, help="the eps 0.5 sets (optional)")
    ap.add_argument("--data-dir", default=os.path.join(HERE, "data"), help="where the JSON rows are written")
    a = ap.parse_args()
    DATA = a.data_dir
    R = lambda d: os.path.join(a.res, d)  # noqa: E731
    rb = json.load(open(R("p3_rhat_B.json")))
    r3, e3, b3 = a.r3.split(","), (a.e3.split(",") if a.e3 else None), a.b3.split(",")
    eB = [e_mean(R(d), "K7") for d in b3]
    L = ["## Energy saved against the runs without power control (B)", "",
         "Saved against B = 1 - E(case) / E(B), E = mean RAPL energy of the runs on the same trace (different sets, same "
         "schedules; not paired). Against Off-the-shelf: mean paired difference within the set. Violations against the "
         "per-kind R^_q (trace 1 / 2).", "",
         f"Mean RAPL energy of the B runs: trace 1 {eB[0] / 1000:.2f} kJ, trace 2 {eB[1] / 1000:.2f} kJ (`{b3[0]}`, `{b3[1]}`).", ""]
    for eps, label in ((0.2, "eps = 0.2"), (0.5, "eps = 0.5")):
        if eps == 0.5 and e3 is None:
            continue
        rows, fig = [], {"eps": eps, "load": [], "one": []}
        L += [f"### {label}", "", "| Case | Saved against B (trace 1 / 2, mean) | Saved against Off-the-shelf (1 / 2, mean) | Violations (1 / 2) |", "|---|--:|--:|--:|"]
        for key, lab, kind in SPEC:
            if key in ("L", "W", "X"):
                pol = key + ("0.2" if eps == 0.2 else "0.5")
                ds = r3 if eps == 0.2 else e3
            else:
                pol = key
                ds = r3 if (eps == 0.2 or key != "T") else e3
            sB = [100 * (1 - e_mean(R(d), pol) / eB[i]) for i, d in enumerate(ds)]
            sT = [paired_t(R(d), pol) for d in ds]
            ov = [over(R(d), pol, rb, eps) for d in ds]
            L.append(f"| {lab} ({pol}) | {sB[0]:.1f} / {sB[1]:.1f} ({st.mean(sB):.1f}) | {sT[0]:.1f} / {sT[1]:.1f} ({st.mean(sT):.1f}) | {ov[0]} / {ov[1]} |")
            fig["load"].append([FIGKEY.get(key, key), lab, kind, st.mean(sB), 100 * sum(ov) / 2400])
            rows.append((key, sB, sT, ov))
        # the numbers the text uses
        g = {k: (sB, sT, ov) for k, sB, sT, ov in rows}
        x6 = [100 * (1 - (1 - g["X"][0][i] / 100) / (1 - g["K6"][0][i] / 100)) for i in range(2)]
        x5 = [100 * (1 - (1 - g["X"][0][i] / 100) / (1 - g["K5"][0][i] / 100)) for i in range(2)]
        L += ["", f"Power-level windows against the 2.2 GHz cap (ratio of energies): {x6[0]:.1f}% / {x6[1]:.1f}% less; "
              f"against the 2.0 GHz cap: {x5[0]:.1f}% / {x5[1]:.1f}% less (the same against either baseline).", ""]
        json.dump(fig, open(os.path.join(DATA, "rqB_baseB_cs1.json" if eps == 0.2 else "rqB_e05_baseB_cs1.json"), "w"), indent=1)
    open(a.out, "w").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
