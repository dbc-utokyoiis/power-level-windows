"""Make the announced arrival schedule of the final experiment.

  python3 make_schedule.py OUT.json --profile PROFILE.json --mix comp:1,j8u:2,scan:1 --n 60 --util 0.5 --seed 1
                           [--top os/dyn] [--tail 15]
Query types are drawn with the given weights; gaps are exponential with mean = (mean full-power time of the mix)
/ util - (that time), so that the socket is busy about util of the time at the highest level. The fixed span is
the last arrival + its full-power time x 2 + tail, so that every policy is measured over the same length.
--burst B: queries come in groups of B; inside a group the next query arrives S x R after the
previous one ends at the highest level (--burst-slack S, 0.02), and the gap after a group is exponential with mean
B x the usual gap, so that the mean utilization stays the same. --rhat-json FILE: per-type times {type: seconds}
used for the spacing instead of the profile's highest-level times (e.g. measured means of earlier runs).
--burst-geom M: group sizes drawn from a geometric distribution with mean M (1 = no grouping), the
gap after a group exponential with mean (its size) x the usual gap. --phases F,S,P: the utilization alternates
between F and S every P seconds of schedule time (gaps drawn with the current phase's mean); the mean stays near
the average of F and S.
"""
import argparse
import json
import random


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--mix", required=True)
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--util", type=float, default=0.5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--top", default="os/dyn")
    ap.add_argument("--tail", type=float, default=15.0)
    ap.add_argument("--burst", type=int, default=1)
    ap.add_argument("--burst-slack", type=float, default=0.02)
    ap.add_argument("--rhat-json")
    ap.add_argument("--burst-geom", type=float, default=0.0)
    ap.add_argument("--phases", default="")
    a = ap.parse_args()
    prof = json.load(open(a.profile))["queries"]
    mix = [(q, float(w)) for q, w in (x.split(":") for x in a.mix.split(","))]
    rng = random.Random(a.seed)
    qs = rng.choices([q for q, _ in mix], weights=[w for _, w in mix], k=a.n)
    rhat = {q: prof[q][a.top]["t"] for q, _ in mix}
    if a.rhat_json:
        rhat.update({q: float(v) for q, v in json.load(open(a.rhat_json)).items() if q in rhat})
    mean_t = sum(rhat[q] * w for q, w in mix) / sum(w for _, w in mix)
    gap = max(0.0, mean_t / a.util - mean_t)
    t, arr = 2.0, []
    ph = [float(x) for x in a.phases.split(",")] if a.phases else None
    left = 0  # queries left in the current geometric group
    for i, q in enumerate(qs):
        arr.append([round(t, 4), q])
        g = gap
        if ph:
            u = ph[0] if int((t - 2.0) // ph[2]) % 2 == 0 else ph[1]
            g = max(0.0, mean_t / u - mean_t)
        if a.burst_geom > 1:
            if left <= 0:  # draw the size of the next group (this query starts it)
                left = 1
                while rng.random() > 1 / a.burst_geom:
                    left += 1
                size = left
            left -= 1
            t += rhat[q] * (1 + a.burst_slack) if left > 0 else rhat[q] + (rng.expovariate(1 / (g * size)) if g > 0 else 0.0)
        elif a.burst > 1 and (i + 1) % a.burst:
            t += rhat[q] * (1 + a.burst_slack)  # inside a group
        else:
            t += rhat[q] + (rng.expovariate(1 / (g * a.burst)) if g > 0 else 0.0)
    span = arr[-1][0] + 2 * rhat[arr[-1][1]] + a.tail
    busy = sum(rhat[q] for q in qs)
    json.dump({"name": f"mix={a.mix} n={a.n} util={a.util} seed={a.seed} burst={a.burst}", "arrivals": arr, "span_s": round(span, 2),
               "busy_at_top_s": round(busy, 2), "util_at_top": round(busy / span, 3), "rhat": rhat},
              open(a.out, "w"), indent=1)
    print(f"{a.out}: {a.n} queries, span {span:.1f}s, busy at top {busy:.1f}s ({100 * busy / span:.0f}%)")


if __name__ == "__main__":
    main()
