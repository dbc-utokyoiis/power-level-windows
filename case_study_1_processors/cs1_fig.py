#!/usr/bin/env python3
"""Case Study 1 figures. Fig. 3 of the paper is the scatter of --data rqB_baseB_pq.

  python3 cs1_fig.py [--data rqB_baseB_pq|rqB_baseB|rqB|rqB_e05|rqB_e05_baseB] [--paper]
                     [--data-dir DIR] [--out-dir DIR]
    scatter : energy saved (x) against the slowdown-bound violation ratio (y), the static caps joined by a line from
              1.7 GHz to Off-the-shelf (2.4 GHz), the window cases and the load watcher as points (mean of two traces)
                                                                                    -> fig_cpu_scatter_<data>.pdf/.png
    bars    : the same numbers as horizontal bars (energy saved, violation ratio)  -> fig_cpu_bars_<data>.pdf/.png
  --data rqB_baseB_pq : rows of DIR/rqB_baseB_pq_cs1.json (cs1_violations.py): energy saved against the runs without
                        power control, violations against R_q per query. This is Fig. 3.
  --data rqB_baseB    : rows of DIR/rqB_baseB_cs1.json (cs1_energy.py): violations against the per-kind R^_q.
  --data rqB, rqB_e05, rqB_e05_baseB : other row files of the same form in DIR (not included).
  --paper : also write OUT_DIR/fig_cpu_scatter.pdf.
"""
import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import figstyle as K  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
plt = K.plt
D = os.path.join(HERE, "data")
OUTPDF = os.path.join(HERE, "figs")
OUTPNG = os.path.join(HERE, "figs")
MM, FS = K.MM, K.FS


def load(which):
    d = json.load(open(os.path.join(D, {"rqB": "rqB_cs1.json", "rqB_e05": "rqB_e05_cs1.json", "rqB_baseB": "rqB_baseB_cs1.json",
                                        "rqB_e05_baseB": "rqB_e05_baseB_cs1.json", "rqB_baseB_pq": "rqB_baseB_pq_cs1.json"}[which])))
    return {k: ([tuple(r) for r in v] if isinstance(v, list) else v) for k, v in d.items()}


FILL = {"win": dict(fc="0.55", ec="black"), "win2": dict(fc="0.85", ec="black"), "cmp": dict(fc="white", ec="black"),
        "static": dict(fc="white", ec="black")}


def fig_bars(data):
    eps = K.EPS + f" = {data.get('eps', 0.2)}"
    groups = [(rows, title) for rows, title in (
        ([r for r in data.get("one", []) if r[0] != "T"], "Tenants on one socket (tenant B's joins), " + eps),
        ([r for r in data.get("load", []) if r[0] != "T"], "Changing load, " + eps)) if rows]   # an empty group is not drawn
    allrows = [r for rows, _ in groups for r in rows]
    W = K.COLUMNWIDTH / MM
    rh, bt = 3.2, 0.65 * 3.2
    head_top, head_g, xgap, tick_h = 6.0, 3.3, 2.6, 3.6
    hs = [len(rows) * rh for rows, _ in groups]
    H = head_top + sum(head_g + h for h in hs) + xgap * (len(groups) - 1) + tick_h + 0.6
    fig = plt.figure(figsize=(W * MM, H * MM))
    lm = max(K.text_w(fig, r[1]) for r in allrows) + 2.6
    cg, rmg = 3.6, 0.6
    aw = W - lm - cg - rmg
    wl, wr = aw * 2 / 5, aw * 3 / 5
    ybs, y = [], tick_h   # bottom of each group, from the lowest one up
    for h in reversed(hs):
        ybs.insert(0, y)
        y += h + head_g + xgap
    vmax = max(r[4] for r in allrows)
    xr = (0, 12), ((0, 12) if vmax <= 12 else (0, 30))
    for gi, ((rows, title), yb, hh) in enumerate(zip(groups, ybs, hs)):
        axl = fig.add_axes([lm / W, yb / H, wl / W, hh / H])
        axr = fig.add_axes([(lm + wl + cg) / W, yb / H, wr / W, hh / H])
        for ax, xl in zip((axl, axr), xr):
            for s in ("top", "right", "bottom"):
                ax.spines[s].set_visible(False)
            ax.set_xlim(*xl)
            ax.set_ylim(hh, 0)
            ax.set_yticks([])
        axl.set_xticks([0, 5, 10])
        axr.set_xticks([0, 4, 8] if xr[1][1] == 12 else [0, 10, 20])
        if gi < len(groups) - 1:   # the x labels only under the lowest group
            axl.tick_params(axis="x", length=0, labelbottom=False)
            axr.tick_params(axis="x", length=0, labelbottom=False)
        for i, (k, lab, kind, e, v) in enumerate(rows):
            yc = i * rh + rh / 2
            axl.add_patch(Rectangle((0, yc - bt / 2), e, bt, lw=0.5, **FILL[kind], zorder=2))
            axl.text(e + 0.3, yc, f"{e:.1f}", ha="left", va="center", clip_on=False)
            cut = xr[1][1] * 11 / 12
            vc = min(v, cut)   # a bar beyond the axis is cut, with a break mark and its value
            if v > 0:
                axr.add_patch(Rectangle((0, yc - bt / 2), vc, bt, lw=0.5, **FILL[kind], zorder=2))
            if v > cut:
                u = xr[1][1] / 12
                for dx in (-0.45, -0.15):
                    axr.plot([vc + (dx - 0.15) * u, vc + (dx + 0.15) * u], [yc + bt / 2 + 0.3, yc - bt / 2 - 0.3], color="black", lw=0.6, zorder=4)
                axr.text(vc - 1.0 * u, yc, f"{v:.1f}", ha="right", va="center", zorder=5)
            else:
                axr.text(v + 0.25 * xr[1][1] / 12, yc, f"{v:.1f}", ha="left", va="center", clip_on=False)
            axl.text(-1.0 / wl * 12, yc, lab, ha="right", va="center", clip_on=False)
        fig.text(0.6 / W, (yb + hh + 0.5) / H, title, ha="left", va="bottom")
    ytop = (ybs[0] + hs[0] + head_g + 0.3) / H
    fig.text(lm / W, ytop, "Energy saved [%]", ha="left", va="bottom")
    fig.text((lm + wl + cg) / W, ytop, "Slowdown-bound violation\nratio [%]", ha="left", va="bottom", linespacing=0.95)
    return fig


def fig_scatter(data, paper=None):
    """One panel: the static caps on one line, the load watcher and the two window cases."""
    W = K.COLUMNWIDTH / MM
    H = 36.0
    fig = plt.figure(figsize=(W * MM, H * MM))
    lm, rmg, bm, tm = 9.0, 1.5, 7.5, 1.0
    ax = fig.add_axes([lm / W, bm / H, (W - lm - rmg) / W, (H - bm - tm) / H])
    for s_ in ("top", "right"):
        ax.spines[s_].set_visible(False)
    rows = data["load"]
    ytop = max(11.0, max(r[4] for r in rows) * 1.08)
    # points above 30 % are drawn at the top edge with their value
    CLIP = 30.0
    clipped = {r[0] for r in rows if r[4] > CLIP}
    if clipped:
        ytop = max(11.0, max(r[4] for r in rows if r[0] not in clipped) * 1.6)
        rows = [(k, l, t, e, (ytop * 0.93 if k in clipped else v)) for k, l, t, e, v in rows]
        val = {r[0]: r[4] for r in data["load"]}
    xs = [r[3] for r in rows]
    x0, x1 = min(0.0, min(xs)) - 0.3, max(xs) + 0.25 * (max(xs) - min(0.0, min(xs)))
    ax.set_xlim(x0, x1)
    ax.set_ylim(-0.5 * ytop / 11, ytop)
    xstep = 2 if x1 - x0 <= 14 else 4
    ax.set_xticks(list(range(0, int(x1) + 1, xstep)))
    step = 2 if ytop <= 12 else 5
    ax.set_yticks(list(range(0, int(ytop) + 1, step)))
    sc = ytop / 11   # label offsets were set for an 11 % axis
    st = sorted([r for r in rows if r[2] == "static"], key=lambda r: r[3])
    ax.plot([r[3] for r in st], [r[4] for r in st], color="black", lw=0.6, zorder=1)
    for k, lab, kind, e, v in rows:
        if kind == "static":
            ax.plot(e, v, "o", ms=3.0, mfc="white", mec="black", mew=0.6, zorder=3)
        elif kind == "cmp":
            ax.plot(e, v, "s", ms=3.0, mfc="white", mec="black", mew=0.6, zorder=3)
        elif kind == "win2":
            ax.plot(e, v, "D", ms=3.2, mfc="white", mec="black", mew=0.6, zorder=3)
        else:
            ax.plot(e, v, "D", ms=3.4, mfc="0.55", mec="black", mew=0.6, zorder=3)
    # Off-the-shelf is labeled as the 2.4 GHz end of the static caps; the caps' line is in the legend
    lbl = {"T": ("2.4 GHz\n(Off-the-shelf)", 0.25, 1.6, "left"), "K6": ("2.2 GHz", 0.0, 0.95, "center"),
           "K5": ("2.0 GHz", -0.25, 0.6, "right"), "K4": ("1.8 GHz", -0.25, 0.35, "right"), "K2": ("1.7 GHz", 0.3, -0.2, "left"),
           "L0.2": ("Load watcher", -0.3, 0.15, "right"), "W0.2": ("Own-socket\nwindows", 0.3, 0.35, "left"),
           "X0.2": ("Power-level\nwindows", 0.3, 0.0, "left")}
    lbl.update(data.get("lbl", {}))   # per-data label places
    if clipped:
        for k in clipped:
            t, dx, dy, ha = lbl[k]
            lbl[k] = (t + f" ({val[k]:.0f}%, off the axis)", dx, 0.0, ha)
    xsc = (x1 - x0) / 10.7   # label offsets were set for a 10.7 % wide axis
    for k, lab, kind, e, v in rows:
        if k in lbl:
            t, dx, dy, ha = lbl[k]
            ax.text(e + dx * xsc, v + dy * sc, t, ha=ha, va="center", linespacing=0.95)
    ax.legend(handles=[Line2D([0], [0], color="black", lw=0.6, marker="o", ms=3.0, mfc="white", mec="black", mew=0.6)],
              labels=["static caps"], loc="upper left", frameon=False, handlelength=2.2, borderaxespad=0.2)
    ax.set_xlabel("Energy saved [%]", labelpad=1)
    ax.set_ylabel("Slowdown-bound\nviolation ratio [%]", labelpad=1, linespacing=0.95)
    return fig


def main():
    ap = argparse.ArgumentParser()
    global D, OUTPDF, OUTPNG
    ap.add_argument("--data", default="rqB_baseB_pq", choices=["rqB", "rqB_e05", "rqB_baseB", "rqB_e05_baseB", "rqB_baseB_pq"])
    ap.add_argument("--paper", action="store_true", help="also write OUT_DIR/fig_cpu_scatter.pdf")
    ap.add_argument("--data-dir", default=D, help="directory of the row files")
    ap.add_argument("--out-dir", default=OUTPDF, help="directory of the PDFs and PNGs")
    a = ap.parse_args()
    D, OUTPDF, OUTPNG = a.data_dir, a.out_dir, a.out_dir
    K.setup_fonts()
    data = load(a.data)
    if a.data in ("rqB_baseB", "rqB_baseB_pq"):   # Off-the-shelf is not at 0 % saved: its label to the upper left
        data["lbl"] = {"T": ("2.4 GHz\n(Off-the-shelf)", -0.8, 1.6, "left")}
    if a.data.startswith("rqB_e05"):   # labels apart for the eps = 0.5 points
        data["lbl"] = {"K4": ("1.8 GHz", -0.25, 1.2, "right"), "K2": ("1.7 GHz", 0.3, -0.6, "left"),
                       "W0.2": ("Own-socket\nwindows", 0.3, 1.3, "left"), "X0.2": ("Power-level\nwindows", 0.3, -1.7, "left")}
    os.makedirs(OUTPNG, exist_ok=True)
    sfx = "_" + a.data
    for name, fn in (("fig_cpu_bars", fig_bars), ("fig_cpu_scatter", fig_scatter)):
        fig = fn(data)
        pdf = os.path.join(OUTPDF, name + sfx + ".pdf")
        fig.savefig(pdf, metadata={"CreationDate": None, "Creator": "cs1_fig.py"})
        png = os.path.join(OUTPNG, name + sfx + ".png")
        fig.savefig(png, dpi=300)
        plt.close(fig)
        print(name, pdf, png)
        if a.paper and name == "fig_cpu_scatter":
            fig = fn(data)
            out = os.path.join(OUTPDF, "fig_cpu_scatter.pdf")
            fig.savefig(out, metadata={"CreationDate": None, "Creator": "cs1_fig.py"})
            plt.close(fig)
            print("paper:", out)
    print(json.dumps(data, indent=None)[:600])


if __name__ == "__main__":
    main()
