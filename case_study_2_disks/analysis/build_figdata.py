"""Write the summary CSVs of the paper's numbers (data/exp1.csv, exp2.csv, notice.csv).

usage: python3 -I build_figdata.py [--runs DIR] [--out DIR]
  Uses runs_lib.collect() (= x28_summary.summarize and the cause rules of runs_lib.causes). Default R_q: Exp 1 = mean of
  the 3 L runs, Exp 2 = L2 of the same seed. Values against the first L run (B1) are given in separate columns.
  Derived values are printed to standard output.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
import runs_lib as br  # noqa: E402

OUT = os.path.join(HERE, "data")
SHARED = ("v2", "v3")
PRIV = ("v1", "v4")


def f1(x):
    return f"{x:.1f}"


def gate(S, Q, k):
    w = [float(r["gate_wait"]) for r in Q[k] if r.get("gate_wait") and float(r["gate_wait"]) > 0]
    return len(w), sum(w), max(w) if w else 0.0


def cause_cols(S, k):
    out = {}
    for c in ("other_tenant_stop", "ready_gt_lead", "slow_command", "other"):
        ws = [x[3] for x in S[k]["causes"] if x[4] == c]
        out[c] = (len(ws), sum(ws), sum(1 for w in ws if w >= 10))
    return out


def write(path, header, cols, rows):
    with open(path, "w", encoding="utf-8") as fp:
        for h in header:
            fp.write(f"# {h}\n")
        fp.write(",".join(cols) + "\n")
        for r in rows:
            fp.write(",".join(str(r[c]) for c in cols) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=br.DEF_RUNS)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    S, Q = br.collect(a.runs)
    os.makedirs(a.out, exist_ok=True)
    e_b1 = S["L"]["e"]
    e3 = S["_e3"]

    # ---- Exp 1
    E1 = [("L", "L", "B1", 1), ("L", "L_r2", "r2", 1), ("L", "L_r3", "r3", 1),
          ("T", "T", "1", 1), ("T", "T_r2", "2", 1), ("D", "D", "1", 1),
          ("Ddk", "Ddk", "1", 1), ("Ddk", "Ddk_r2", "2", 1), ("Dk", "Dk", "1", 1), ("Dc", "Dc", "1", 1)]
    cols1 = ["method", "run", "run_dir", "plot_fig3a", "ac_kJ", "ac_pct_vs_Lmean", "over_eps02", "over_eps05",
             "ac_pct_vs_B1", "over_eps02_B1", "over_eps05_B1", "gate_waits_n", "gate_wait_s", "gate_wait_max_s",
             "W10", "mean_resp_s", "above_idle_kJ", "rapl_pkg_kJ", "note"]
    rows = []
    for m, k, run, plot in E1:
        s = S[k]
        n, tot, mx = gate(S, Q, k)
        note = ""
        if k == "L_r3":
            note = "pre-idle 290 W (apt-daily.timer): above_idle_kJ not usable (post-idle only: about 104 kJ)"
        rows.append(dict(method=m, run=run, run_dir=br.M[k][1], plot_fig3a=plot, ac_kJ=f1(s["e"]),
                         ac_pct_vs_Lmean=f1(s["rel3"]), over_eps02=len(s["exc3"][0.2]), over_eps05=len(s["exc3"][0.5]),
                         ac_pct_vs_B1=f1((s["e"] / e_b1 - 1) * 100), over_eps02_B1=s["exc"][0.2] if k != "L" else 0,
                         over_eps05_B1=s["exc"][0.5] if k != "L" else 0, gate_waits_n=n, gate_wait_s=f1(tot),
                         gate_wait_max_s=f1(mx), W10=s["W10"], mean_resp_s=f1(s["mresp"]), above_idle_kJ=f1(s["above"]),
                         rapl_pkg_kJ=f1(s["pkg"]), note=note))
    write(os.path.join(a.out, "exp1.csv"), [
        "Exp 2-A: one dispatcher, MPL 2, trace seed 1 (30 queries), 28 HDDs in 4 power domains. One row per run.",
        f"Main reference: Rq = mean response of the same query over the 3 runs of L; AC energy vs the mean of the 3 L runs ({e3:.1f} kJ).",
        f"*_B1 columns: reference is L run 1 (B1, {e_b1:.1f} kJ) for both Rq and AC energy.",
        "over_eps02 / over_eps05: queries (of 30) with response - Rq > eps * Rq (eps = 0.2 / 0.5). Figure: x = over_eps02 (filled) and over_eps05 (hollow), y = ac_pct_vs_Lmean.",
        "plot_fig3a: 1 = plotted (one mark pair per run), 0 = reference only. The first row of a method carries its name. gate_wait: domain-ready gate waits (independent of Rq). Notice-sweep runs: notice.csv.",
    ], cols1, rows)

    # ---- notice sweep
    NS = [(0, "Ddkn0", "1"), (20, "Ddkn20", "1"), (40, "Ddkn40", "1"), (70, "Ddkn70", "1"),
          ("inf", "Ddk", "1"), ("inf", "Ddk_r2", "2")]
    colsn = ["notice_s", "notice_plot_x", "plot_fig4", "run", "run_dir", "ac_pct_vs_Lmean", "over_eps02", "over_eps05", "ac_pct_vs_B1",
             "over_eps02_B1", "over_eps05_B1", "gate_waits_n", "gate_wait_s", "gate_wait_max_s", "W10", "mean_resp_s",
             "above_idle_kJ"]
    rows = []
    for ns, k, run in NS:
        s = S[k]
        n, tot, mx = gate(S, Q, k)
        rows.append(dict(notice_s=ns, notice_plot_x=100 if ns == "inf" else ns, plot_fig4=1, run=run,
                         run_dir=br.M[k][1], ac_pct_vs_Lmean=f1(s["rel3"]),
                         over_eps02=len(s["exc3"][0.2]), over_eps05=len(s["exc3"][0.5]),
                         ac_pct_vs_B1=f1((s["e"] / e_b1 - 1) * 100), over_eps02_B1=s["exc"][0.2],
                         over_eps05_B1=s["exc"][0.5], gate_waits_n=n, gate_wait_s=f1(tot), gate_wait_max_s=f1(mx),
                         W10=s["W10"], mean_resp_s=f1(s["mresp"]), above_idle_kJ=f1(s["above"])))
    write(os.path.join(a.out, "notice.csv"), [
        "Notice sweep: Ddk (disk only, lambda 35 sec) learns each query notice_s sec before it arrives; inf = every arrival known (--clairvoyant).",
        f"Same trace and references as exp1.csv: Rq and AC base = mean of the 3 L runs ({e3:.1f} kJ); *_B1 = L run 1. One run per notice value; inf has two runs.",
        "notice_plot_x: x position (inf drawn at 100). plot_fig4 = 1: plotted.",
    ], colsn, rows)

    # ---- Exp 2
    cols2 = ["seed", "method", "run_dir", "plot_fig3b", "table2", "ac_kJ", "ac_pct_vs_L2", "over_eps02", "over_eps05",
             "gate_waits_n", "gate_wait_s", "gate_wait_max_s", "W10", "shared_wait_s", "private_wait_s",
             "other_stop_waits_n", "other_stop_wait_s", "other_stop_W10", "above_idle_kJ", "saving_above_idle_vs_L2_kJ",
             "starts_shared", "starts_private", "stopped_pct_v1", "stopped_pct_v2", "stopped_pct_v3", "stopped_pct_v4",
             "mean_resp_s", "last_arrival_s"]
    rows = []
    for seed in (1, 2, 3):
        L2 = f"L2_s{seed}"
        for m in ("L2", "Comb", "Uncomb"):
            k = f"{m}_s{seed}"
            s = S[k]
            n, tot, mx = gate(S, Q, k)
            cc = cause_cols(S, k)
            st = s["starts"]
            rows.append(dict(seed=seed, method=m, run_dir=br.M[k][1], plot_fig3b=1, table2=0 if m == "L2" else 1,
                             ac_kJ=f1(s["e"]), ac_pct_vs_L2=f1((s["e"] / S[L2]["e"] - 1) * 100),
                             over_eps02=s["exc"][0.2], over_eps05=s["exc"][0.5], gate_waits_n=n, gate_wait_s=f1(tot),
                             gate_wait_max_s=f1(mx), W10=s["W10"], shared_wait_s=f1(sum(s["gw"]["shared"])),
                             private_wait_s=f1(sum(s["gw"]["private"])), other_stop_waits_n=cc["other_tenant_stop"][0],
                             other_stop_wait_s=f1(cc["other_tenant_stop"][1]), other_stop_W10=cc["other_tenant_stop"][2],
                             above_idle_kJ=f1(s["above"]), saving_above_idle_vs_L2_kJ=f"{S[L2]['above'] - s['above']:.2f}",
                             starts_shared=sum(st.get(v, 0) for v in SHARED), starts_private=sum(st.get(v, 0) for v in PRIV),
                             stopped_pct_v1=round(s["off"].get("v1", 0) * 100), stopped_pct_v2=round(s["off"].get("v2", 0) * 100),
                             stopped_pct_v3=round(s["off"].get("v3", 0) * 100), stopped_pct_v4=round(s["off"].get("v4", 0) * 100),
                             mean_resp_s=f1(s["mresp"]),
                             last_arrival_s=f1(max(float(r["arrival"]) for r in Q[k]) - min(float(r["arrival"]) for r in Q[k]))))
    write(os.path.join(a.out, "exp2.csv"), [
        "Exp 2-B: two tenants, one dispatcher each (MPL 1), one window adapter issues all device commands. Traces seed 1-3, one run per method and trace.",
        "Reference per trace: Rq = response of the same query in L2 of that seed; AC energy vs L2 of that seed (L2 rows are their own reference: 0 %, 0 / 0).",
        "Figure: x = over_eps02 (filled) and over_eps05 (hollow), y = ac_pct_vs_L2; seed by marker shape. plot_fig3b = 1: plotted. table2 = 1: Comb and Uncomb rows.",
        "shared_wait_s: gate waits of queries that waited for v2 or v3 (shared volumes). other_stop_*: waits whose volume the other tenant's decision had lowered within 70 sec before; W10 = waits >= 10 sec.",
        "saving_above_idle_vs_L2_kJ = above_idle(L2) - above_idle(run). last_arrival_s: last arrival after the first.",
    ], cols2, rows)

    # ---- derived values (standard output)
    def rel(e, base):
        return (e / base - 1) * 100
    print(f"e3 (mean of 3 L) = {e3:.2f} kJ ; B1 = {e_b1:.2f} kJ ; L runs = {[round(S[k]['e'], 2) for k in br.LS]}")
    for m, ks in (("T", ("T", "T_r2")), ("Ddk", ("Ddk", "Ddk_r2"))):
        em = sum(S[k]["e"] for k in ks) / 2
        print(f"{m} 2-run mean: {em:.2f} kJ -> vs Lmean {rel(em, e3):+.2f}% ; vs B1 {rel(em, e_b1):+.2f}% ;"
              f" per run vs Lmean {[round(S[k]['rel3'], 2) for k in ks]}")
    for base, nm in ((e3, "Lmean"), (e_b1, "B1")):
        dc = rel(S["Dc"]["e"], base)
        dk_ddk = (S["Dk"]["e"] - S["Ddk"]["e"]) / base * 100
        ddkm = (S["Ddk"]["e"] + S["Ddk_r2"]["e"]) / 2
        dk_ddkm = (S["Dk"]["e"] - ddkm) / base * 100
        print(f"[{nm}] Dc {dc:+.2f}% ; Dk-Ddk(B2) {dk_ddk:+.2f} pt (|diff| {abs(dc - dk_ddk):.2f}) ;"
              f" Dk-Ddk(mean2) {dk_ddkm:+.2f} pt (|diff| {abs(dc - dk_ddkm):.2f}) ; Dk {rel(S['Dk']['e'], base):+.2f}%"
              f" ; D {rel(S['D']['e'], base):+.2f}%")
    print(f"Dc saving kJ vs Lmean {e3 - S['Dc']['e']:.1f}, vs B1 {e_b1 - S['Dc']['e']:.1f}; Dk-Ddk kJ {S['Ddk']['e'] - S['Dk']['e']:.1f}")
    print(f"RAPL pkg: L {[round(S[k]['pkg'], 1) for k in br.LS]}, Dc {S['Dc']['pkg']:.1f}, Ddk {S['Ddk']['pkg']:.1f}, Dk {S['Dk']['pkg']:.1f}")
    for seed in (1, 2, 3):
        c, u, l2 = S[f"Comb_s{seed}"], S[f"Uncomb_s{seed}"], S[f"L2_s{seed}"]
        print(f"seed {seed}: Uncomb-Comb AC {u['e'] - c['e']:+.1f} kJ ({(u['e'] - c['e']) / l2['e'] * 100:+.2f} pt),"
              f" above idle {u['above'] - c['above']:+.1f} kJ ; other-stop waits >=10 s:"
              f" {sorted(round(x[3], 1) for x in u['causes'] if x[4] == 'other_tenant_stop' and x[3] >= 10)}")
    print(f"Comb s1 vs Ddk above idle {S['Comb_s1']['above'] - S['Ddk']['above']:+.1f} kJ")
    print(f"wrote {a.out}/exp1.csv, exp2.csv, notice.csv")


if __name__ == "__main__":
    main()
