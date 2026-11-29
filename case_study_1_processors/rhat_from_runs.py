"""Write {kind: mean execution time [s]} of one policy over the queries_*.csv of one or more result directories.
The dispatcher's per-kind estimate R^_q is taken from the runs without power control this way.
  python3 rhat_from_runs.py OUT.json POLICY DIR [DIR ...]"""
import csv
import glob
import json
import statistics as st
import sys
from collections import defaultdict

out, pol, dirs = sys.argv[1], sys.argv[2], sys.argv[3:]
v = defaultdict(list)
for d in dirs:
    for f in sorted(glob.glob(d + "/queries_[A-Z].csv")):
        for r in csv.DictReader(open(f)):
            if r["policy"] == pol:
                v[r["query"]].append(float(r["exec_s"]))
res = {k: round(st.mean(x), 5) for k, x in sorted(v.items())}
assert res, f"no queries of {pol} in {dirs}"
json.dump(res, open(out, "w"))
print(out, res, {k: len(x) for k, x in v.items()})
