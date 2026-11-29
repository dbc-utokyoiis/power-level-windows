"""Flag measurement intervals that something outside the experiment may have disturbed.

  python3 outside_check.py RESULT_DIR [--pm PERFMONGER] [--node0 0-15,64-79] [--skip 1.5] [--lag 1.0]
                           [--spike 50] [--busy 50]

Work running outside the measured node can show up as bursts of AC input power, which are hidden in a flat idle only
when C-states are off. Every interval of a run is therefore checked:
  - DCMI (power.csv): median and max over [t0 + skip, t1 + lag], and the number of samples above median + SPIKE W;
  - perfmonger (perfmonger.pgr.gz, 0.5 s): the busy share (100 - idle, in % of one CPU) summed over the CPUs outside
    node 0, mean and max over the interval. The experiment runs only on node 0, so anything above a few % outside
    it is other work.
Intervals come from events.txt ("UNIX_TIME start|end LABEL"). Writes RESULT_DIR/outside.csv and prints the
flagged intervals (spike samples > 0, or max outside busy > BUSY %).
"""
import argparse
import bisect
import csv
import json
import os
import statistics as st
import subprocess


def cpulist(s):
    out = set()
    for part in s.split(","):
        lo, _, hi = part.partition("-")
        out.update(range(int(lo), int(hi or lo) + 1))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--pm", default=os.environ.get("PM", "perfmonger"),
                    help="perfmonger binary (default: $PM or perfmonger on PATH)")
    ap.add_argument("--node0", default=None)
    ap.add_argument("--skip", type=float, default=1.5)
    ap.add_argument("--lag", type=float, default=1.0)
    ap.add_argument("--spike", type=float, default=50.0)
    ap.add_argument("--busy", type=float, default=50.0)
    a = ap.parse_args()
    if a.node0 is None:
        p = "/sys/devices/system/node/node0/cpulist"
        a.node0 = open(p).read().strip() if os.path.exists(p) else "0-15,64-79"
    node0 = cpulist(a.node0)

    power = []
    for r in csv.DictReader(open(os.path.join(a.dir, "power.csv"))):
        if r.get("dcmi_cur"):
            power.append((float(r["t_unix"]), float(r["dcmi_cur"])))
    pt = [t for t, _ in power]

    pm = []  # (end time, outside busy %)
    pgr = os.path.join(a.dir, "perfmonger.pgr.gz")
    if os.path.exists(pgr):
        out = subprocess.run([a.pm, "play", pgr], capture_output=True, text=True).stdout
        for line in out.splitlines():
            try:
                j = json.loads(line)
            except ValueError:
                continue
            busy = sum(100.0 - c["idle"] for i, c in enumerate(j["cpu"]["cores"]) if i not in node0)
            pm.append((float(j["time"]), busy))
    mt = [t for t, _ in pm]

    opened, rows = {}, []
    for line in open(os.path.join(a.dir, "events.txt")):
        f = line.split(None, 2)
        if len(f) < 3 or f[1] not in ("start", "end"):
            continue
        t, kind, label = float(f[0]), f[1], f[2].strip()
        if kind == "start":
            opened[label] = t
            continue
        # a sweep marks "start X" / "end X"; the stream marks "start T|1|origin=..|fixed=.." / "end T|1"
        key = label if label in opened else next((k for k in opened if k.startswith(label + "|")), None)
        if key is None:
            continue
        t0 = opened.pop(key)
        lo, hi = bisect.bisect_left(pt, t0 + a.skip), bisect.bisect_right(pt, t + a.lag)
        ac = [v for _, v in power[lo:hi]]
        lo, hi = bisect.bisect_left(mt, t0 + 0.5), bisect.bisect_right(mt, t)
        ob = [v for _, v in pm[lo:hi]]
        med = st.median(ac) if ac else float("nan")
        rows.append({"label": label, "t0": f"{t0:.3f}", "t1": f"{t:.3f}", "n_ac": len(ac),
                     "ac_median": f"{med:.1f}", "ac_max": f"{max(ac):.0f}" if ac else "",
                     "spike_samples": sum(1 for v in ac if v > med + a.spike),
                     "outside_busy_mean": f"{st.mean(ob):.1f}" if ob else "",
                     "outside_busy_max": f"{max(ob):.1f}" if ob else ""})
    with open(os.path.join(a.dir, "outside.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]) if rows else ["label"])
        w.writeheader()
        w.writerows(rows)
    flagged = [r for r in rows if r["spike_samples"] or (r["outside_busy_max"] and float(r["outside_busy_max"]) > a.busy)]
    print(f"{len(rows)} intervals, {len(flagged)} flagged (DCMI > median + {a.spike:.0f} W, or outside-node-0 busy "
          f"> {a.busy:.0f} % of one CPU); all in outside.csv")
    for r in flagged:
        print(f"  {r['label'][:60]:60} ac median {r['ac_median']} max {r['ac_max']} spikes {r['spike_samples']} "
              f"outside busy mean {r['outside_busy_mean']} max {r['outside_busy_max']}")


if __name__ == "__main__":
    main()
