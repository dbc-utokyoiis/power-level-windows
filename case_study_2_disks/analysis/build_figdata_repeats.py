"""Write exp1.csv / exp2.csv including the repeat runs.

usage: python3 -I -B build_figdata_repeats.py [--runs DIR] [--out DIR] [--check]
  Same counting as build_figdata.py (runs_lib.collect()): runs_lib.M is extended with the repeat runs (T r3, Ddk r3,
  D/Dk/Dc r2, Exp 2 Comb/Uncomb r2-r3, L2 r2, T30 runs); each Exp 1 run is compared with the mean of the 3 L runs (and
  B1), each Exp 2 run with the first L2 of its seed.
  --check: compare the rows of the first runs with the CSVs in --out and stop (no write).
"""
import argparse
import csv
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import runs_lib as br  # noqa: E402
import build_figdata as bf  # noqa: E402

RUNS = br.DEF_RUNS
OUT = os.path.join(HERE, "data")
E1, E2 = "s1g60_x28e1", "s1g60_x28e2"

# repeat runs: key -> (name, run dir, owner, colour, shape) as in runs_lib.M
NEW1 = {"T_r3": "T_s1_r3", "Ddk_r3": "Ddk_s1_r3", "D_r2": "D_s1_r2", "Dk_r2": "Dk_s1_r2", "Dc_r2": "Dc_s1_r2"}
for k, d in NEW1.items():
    base = br.M[k.split("_")[0]]
    br.M[k] = (base[0] + " " + k.split("_")[1], f"{E1}_{d}", False, base[3], base[4])
    br.REF[k] = "L"
    br.EXP1.append(k)
# T with a 30 sec timer: T30_s1 (reference only, plot_fig3a = 0) and T30_s1_r2..r4. Only runs present under --runs are used.
T30 = [("T30", "T30_s1", "0"), ("T30_r2", "T30_s1_r2", "1"), ("T30_r3", "T30_s1_r3", "1"), ("T30_r4", "T30_s1_r4", "1")]
for k, d, _ in T30:
    br.M[k] = ("T30" + ("" if k == "T30" else " " + k.split("_")[1]), f"{E1}_{d}", False, br.M["T"][3], br.M["T"][4])
    br.REF[k] = "L"
    br.EXP1.append(k)
NEW2 = []
for s in (1, 2, 3):
    for m, runs in (("L2", ("r2",)), ("Comb", ("r2", "r3")), ("Uncomb", ("r2", "r3"))):
        for r in runs:
            k = f"{m}_s{s}_{r}"
            base = br.M[f"{m}_s{s}"]
            br.M[k] = (base[0] + " " + r, f"{E2}_{m if m == 'L2' else m.lower()}_s{s}_{r}", True, base[3], base[4])
            br.REF[k] = f"L2_s{s}"
            NEW2.append(k)

f1 = bf.f1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=RUNS)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    present = [k for k, d, _ in T30 if os.path.exists(os.path.join(a.runs, f"{E1}_{d}", "events.log"))]
    for k, d, _ in T30:
        if k not in present:
            br.EXP1.remove(k)
            del br.M[k], br.REF[k]
    S, Q = br.collect(a.runs)
    e_b1, e3 = S["L"]["e"], S["_e3"]

    # ---- Exp 2-A: one row per run, grouped by method (first run first: it carries the method's name in Fig. 2)
    E1L = [("L", "L", "B1"), ("L", "L_r2", "r2"), ("L", "L_r3", "r3"),
           ("T", "T", "1"), ("T", "T_r2", "2"), ("T", "T_r3", "3"),
           ("D", "D", "1"), ("D", "D_r2", "2"),
           ("Ddk", "Ddk", "1"), ("Ddk", "Ddk_r2", "2"), ("Ddk", "Ddk_r3", "3"),
           ("Dk", "Dk", "1"), ("Dk", "Dk_r2", "2"), ("Dc", "Dc", "1"), ("Dc", "Dc_r2", "2")]
    E1L += [("T30", k, str(i)) for i, (k, d, _) in enumerate(T30) if k in present]   # run 0 = T30_s1 (reference only)
    cols1 = ["method", "run", "run_dir", "plot_fig3a", "ac_kJ", "ac_pct_vs_Lmean", "over_eps02", "over_eps05",
             "ac_pct_vs_B1", "over_eps02_B1", "over_eps05_B1", "gate_waits_n", "gate_wait_s", "gate_wait_max_s",
             "W10", "mean_resp_s", "above_idle_kJ", "rapl_pkg_kJ", "note"]
    rows1 = []
    for m, k, run in E1L:
        s = S[k]
        n, tot, mx = bf.gate(S, Q, k)
        note = ""
        if k == "L_r3":
            note = "pre-idle 290 W (apt-daily.timer): above_idle_kJ not usable (post-idle only: about 104 kJ)"
        if k == "T30":
            note = "reference only, not plotted: pre-idle 282.5 W, above_idle_kJ not usable"
        plot = dict((kk, pl) for kk, _, pl in T30).get(k, "1")
        rows1.append(dict(method=m, run=run, run_dir=br.M[k][1], plot_fig3a=plot, ac_kJ=f1(s["e"]),
                          ac_pct_vs_Lmean=f1(s["rel3"]), over_eps02=len(s["exc3"][0.2]), over_eps05=len(s["exc3"][0.5]),
                          ac_pct_vs_B1=f1((s["e"] / e_b1 - 1) * 100), over_eps02_B1=s["exc"][0.2] if k != "L" else 0,
                          over_eps05_B1=s["exc"][0.5] if k != "L" else 0, gate_waits_n=n, gate_wait_s=f1(tot),
                          gate_wait_max_s=f1(mx), W10=s["W10"], mean_resp_s=f1(s["mresp"]), above_idle_kJ=f1(s["above"]),
                          rapl_pkg_kJ=f1(s["pkg"]), note=note))

    # ---- Exp 2-B: per seed L2, Comb, Uncomb; runs in order; label_fig3b = 1 on the first Comb and Uncomb run of a seed
    cols2 = ["seed", "method", "run", "run_dir", "plot_fig3b", "label_fig3b", "table2", "ac_kJ", "ac_pct_vs_L2", "over_eps02",
             "over_eps05", "gate_waits_n", "gate_wait_s", "gate_wait_max_s", "W10", "shared_wait_s", "private_wait_s",
             "other_stop_waits_n", "other_stop_wait_s", "other_stop_W10", "above_idle_kJ", "saving_above_idle_vs_L2_kJ",
             "starts_shared", "starts_private", "stopped_pct_v1", "stopped_pct_v2", "stopped_pct_v3", "stopped_pct_v4",
             "mean_resp_s", "last_arrival_s"]
    rows2 = []
    for seed in (1, 2, 3):
        L2 = f"L2_s{seed}"
        for m, runs in (("L2", ("1", "r2")), ("Comb", ("1", "r2", "r3")), ("Uncomb", ("1", "r2", "r3"))):
            for run in runs:
                k = f"{m}_s{seed}" if run == "1" else f"{m}_s{seed}_{run}"
                s = S[k]
                n, tot, mx = bf.gate(S, Q, k)
                cc = bf.cause_cols(S, k)
                st = s["starts"]
                rows2.append(dict(
                    seed=seed, method=m, run="1" if run == "1" else run[1], run_dir=br.M[k][1], plot_fig3b=1,
                    label_fig3b=0, table2=1 if (run == "1" and m != "L2") else 0,
                    ac_kJ=f1(s["e"]), ac_pct_vs_L2=f1((s["e"] / S[L2]["e"] - 1) * 100),
                    over_eps02=s["exc"][0.2], over_eps05=s["exc"][0.5], gate_waits_n=n, gate_wait_s=f1(tot),
                    gate_wait_max_s=f1(mx), W10=s["W10"], shared_wait_s=f1(sum(s["gw"]["shared"])),
                    private_wait_s=f1(sum(s["gw"]["private"])), other_stop_waits_n=cc["other_tenant_stop"][0],
                    other_stop_wait_s=f1(cc["other_tenant_stop"][1]), other_stop_W10=cc["other_tenant_stop"][2],
                    above_idle_kJ=f1(s["above"]), saving_above_idle_vs_L2_kJ=f"{S[L2]['above'] - s['above']:.2f}",
                    starts_shared=sum(st.get(v, 0) for v in bf.SHARED), starts_private=sum(st.get(v, 0) for v in bf.PRIV),
                    stopped_pct_v1=round(s["off"].get("v1", 0) * 100), stopped_pct_v2=round(s["off"].get("v2", 0) * 100),
                    stopped_pct_v3=round(s["off"].get("v3", 0) * 100), stopped_pct_v4=round(s["off"].get("v4", 0) * 100),
                    mean_resp_s=f1(s["mresp"]),
                    last_arrival_s=f1(max(float(r["arrival"]) for r in Q[k]) - min(float(r["arrival"]) for r in Q[k]))))

    # the trace name goes at the rightmost filled mark (largest over_eps02; first run on ties) of each seed's Comb and
    # Uncomb runs, so that it does not cover the other runs' marks
    for seed in (1, 2, 3):
        for m in ("Comb", "Uncomb"):
            grp = [r for r in rows2 if r["seed"] == seed and r["method"] == m]
            max(grp, key=lambda r: (r["over_eps02"], -int(r["run"])))["label_fig3b"] = 1

    if a.check:
        old1 = {r["run_dir"]: r for r in csv.DictReader(l for l in open(os.path.join(a.out, "exp1.csv")) if not l.startswith("#"))}
        old2 = {r["run_dir"]: r for r in csv.DictReader(l for l in open(os.path.join(a.out, "exp2.csv")) if not l.startswith("#"))}
        bad = 0
        for rows, old in ((rows1, old1), (rows2, old2)):
            for r in rows:
                o = old.get(r["run_dir"])
                if o is None:
                    continue
                for c, v in o.items():
                    if c in r and str(r[c]) != v:
                        print(f"DIFF {r['run_dir']} {c}: old {v} new {r[c]}")
                        bad += 1
        print(f"checked first-run rows against {a.out}: {bad} differences; new rows: "
              f"{sum(1 for r in rows1 if r['run_dir'] not in old1)} (Exp 1), {sum(1 for r in rows2 if r['run_dir'] not in old2)} (Exp 2)")
        for r in rows1 + rows2:
            if r["run_dir"] not in old1 and r["run_dir"] not in old2:
                print("NEW", r["run_dir"], r.get("ac_pct_vs_Lmean", r.get("ac_pct_vs_L2")), r["over_eps02"], r["over_eps05"])
        # energy spread between runs of one method (max - min) / min
        groups = {}
        for r in rows1:
            groups.setdefault(("e1", r["method"]), []).append(float(r["ac_kJ"]))
        for r in rows2:
            groups.setdefault((r["seed"], r["method"]), []).append(float(r["ac_kJ"]))
        for g, v in groups.items():
            print("spread", g, len(v), f"{(max(v) - min(v)) / min(v) * 100:.2f} %")
        return

    bf.write(os.path.join(a.out, "exp1.csv"), [
        "Exp 2-A: one dispatcher, MPL 2, trace seed 1 (30 queries), 28 HDDs in 4 power domains. One row per run.",
        f"Main reference: Rq = mean response of the same query over the 3 runs of L; AC energy vs the mean of the 3 L runs ({e3:.1f} kJ).",
        f"*_B1 columns: reference is L run 1 (B1, {e_b1:.1f} kJ) for both Rq and AC energy.",
        "over_eps02 / over_eps05: queries (of 30) with response - Rq > eps * Rq (eps = 0.2 / 0.5). Figure: x = over_eps02 (filled) and over_eps05 (hollow), y = ac_pct_vs_Lmean.",
        "plot_fig3a: 1 = plotted (one mark pair per run), 0 = reference only (T30 run 0). The first row of a method carries its name. gate_wait: domain-ready gate waits (independent of Rq). Notice-sweep runs: notice.csv.",
    ], cols1, rows1)
    bf.write(os.path.join(a.out, "exp2.csv"), [
        "Exp 2-B: two tenants, one dispatcher each (MPL 1), one window adapter issues all device commands. Traces seed 1-3; Comb and Uncomb 3 runs, L2 2 runs per trace.",
        "Reference per trace: Rq = response of the same query in the first L2 run of that seed; AC energy vs that run (its own reference: 0 %, 0 / 0; the second L2 run shows the noise).",
        "Figure: x = over_eps02 (filled) and over_eps05 (hollow), y = ac_pct_vs_L2. plot_fig3b = 1: plotted (one mark pair per run). label_fig3b = 1: the run whose filled mark carries the trace name (s1-s3), the rightmost Comb and Uncomb run of each seed.",
        "table2 = 1: first runs of Comb and Uncomb.",
        "shared_wait_s: gate waits of queries that waited for v2 or v3 (shared volumes). other_stop_*: waits whose volume the other tenant's decision had lowered within 70 sec before; W10 = waits >= 10 sec.",
        "saving_above_idle_vs_L2_kJ = above_idle(L2) - above_idle(run). last_arrival_s: last arrival after the first.",
    ], cols2, rows2)
    print(f"wrote {a.out}/exp1.csv ({len(rows1)} rows), exp2.csv ({len(rows2)} rows)")


if __name__ == "__main__":
    main()
