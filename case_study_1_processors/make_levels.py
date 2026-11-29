"""Write the LEVELS_JSON of the window adapter (and stream.py) from level specs, lowest first.

  python3 make_levels.py OUT.json SPEC [SPEC ...] [--cpus 0-15,64-79] [--package 0] [--any-top]
SPEC = CAP/UNC with CAP = cKHZ (a cap on scaling_max_freq) or os (no cap), UNC = LO-HI [kHz] or dyn.
CAP may carry modifiers joined by "+": fminKHZ (scaling_min_freq, a floor),
eppNAME (energy_performance_preference: a name or 0-255), epbN (energy_perf_bias), cmaxK (cpuidle states deeper
than K disabled), uoLO-HI (sweeps only: the uncore range of the other packages 1-3), e.g.
os+fmin3700000+cmax1/2400000-2400000, os+uo1200000-1200000/dyn.
The last SPEC must be os/dyn (the highest level = the state found at start) unless --any-top is given (then the
highest level is whatever the last SPEC says, e.g. a latency-tuned level). The level's name is the SPEC itself,
and the sweep config of the same level is CAP/16/UNC (see sweep_config), so a profile made by summarize.py from
a sweep over those configs has the same names.
"""
import json
import sys


def parse_f(tok):
    """'os+fmin3700000+eppbalance_power+epb15+cmax1' -> ('os', {'fmin': 3700000, 'epp': 'balance_power', ...})."""
    base, *mods = tok.split("+")
    out = {}
    for m in mods:
        for key, conv in (("fmin", int), ("epp", str), ("epb", int), ("cmax", int), ("uo", str)):
            if m.startswith(key) and m != key:
                out[key] = conv(m[len(key):])
                break
        else:
            raise ValueError(f"bad modifier {m} in {tok}")
    return base, out


def parse(spec):
    static = spec.endswith("!s")  # a level only for the static policies K<k>; the other policies never choose it
    if static:
        spec = spec[:-2]
    cap, unc = spec.split("/")
    base, mods = parse_f(cap)
    if base != "os" and not base.startswith("c"):
        raise ValueError(f"a level's CAP must be os or cKHZ: {spec}")
    lv = {"name": spec,
          "core_max_khz": None if base == "os" else int(base.lstrip("c")),
          "uncore_khz": None if unc == "dyn" else [int(x) for x in unc.split("-")]}
    if "fmin" in mods:
        lv["core_min_khz"] = mods["fmin"]
    for key in ("epp", "epb", "cmax"):
        if key in mods:
            lv[key] = mods[key]
    if static:
        lv["static_only"] = True
    return lv


def sweep_config(spec, threads=16):
    cap, unc = spec.split("/")
    return f"{cap}/{threads}/{unc}" if unc != "dyn" else f"{cap}/{threads}"


def level_of_config(cfg):
    """Inverse of sweep_config: 'c2000000/16/1800000-1800000' -> 'c2000000/1800000-1800000'; 'os/16' -> 'os/dyn'."""
    f, _t, *rest = cfg.split("/")
    return f"{f}/{rest[0] if rest else 'dyn'}"


def main():
    args = sys.argv[1:]
    cpus, pkg, any_top = "0-15,64-79", 0, "--any-top" in args
    if any_top:
        args.remove("--any-top")
    if "--cpus" in args:
        i = args.index("--cpus"); cpus = args[i + 1]; del args[i:i + 2]
    if "--package" in args:
        i = args.index("--package"); pkg = int(args[i + 1]); del args[i:i + 2]
    out, specs = args[0], args[1:]
    if not specs or (specs[-1] != "os/dyn" and not any_top):
        raise SystemExit("the last level must be os/dyn (or give --any-top)")
    json.dump({"domain": f"pkg{pkg}", "cpus": cpus, "package": pkg, "levels": [parse(s) for s in specs]},
              open(out, "w"), indent=1)
    print(f"{out}: {specs}")


if __name__ == "__main__":
    main()
