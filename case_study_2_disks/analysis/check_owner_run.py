"""Check one two-tenant run (run_owner.sh).

usage: python3 -I check_owner_run.py RUN_DIR
Checks (rc = 1 if any fails):
  1. UNSAFE_READ is 0 (owner.log, A/events.log, B/events.log)
  2. no lower (stop command) is issued for a volume while any client has floor 1 for it
  3. values of uncomb_dec and publish: v1 only from A, v4 only from B (shared v2 and v3 from both)
  4. gate: at each query launch, all volumes the query reads are ready (after vol_ready and before the next
     vol_stop_begin in the owner log)
  5. prints the number of lowers (0 expected for policy L)
"""
import csv
import json
import os
import re
import sys

pat = re.compile(r"(v\d)=\(([^,]+),([^,]+),(\d)\)")


def main():
    d = sys.argv[1]
    ng = []
    own = [l.split() for l in open(f"{d}/owner.log") if l[:1].isdigit()]
    unsafe = sum(1 for x in own if x[1] == "UNSAFE_READ")
    for side in ("A", "B"):
        p = f"{d}/{side}/events.log"
        if os.path.exists(p):
            unsafe += sum(1 for l in open(p) if " UNSAFE_READ " in l)
    if unsafe:
        ng.append(f"UNSAFE_READ {unsafe}")
    floor = {}                 # (client, vol) -> floor
    state = {}                 # vol -> on / off
    on_iv = []                 # (vol, t_ready, t_down)
    ready_t = {}
    senders = {}
    lowers = 0
    for x in own:
        t, k = float(x[0]), x[1]
        if k == "publish":
            cl = x[2]
            for v, q, b, f in pat.findall(" ".join(x[3:])):
                floor[(cl, v)] = int(f)
                senders.setdefault(v, set()).add(cl)
        elif k == "uncomb_dec":
            senders.setdefault(x[2], set()).add(x[3])
        elif k == "lower":
            lowers += 1
            v = x[2]
            fl = [c for (c, u), f in floor.items() if u == v and f >= 1]
            if fl:
                ng.append(f"lower {v} at {t:.1f} while floor=1 from {fl}")
        elif k == "vol_ready":
            ready_t[x[2]] = t
        elif k == "vol_stop_begin":
            v = x[2]
            on_iv.append((v, ready_t.pop(v, 0.0), t))
        elif k == "client_bye":
            for key in [key for key in floor if key[0] == x[2]]:
                del floor[key]
        elif k == "client_lost":
            ng.append(f"client_lost {x[2]}")
    for v, t in ready_t.items():
        on_iv.append((v, t, float("inf")))
    for v, exp in (("v1", {"A"}), ("v4", {"B"})):
        if v in senders and senders[v] - exp:
            ng.append(f"{v} values from {sorted(senders[v])}")
    # gate
    prof = json.load(open(f"{d}/profiles.json"))
    n_launch = 0
    for side in ("A", "B"):
        p = f"{d}/{side}/events.log"
        if not os.path.exists(p):
            continue
        tr = list(csv.DictReader(open(f"{d}/trace{side}.csv")))
        for l in open(p):
            x = l.split()
            if len(x) >= 4 and x[1] == "launch":
                t, i = float(x[0]), int(x[2])
                dims = (tr[i].get("dims") or "v1") if i < len(tr) else "v1"
                vols = ["v4" if (v == "v1" and dims == "v4") else v for v in prof[f"{x[3]}:L"]["vols"]]
                n_launch += 1
                for v in vols:
                    # a volume that was never stopped stays on
                    ok = any(iv[0] == v and iv[1] <= t < iv[2] for iv in on_iv) or not any(iv[0] == v for iv in on_iv)
                    if not ok:
                        ng.append(f"{side} launch idx {i} {x[3]} at {t:.1f}: {v} not READY")
    print(f"{os.path.basename(d.rstrip('/'))}: unsafe={unsafe} lowers={lowers} launches={n_launch} "
          f"senders={ {v: sorted(s) for v, s in sorted(senders.items())} }")
    if ng:
        print("NG:\n  " + "\n  ".join(ng[:30]))
        sys.exit(1)
    print("check ok")


if __name__ == "__main__":
    main()
