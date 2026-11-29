"""Merge the two tenants' outputs (A and B) of a two-tenant run (run_owner.sh) into one run directory.

usage: python3 -I merge_owner_run.py RUN_DIR
output: RUN_DIR/merged/{queries.csv, events.log, sampler.csv (link), profiles.json}
  idx in queries.csv is replaced by the "orig" column of the arrival trace (index in the original trace), if present.
  events.log merges the run, owner, A and B logs in time order.
"""
import csv
import os
import shutil
import sys


def main():
    d = sys.argv[1]
    out = f"{d}/merged"
    os.makedirs(out, exist_ok=True)
    rows = []
    for side in ("A", "B"):
        qf = f"{d}/{side}/queries.csv"
        if not os.path.exists(qf):
            continue
        tr = list(csv.DictReader(open(f"{d}/trace{side}.csv")))
        for r in csv.DictReader(open(qf)):
            i = int(r["idx"])
            r["idx"] = tr[i].get("orig", i) if i < len(tr) else i
            r["tenant"] = side
            rows.append(r)
    rows.sort(key=lambda r: int(r["idx"]))
    with open(f"{out}/queries.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    evs = []
    for p in (f"{d}/events.log", f"{d}/owner.log", f"{d}/A/events.log", f"{d}/B/events.log"):
        if os.path.exists(p):
            for line in open(p):
                if line[:1].isdigit():
                    evs.append((float(line.split()[0]), line if line.endswith("\n") else line + "\n"))
    evs.sort(key=lambda x: x[0])
    with open(f"{out}/events.log", "w") as f:
        f.writelines(line for _, line in evs)
    shutil.copy(f"{d}/profiles.json", f"{out}/profiles.json")
    link = f"{out}/sampler.csv"
    if not os.path.exists(link):
        os.symlink(os.path.abspath(f"{d}/sampler.csv"), link)
    print(f"{out}: {len(rows)} queries, {len(evs)} events")


if __name__ == "__main__":
    main()
