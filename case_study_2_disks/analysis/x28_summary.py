"""Summary table of one or more runs (28-HDD configuration).

usage: python3 -I x28_summary.py --ref L_RUN RUN... [--base-idle W]
  RUN is the result directory of run_trace.sh, or RUN/merged of a run_owner.sh result merged by merge_owner_run.py.
  --ref: run used as the reference for slowdown (R_q = response of the same idx in L) and for the AC ratio (energy of L
         to completion).
  --base-idle: idle power reference; a run whose pre-idle differs from it by more than 5 W is flagged.
For each run:
  pre-idle = mean AC power 50-2 sec before the "idle_pre" event; post-idle = mean over 32-2 sec before the last event
  (run_trace end / run_owner end; for runs through the owner only the last 30 sec are used because the owner wakes
  up after the dispatcher finishes).
  to completion = integral of AC power from the first arrival to the last completion.
  above idle = to completion - (pre + post) / 2 * duration.
  vs L = to completion / reference to completion - 1. Over bound = response - R_q > eps * R_q (eps = 0.2 and 0.5).
  gate wait = gate_wait of queries.csv; for owner runs it is split by whether the volumes waited for include a shared
  one (v2, v3).
  vol_start counts and the fraction of time stopped (vol_stop_end to the next vol_start) per volume.
Flags: pre and post idle differ by more than 3 W; pre-idle differs from the base by more than 5 W.
"""
import argparse
import csv
import os
from collections import defaultdict

SHARED = {"v2", "v3"}


def load_sampler(path):
    rows = []
    for r in csv.DictReader(open(path)):
        try:
            rows.append((float(r["t"]), float(r["ac_w"])))
        except (ValueError, KeyError):
            pass
    return rows


def mean(smp, a, b):
    v = [w for t, w in smp if a <= t <= b]
    return sum(v) / len(v) if v else float("nan")


def integ(smp, a, b):
    s = [(t, w) for t, w in smp if a <= t <= b]
    return sum((t1 - t0) * (w0 + w1) / 2 for (t0, w0), (t1, w1) in zip(s, s[1:])) / 1e3


def load(d):
    qs = list(csv.DictReader(open(f"{d}/queries.csv")))
    evs = []
    for line in open(f"{d}/events.log"):
        if line[:1].isdigit():
            x = line.split()
            evs.append((float(x[0]), x[1], x[2:]))
    return qs, evs, load_sampler(f"{d}/sampler.csv")


def summarize(d, ref):
    qs, evs, smp = load(d)
    t0 = min(float(r["arrival"]) for r in qs)
    t1 = max(float(r["t_end"]) for r in qs if r["t_end"])
    ip_end = next((t for t, k, _ in evs if k == "idle_pre"), t0)
    t_last = max(t for t, _, _ in evs)
    pre, post = mean(smp, ip_end - 50, ip_end - 2), mean(smp, t_last - 32, t_last - 2)
    e = integ(smp, t0, t1)
    above = e - (pre + post) / 2 * (t1 - t0) / 1e3
    exc = {}
    if ref:
        rq = {r["idx"]: float(r["resp"]) for r in ref if r["resp"]}
        for eps in (0.2, 0.5):
            exc[eps] = sum(1 for r in qs if r["resp"] and r["idx"] in rq and float(r["resp"]) - rq[r["idx"]] > eps * rq[r["idx"]])
    starts = defaultdict(int)
    off = defaultdict(float)
    since = {}
    for t, k, a in evs:
        if k == "vol_start" and a:
            starts[a[0]] += 1
            if a[0] in since:
                s = since.pop(a[0])
                off[a[0]] += max(0.0, min(t, t1) - max(s, t0))
        elif k == "vol_stop_end" and a:
            since[a[0]] = t
    for v, s in since.items():
        off[v] += max(0.0, t1 - max(s, t0))
    # gate waits (volumes waited for, from gate_wait lines); idx is the idx of queries.csv (original trace index for two-tenant runs)
    gw_vols = {}
    dd = d.rstrip("/")
    if dd.endswith("merged"):
        parent = os.path.dirname(dd)
        for side in ("A", "B"):
            ef, tf = f"{parent}/{side}/events.log", f"{parent}/trace{side}.csv"
            if not os.path.exists(ef):
                continue
            tr = list(csv.DictReader(open(tf)))
            for line in open(ef):
                x = line.split()
                if len(x) >= 5 and x[1] == "gate_wait":
                    i = int(x[2])
                    gw_vols.setdefault(str(tr[i].get("orig", i)) if i < len(tr) else x[2], set(x[4].split("+")))
    else:
        for t, k, a in evs:
            if k == "gate_wait" and len(a) >= 3:
                gw_vols.setdefault(a[0], set(a[2].split("+")))
    gw = {"all": [], "shared": [], "private": []}
    for r in qs:
        if not r.get("gate_wait"):
            continue
        w = float(r["gate_wait"])
        gw["all"].append(w)
        vs = gw_vols.get(r["idx"], set())
        gw["shared" if (vs & SHARED or not vs) else "private"].append(w)
    unsafe = sum(1 for _, k, _ in evs if k == "UNSAFE_READ")
    fails = sum(1 for _, k, a in evs if k == "end" and a and not any(x == "rc=0" for x in a))
    resp = [float(r["resp"]) for r in qs if r["resp"]]
    return dict(name=os.path.basename(d.rstrip("/")) if not d.rstrip("/").endswith("merged")
                else os.path.basename(os.path.dirname(d.rstrip("/"))),
                n=len(qs), done=len(resp), fails=fails, span=t1 - t0, e=e, above=above, pre=pre, post=post,
                exc=exc, starts=dict(starts), off={v: off[v] / (t1 - t0) for v in off}, gw=gw, unsafe=unsafe,
                mresp=sum(resp) / len(resp) if resp else float("nan"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--ref")
    ap.add_argument("--base-idle", type=float)
    ap.add_argument("--base-run", help="use the pre-run idle power of this run as --base-idle")
    a = ap.parse_args()
    if a.base_run and a.base_idle is None:
        a.base_idle = summarize(a.base_run, None)["pre"]
    ref = list(csv.DictReader(open(f"{a.ref}/queries.csv"))) if a.ref else None
    e_ref = summarize(a.ref, None)["e"] if a.ref else None
    rows = [summarize(d, ref) for d in a.runs]
    vols = sorted({v for r in rows for v in r["starts"]} | {v for r in rows for v in r["off"]})
    print(f"reference: {os.path.basename(a.ref.rstrip('/')) if a.ref else '-'} (to completion {e_ref:.1f} kJ)" if a.ref else "no reference")
    print()
    print("| run | queries (done) | failed | span [s] | AC to completion [kJ] | vs L | above idle [kJ] | pre / post idle [W] | mean response [s] |"
          " over bound eps=0.2 / 0.5 | gate wait total / max [s] | shared / private wait total [s] | vol_start counts | reads of stopped volume | flags |")
    print("|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|---|--:|---|")
    for r in rows:
        flag = []
        if abs(r["pre"] - r["post"]) > 3:
            flag.append(f"post - pre {r['post'] - r['pre']:+.1f} W")
        if a.base_idle and abs(r["pre"] - a.base_idle) > 5:
            flag.append(f"pre - base {r['pre'] - a.base_idle:+.1f} W")
        g = r["gw"]
        st = " ".join(f"{v}:{r['starts'].get(v, 0)}" for v in vols)
        rel = f"{(r['e'] / e_ref - 1) * 100:+.1f}%" if e_ref else "-"
        ex = f"{r['exc'].get(0.2, '-')} / {r['exc'].get(0.5, '-')}" if r["exc"] else "-"
        print(f"| {r['name']} | {r['n']} ({r['done']}) | {r['fails']} | {r['span']:.0f} | {r['e']:.1f} | {rel} | {r['above']:.1f} | "
              f"{r['pre']:.1f} / {r['post']:.1f} | {r['mresp']:.1f} | {ex} | {sum(g['all']):.0f} / {max(g['all'], default=0):.0f} | "
              f"{sum(g['shared']):.0f} / {sum(g['private']):.0f} | {st} | {r['unsafe']} | {', '.join(flag) or '-'} |")
    print()
    print("fraction of time stopped (first arrival to last completion): " + "; ".join(
        f"{r['name']} " + " ".join(f"{v}:{r['off'].get(v, 0):.0%}" for v in vols) for r in rows))


if __name__ == "__main__":
    main()
