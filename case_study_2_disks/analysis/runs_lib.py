"""Collect per-run summaries and build the per-query timelines used by figures.py and build_figdata*.py.

Summaries use x28_summary.summarize(). Reference response R_q for the Exp 1 runs is also computed as the mean of the
3 L runs (and the AC reference as the mean of their energy to completion). The causes of restore waits are classified
by rule in causes().
usage: imported as a module; RUNS is a directory with <label>/ per run (queries.csv, events.log, trace*.csv, owner.log,
sampler.csv; for two-tenant runs also A/, B/ and merged/). If merged/sampler.csv is missing, a link to the parent's
sampler.csv is created.
"""
import argparse
import csv
import json
import math
import os
import re
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import x28_summary as xs  # noqa: E402
DEF_RUNS = os.environ.get("CS2_RUNS", os.path.join(HERE, "..", "results", "runs"))
NDISK = {"v1": 4, "v2": 8, "v3": 12, "v4": 4}
VOLS = ["v1", "v2", "v3", "v4"]
M = {
    "L": ("L", "s1g60_x28e1_L_s1", False, "#6b6a65", "square"),
    "Ddk": ("Ddk", "s1g60_x28e1_Ddk_s1", False, "#2a78d6", "circle"),
    "T": ("T", "s1g60_x28e1_T_s1", False, "#eb6834", "triangle"),
    "D": ("D", "s1g60_x28e1_D_s1", False, "#a8448f", "diamond"),
    "Dk": ("Dk", "s1g60_x28e1_Dk_s1", False, "#1baf7a", "tridown"),
    "L2_s1": ("L2 s1", "s1g60_x28e2_L2_s1", True, "#6b6a65", "square"),
    "Comb_s1": ("Comb s1", "s1g60_x28e2_comb_s1", True, "#0e7c3a", "hexagon"),
    "Uncomb_s1": ("Uncomb s1", "s1g60_x28e2_uncomb_s1", True, "#b8860b", "star"),
    "L2_s2": ("L2 s2", "s1g60_x28e2_L2_s2", True, "#6b6a65", "square"),
    "Comb_s2": ("Comb s2", "s1g60_x28e2_comb_s2", True, "#0e7c3a", "hexagon"),
    "Uncomb_s2": ("Uncomb s2", "s1g60_x28e2_uncomb_s2", True, "#b8860b", "star"),
    # repeat runs and notice runs
    "L_r2": ("L r2", "s1g60_x28e1_L_s1_r2", False, "#6b6a65", "square"),
    "L_r3": ("L r3", "s1g60_x28e1_L_s1_r3", False, "#6b6a65", "square"),
    "Ddk_r2": ("Ddk r2", "s1g60_x28e1_Ddk_s1_r2", False, "#2a78d6", "circle"),
    "T_r2": ("T r2", "s1g60_x28e1_T_s1_r2", False, "#eb6834", "triangle"),
    "Dc": ("Dc", "s1g60_x28e1_Dc_s1", False, "#5c6b00", "pentagon"),
    "Ddkn0": ("Ddk notice 0 s", "s1g60_x28e1_Ddkn0_s1", False, "#2a78d6", "circle"),
    "Ddkn20": ("Ddk notice 20 s", "s1g60_x28e1_Ddkn20_s1", False, "#2a78d6", "circle"),
    "Ddkn40": ("Ddk notice 40 s", "s1g60_x28e1_Ddkn40_s1", False, "#2a78d6", "circle"),
    "Ddkn70": ("Ddk notice 70 s", "s1g60_x28e1_Ddkn70_s1", False, "#2a78d6", "circle"),
    "L2_s3": ("L2 s3", "s1g60_x28e2_L2_s3", True, "#6b6a65", "square"),
    "Comb_s3": ("Comb s3", "s1g60_x28e2_comb_s3", True, "#0e7c3a", "hexagon"),
    "Uncomb_s3": ("Uncomb s3", "s1g60_x28e2_uncomb_s3", True, "#b8860b", "star"),
}
EXP1 = ["L", "L_r2", "L_r3", "Ddk", "Ddk_r2", "Ddkn0", "Ddkn20", "Ddkn40", "Ddkn70", "T", "T_r2", "D", "Dk", "Dc"]
LS = ["L", "L_r2", "L_r3"]
REF = {"L": "L", "Ddk": "L", "T": "L", "D": "L", "Dk": "L",
       "L2_s1": "L2_s1", "Comb_s1": "L2_s1", "Uncomb_s1": "L2_s1",
       "L2_s2": "L2_s2", "Comb_s2": "L2_s2", "Uncomb_s2": "L2_s2",
       "L2_s3": "L2_s3", "Comb_s3": "L2_s3", "Uncomb_s3": "L2_s3"}
def lines(p):
    return [l.split() for l in open(p)] if os.path.exists(p) else []
def evlines(p):
    return [x for x in lines(p) if x and x[0][:1].isdigit()]
def qdir(runs, key):
    d = os.path.join(runs, M[key][1])
    return os.path.join(d, "merged") if M[key][2] else d
def ensure_links(runs):
    for k, (_, name, owner, _, _) in M.items():
        if owner:
            p = os.path.join(runs, name, "merged", "sampler.csv")
            if not os.path.exists(p) and os.path.exists(os.path.join(runs, name, "sampler.csv")):
                os.symlink("../sampler.csv", p)
def causes(run, owner):
    """Classify each gate wait by cause. Returns [(side, q, vols, wait, cause)]."""
    evs = evlines(f"{run}/owner.log") if owner else evlines(f"{run}/events.log")
    starts, readys, lowers = {}, {}, {}
    for x in evs:
        t, k = float(x[0]), x[1]
        if k == "vol_start":
            ri = next((float(y.split("=")[1]) for y in x[3:] if y.startswith("ready_in=")), 0.0)
            starts.setdefault(x[2], []).append((t, ri))
        elif k == "vol_ready":
            readys.setdefault(x[2], []).append(t)
        elif k in ("lower", "decide_stop", "vol_stop_begin"):
            by = next((y.split("=")[1] for y in x[3:] if y.startswith("uncomb_by=")), None)
            lowers.setdefault(x[2], []).append((t, by))
    out = []
    for side, d in ([("A", f"{run}/A"), ("B", f"{run}/B")] if owner else [("-", run)]):
        q = {r["idx"]: r for r in csv.DictReader(open(f"{d}/queries.csv"))}
        for x in evlines(f"{d}/events.log"):
            if x[1] != "gate_wait" or len(x) < 5:
                continue
            r = q.get(x[2])
            w = float(r["gate_wait"]) if r and r.get("gate_wait") else 0.0
            tg, vols, cause = float(x[0]), x[4].split("+"), "other"
            for v in vols:
                if any(tg - 70 <= t <= tg and by and by != side for t, by in lowers.get(v, [])):
                    cause = "other_tenant_stop"
                    break
                before = [(t, ri) for t, ri in starts.get(v, []) if tg - 70 <= t <= tg + 1]
                st = before[-1] if before else next(((t, ri) for t, ri in starts.get(v, []) if t >= tg - 1), None)
                if st and st[1] >= 50:
                    cause = "ready_gt_lead"
                elif st:
                    rd = next((t for t in readys.get(v, []) if t >= st[0]), None)
                    if rd and rd - st[0] > st[1] + 2 and cause == "other":
                        cause = "slow_command"
            out.append((side, x[3], "+".join(vols), w, cause))
    return out
def share(run, owner):
    evs = evlines(f"{run}/owner.log") if owner else evlines(f"{run}/events.log")
    off, since = {}, {}
    for x in evs:
        t, k = float(x[0]), x[1]
        if k == "vol_stop_end":
            since[x[2]] = t
        elif k == "vol_start" and x[2] in since:
            off[x[2]] = off.get(x[2], 0.0) + t - since.pop(x[2])
    return {v: off.get(v, 0.0) * NDISK[v] * 3.0 / 1e3 for v in VOLS}
def rapl_pkg(run, t0, t1):
    tot, prev = 0.0, {}
    for r in csv.DictReader(open(f"{run}/sampler.csv")):
        try:
            t = float(r["t"])
        except ValueError:
            continue
        if not t0 <= t <= t1:
            continue
        for c in ("pkg0_uj", "pkg1_uj"):
            try:
                v = int(r[c])
            except (ValueError, KeyError):
                continue
            if c in prev:
                dv = v - prev[c]
                tot += dv + 262143328850 if dv < 0 else dv
            prev[c] = v
    return tot / 1e9
def collect(runs):
    ensure_links(runs)
    S, Q = {}, {}
    for k in M:
        Q[k] = list(csv.DictReader(open(f"{qdir(runs, k)}/queries.csv")))
    for k in M:
        s = xs.summarize(qdir(runs, k), Q[REF[k]])
        run = os.path.join(runs, M[k][1])
        s["W10"] = sum(1 for r in Q[k] if r.get("gate_wait") and float(r["gate_wait"]) >= 10)
        s["causes"] = causes(run, M[k][2])
        s["share"] = share(run, M[k][2])
        t0 = min(float(r["arrival"]) for r in Q[k])
        t1 = max(float(r["t_end"]) for r in Q[k])
        s["pkg"] = rapl_pkg(run, t0, t1)
        rq = {r["idx"]: float(r["resp"]) for r in Q[REF[k]]}
        s["ratio"] = sorted(float(r["resp"]) / rq[r["idx"]] for r in Q[k])
        S[k] = s
    # reference: response ratios between runs without power control (noise)
    b1 = {r["idx"]: float(r["resp"]) for r in Q["L"]}
    S["_noise"] = sorted(float(r["resp"]) / b1[r["idx"]] for r in Q["L2_s1"])
    for k in ("L_r2", "L_r3"):
        S["_noise_" + k] = sorted(float(r["resp"]) / b1[r["idx"]] for r in Q[k])
    # R_q = mean over the 3 L runs; AC reference = mean energy to completion of the 3 runs
    m3 = {i: sum(float({r["idx"]: r for r in Q[k]}[i]["resp"]) for k in LS) / 3 for i in b1}
    e3 = sum(S[k]["e"] for k in LS) / 3
    S["_m3"], S["_e3"] = m3, e3
    for k in EXP1:
        qs = {r["idx"]: float(r["resp"]) for r in Q[k]}
        S[k]["exc3"] = {eps: sorted((i for i in qs if qs[i] - m3[i] > eps * m3[i]), key=int) for eps in (0.2, 0.5)}
        S[k]["rel3"] = (S[k]["e"] / e3 - 1) * 100
        S[k]["ratio3"] = sorted(qs[i] / m3[i] for i in qs)
    return S, Q
RUNS_DIR = DEF_RUNS   # replaced by --runs in main
def vol_states(k, t0, t1, run=None):
    """Per volume, (start, end, state) from events.log. States: stopping, off, restore (spin is not drawn)."""
    cur = {v: ("spin", t0) for v in VOLS}
    out = {v: [] for v in VOLS}

    def go(v, st, t):
        s0, ts = cur[v]
        if s0 != "spin" and t > ts:
            out[v].append((ts, t, s0))
        cur[v] = (st, t)
    for x in evlines(os.path.join(run or os.path.join(RUNS_DIR, M[k][1]), "events.log")):
        if len(x) < 3 or x[2] not in cur:
            continue
        t, kind, v = float(x[0]), x[1], x[2]
        if kind == "vol_stop_begin" and cur[v][0] == "spin":
            go(v, "stopping", t)
        elif kind == "vol_stop_end" and cur[v][0] == "stopping":
            go(v, "off", t)
        elif kind == "vol_start":
            go(v, "restore", t)
        elif kind == "vol_ready":
            go(v, "spin", t)
    for v in VOLS:
        go(v, "spin", t1)
    return out
def qtimes(r, t0):
    a, ln, en = float(r["arrival"]) - t0, float(r["t_launch"]) - t0, float(r["t_end"]) - t0
    g = float(r["gate_wait"]) if r.get("gate_wait") else 0.0
    return a, ln - g, ln, en, ("B" if r.get("dims") == "v4" else "A")
def lanes(ivs):
    """Pack intervals (start, end, item) into non-overlapping lanes from the top."""
    ends, out = [], []
    for s0, s1, x in sorted(ivs, key=lambda v: v[0]):
        k = next((i for i, e in enumerate(ends) if e <= s0 + 1e-6), None)
        if k is None:
            ends.append(s1); k = len(ends) - 1
        else:
            ends[k] = s1
        out.append((k, s0, s1, x))
    return out, len(ends)
