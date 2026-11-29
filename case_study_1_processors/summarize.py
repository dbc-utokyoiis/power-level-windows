"""Summarize sweeps of bench.py and write the profile JSON used by the dispatcher.

  python3 summarize.py RESULT_DIR [RESULT_DIR ...] [--ref os/16] [--eps 0.1,0.2,0.5] [--profile OUT.json]
                          [--lag 1.0] [--skip 1.5] [--md OUT.md]

Per segment (config x query, back-to-back runs for SEG seconds): mean execution time; RAPL energy of all packages
(package + DRAM, from freqd at the segment boundaries); AC power from the BMC's DCMI reading (power.csv of
powersample.py, averaged over [t0 + skip, t1 + lag], since DCMI follows a step in about 1-1.5 s). Idle power comes
from the idle segments (idle_open / idle_close). Rounds are averaged.
  slow    = mean_s / mean_s(ref)
  e_ac    = AC energy per query [J] = p_ac * mean_s        e_ac_x = (p_ac - idle_ac) * mean_s (above idle)
  e_rapl  = RAPL energy per query [J]                      e_rapl_x = (p_rapl - idle_rapl) * mean_s
"above idle" is what a query costs in an open system whose server is on anyway (its time otherwise idles).
For each eps, the best level of each query = the config with the least e_ac_x among those with slow <= 1 + eps.
The profile maps each query to {level name: {t, p_ac, p_rapl}} with level names as in make_levels.py.
"""
import argparse
import csv
import json
import os
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_levels import level_of_config  # noqa: E402


def load_power(path):
    rows = []
    for r in csv.DictReader(open(path)):
        try:
            t = float(r["t_unix"])
            ac = float(r["dcmi_cur"]) if r.get("dcmi_cur") else None
        except ValueError:
            continue
        rows.append((t, ac))
    return rows


def mean_ac(power, a, b):
    xs = [ac for t, ac in power if a <= t <= b and ac is not None]
    return st.mean(xs) if xs else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--ref", default="os/16")
    ap.add_argument("--eps", default="0.1,0.2,0.5")
    ap.add_argument("--profile")
    ap.add_argument("--md")
    ap.add_argument("--lag", type=float, default=1.0)
    ap.add_argument("--skip", type=float, default=1.5)
    a = ap.parse_args()
    eps_list = [float(x) for x in a.eps.split(",")]

    seg = {}      # (config, query) -> list of dicts
    idle_ac, idle_rapl = [], []
    for d in a.dirs:
        power = load_power(os.path.join(d, "power.csv"))
        for r in csv.DictReader(open(os.path.join(d, "segments.csv"))):
            t0, t1 = float(r["t0"]), float(r["t1"])
            e = sum(int(r[k]) for k in r if k.endswith("_uj")) / 1e6
            p_ac = mean_ac(power, t0 + a.skip, t1 + a.lag)
            if r["config"] == "idle":
                idle_ac.append(p_ac)
                idle_rapl.append(e / (t1 - t0))
                continue
            seg.setdefault((r["config"], r["query"]), []).append(
                {"t": float(r["mean_s"]), "p_ac": p_ac, "p_rapl": e / (t1 - t0), "runs": int(r["runs"])})
    i_ac, i_rapl = st.mean(idle_ac), st.mean(idle_rapl)
    agg = {k: {f: st.mean(x[f] for x in v) for f in ("t", "p_ac", "p_rapl")} for k, v in seg.items()}
    configs = sorted({c for c, _ in agg}, key=lambda c: (c != a.ref, c))
    queries = sorted({q for _, q in agg})

    out = []
    out.append(f"idle: AC {i_ac:.1f} W (n={len(idle_ac)}), RAPL {i_rapl:.1f} W\n")
    out.append("| query | config | t [s] | slow | AC [W] | e_ac [J] | Δe_ac | e_ac_x [J] | Δe_ac_x | e_rapl_x [J] | Δe_rapl_x |")
    out.append("|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|")
    best = {e: {} for e in eps_list}
    for q in queries:
        ref = agg.get((a.ref, q))
        if not ref:
            continue
        r_eac, r_x = ref["p_ac"] * ref["t"], (ref["p_ac"] - i_ac) * ref["t"]
        r_rx = (ref["p_rapl"] - i_rapl) * ref["t"]
        for c in configs:
            v = agg.get((c, q))
            if not v:
                continue
            slow = v["t"] / ref["t"]
            eac, ex, rx = v["p_ac"] * v["t"], (v["p_ac"] - i_ac) * v["t"], (v["p_rapl"] - i_rapl) * v["t"]
            out.append(f"| {q} | {c} | {v['t']:.3f} | {slow:.2f} | {v['p_ac']:.0f} | {eac:.0f} | {100 * (eac / r_eac - 1):+.1f}% "
                       f"| {ex:.0f} | {100 * (ex / r_x - 1):+.1f}% | {rx:.0f} | {100 * (rx / r_rx - 1):+.1f}% |")
            for e in eps_list:
                if slow <= 1 + e and (q not in best[e] or ex < best[e][q][1]):
                    best[e][q] = (c, ex, slow, 100 * (ex / r_x - 1), 100 * (eac / r_eac - 1))
    for e in eps_list:
        out.append(f"\nbest level per query within eps={e} (least AC energy above idle):")
        out.append("| query | config | slow | Δe_ac_x | Δe_ac |")
        out.append("|---|---|--:|--:|--:|")
        for q in queries:
            if q in best[e]:
                c, _, s, dx, dt = best[e][q]
                out.append(f"| {q} | {c} | {s:.2f} | {dx:+.1f}% | {dt:+.1f}% |")
    text = "\n".join(out)
    print(text)
    if a.md:
        open(a.md, "w").write(text + "\n")
    if a.profile:
        prof = {"idle_ac_w": i_ac, "idle_rapl_w": i_rapl, "ref": a.ref, "sources": a.dirs, "queries": {}}
        for (c, q), v in agg.items():
            prof["queries"].setdefault(q, {})[level_of_config(c)] = {k: round(x, 6) for k, x in v.items()}
        json.dump(prof, open(a.profile, "w"), indent=1)
        print(f"profile -> {a.profile}", file=sys.stderr)


if __name__ == "__main__":
    main()
