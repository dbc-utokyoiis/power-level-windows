"""Copy one level's entries of a profile to other level names: for policies that do not use the
profile to choose (T, K, N), the profile only gives R-hat for the schedule and must name every level.

  python3 profile_alias.py IN.json OUT.json FROM_LEVEL TO_LEVEL [TO_LEVEL ...]
"""
import json
import sys

src, dst, frm, *to = sys.argv[1:]
p = json.load(open(src))
for q, lv in p["queries"].items():
    for t in to:
        lv[t] = dict(lv[frm])
p["aliased"] = {"from": frm, "to": to}
json.dump(p, open(dst, "w"), indent=1)
print(f"{dst}: {len(p['queries'])} queries, {frm} copied to {to}")
