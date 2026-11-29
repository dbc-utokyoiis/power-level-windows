"""Build per-query profiles (used by the dispatcher as its next-use tracker) and a summary table from calibration runs.

usage: python3 -I profile.py CALIB_DIR [--out profiles.json] [--thresh 5]
input: CALIB_DIR/runs.csv, cpu.csv, sampler.csv (written by calib.py and sampler.py)
output:
  profiles.json: {"q01:L": {"dur", "attach", "vols", "mb": {v: MB}, "intervals": {v: [[s, e], ...]},
                  "cum_read": [[t, MB], ...], "cores": [[t, mean busy cores], ...], "e_ac", "e_rapl",
                  "io_frac", "cpu_only"}, ...}   all times in seconds from query launch
  stdout: Markdown table (one row per query)
A volume is busy in a 0.5 s step when its read rate exceeds THRESH MB/s; gaps shorter than 2 sec are merged.
"""
import argparse
import csv
import json
from collections import defaultdict

# volume -> sampler.csv column (md10N_rs -> vN); load_sampler takes the volumes from the header when present
VOLS = {"v1": "md101_rs", "v2": "md102_rs", "v3": "md103_rs"}


def load_sampler(path):
    rows = []
    with open(path) as f:
        rd = csv.DictReader(f)
        cols = [c for c in rd.fieldnames if c.startswith("md10") and c.endswith("_rs")]
        if cols:
            VOLS.clear()
            VOLS.update({f"v{int(c[2:5]) - 100}": c for c in sorted(cols)})
        for r in rd:
            try:
                rows.append({"t": float(r["t"]), "ac": float(r["ac_w"]) if r["ac_w"] else None,
                             "rapl": [int(r[k]) for k in ("pkg0_uj", "pkg1_uj", "dram0_uj", "dram1_uj")],
                             "md": {v: int(r[c]) if r[c] else 0 for v, c in VOLS.items()}})
            except (ValueError, KeyError):
                pass
    return rows


# Wrap-around points of the cumulative RAPL counters (max_energy_range_uj: package, package, DRAM, DRAM)
RAPL_MAX = (262143328850, 262143328850, 65712999613, 65712999613)


def rapl_delta(a, b):
    """RAPL energy [J] between two readings (sum of the 4 domains)."""
    return sum((y - x) % m for x, y, m in zip(a, b, RAPL_MAX)) / 1e6


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("calib")
    ap.add_argument("--out", default=None)
    ap.add_argument("--thresh", type=float, default=5.0)
    a = ap.parse_args()
    smp = load_sampler(f"{a.calib}/sampler.csv")
    runs = list(csv.DictReader(open(f"{a.calib}/runs.csv")))
    cpu = defaultdict(list)
    for r in csv.DictReader(open(f"{a.calib}/cpu.csv")):
        cpu[(int(r["q"]), r["rep"], r["config"])].append((float(r["t"]), float(r["cpu_s"]),
                                                           int(r["read_bytes"]) if r.get("read_bytes") else 0))
    prof = {}
    print(f"| q | config | time [s] | ATTACH [s] | volumes | read MB ({'/'.join(VOLS)}) | mean cores | I/O fraction | no-read [s] | AC [kJ] | RAPL [kJ] |")
    print("|---|---|--:|--:|---|---|--:|--:|--:|--:|--:|")
    for r in runs:
        if r["rc"] != "0" or not r["t_end"]:
            continue
        q, cfg = int(r["q"]), r["config"]
        t0, t1 = float(r["t_launch"]), float(r["t_end"])
        win = [s for s in smp if t0 - 0.5 <= s["t"] <= t1 + 0.5]
        if len(win) < 3:
            continue
        mb = {v: (win[-1]["md"][v] - win[0]["md"][v]) * 512 / 1e6 for v in VOLS}
        busy = {v: [] for v in VOLS}
        for x, y in zip(win, win[1:]):
            dt = y["t"] - x["t"]
            for v in VOLS:
                rate = (y["md"][v] - x["md"][v]) * 512 / 1e6 / dt
                if rate > a.thresh:
                    busy[v].append((x["t"] - t0, y["t"] - t0))
        intervals = {}
        for v, segs in busy.items():
            merged = []
            for s, e in segs:
                if merged and s - merged[-1][1] < 2.0:
                    merged[-1][1] = e
                else:
                    merged.append([s, e])
            if merged:
                intervals[v] = [[round(s, 1), round(e, 1)] for s, e in merged]
        # total time with any read, and time with no volume being read
        anyread = 0.0
        for x, y in zip(win, win[1:]):
            dt = y["t"] - x["t"]
            if any((y["md"][v] - x["md"][v]) * 512 / 1e6 / dt > a.thresh for v in VOLS):
                anyread += dt
        dur = t1 - t0
        e_ac = sum((y["t"] - x["t"]) * (x["ac"] + y["ac"]) / 2 for x, y in zip(win, win[1:])
                   if x["ac"] is not None and y["ac"] is not None) / 1e3
        e_rapl = rapl_delta(win[0]["rapl"], win[-1]["rapl"]) / 1e3
        cs = cpu.get((q, r["rep"], cfg), [])
        cores = [[round(y[0] - t0, 1), round((y[1] - x[1]) / (y[0] - x[0]), 2)] for x, y in zip(cs, cs[1:])
                 if y[0] > x[0]]
        cum = [[round(c[0] - t0, 1), round(c[2] / 1e6, 1)] for c in cs]
        mean_cores = (cs[-1][1] - cs[0][1]) / (cs[-1][0] - cs[0][0]) if len(cs) > 1 else 0
        key = f"q{q:02d}:{cfg}"
        prof[key] = {"q": q, "config": cfg, "dur": round(dur, 2),
                     "attach": round(float(r["t_attach"]) - t0, 2) if r["t_attach"] else None,
                     "vols": r["vols"].split("+") if r["vols"] else [], "mb": {v: round(m) for v, m in mb.items()},
                     "intervals": intervals, "cum_read": cum, "cores": cores, "mean_cores": round(mean_cores, 1),
                     "e_ac": round(e_ac, 2), "e_rapl": round(e_rapl, 2), "io_frac": round(anyread / dur, 2),
                     "cpu_only": round(dur - anyread, 1), "hash": r["hash"]}
        p = prof[key]
        print(f"| {q} | {cfg} | {dur:.1f} | {p['attach']} | {r['vols']} | "
              f"{'/'.join(f'{mb[v]:.0f}' for v in VOLS)} | {mean_cores:.1f} | {p['io_frac']:.2f} | "
              f"{p['cpu_only']:.1f} | {e_ac:.1f} | {e_rapl:.1f} |")
    if a.out:
        json.dump(prof, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
