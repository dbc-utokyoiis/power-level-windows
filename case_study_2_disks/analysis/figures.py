#!/usr/bin/env python3
"""Figures for Section V (Exp 1 and Exp 2), drawn with matplotlib.

usage: python3 -B -I figures.py [--only timeline,notice,results]
                                [--window full|0-1000|680-1000] [--compare-windows] [--runs DIR]
  timeline : run timeline (L, T, Ddk, first run of each; \\textwidth, figure*)  -> fig_timeline.pdf
  notice   : sweep over the notice length (\\columnwidth)                       -> fig_notice.pdf
  results  : energy saved and slowdown-bound violation ratio (\\columnwidth)    -> fig_results_a.pdf
  --window : time range of the timeline (default full = first arrival to last completion)
  --compare-windows : write PNGs of three ranges to figs/ only
  --runs   : directory with the per-run files (default: $CS2_RUNS, or results/runs)

Case labels are read only from the "label" entries of names.json. Numbers come from data/exp1.csv, exp2.csv and
notice.csv; the timeline also reads queries.csv and events.log of each run (runs_lib: qtimes, vol_states, lanes).
Output: PDF, PNG (PDF rendered with pdftoppm at 300 dpi) and SVG in figs/.
Glyphs are TeX Gyre Termes. An OTF (CFF) makes the matplotlib PDF inconsistent in font type, so on first use the
fonts are converted to TrueType with fontTools into CS2_FONT_DIR and embedded as Type 42.
"""
import argparse
import csv
import json
import os
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True   # do not write __pycache__

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
CASE = os.path.join(HERE, "data")
FIGS = os.path.join(HERE, "figs")
NAMES = os.path.join(HERE, "names.json")
FONT_DIR = os.environ.get("CS2_FONT_DIR", os.path.join(HERE, "fonts"))
TERMES_OTF = "/usr/share/texmf/fonts/opentype/public/tex-gyre/texgyretermes-{}.otf"
FAMILY = "TeX Gyre Termes TT"

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager as fm  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

PT = 1 / 72.27                 # TeX pt -> inch
MM = 1 / 25.4                  # mm -> inch
TEXTWIDTH = 516.0 * PT         # IEEEtran conference: \textwidth = 516.0pt, \columnwidth = 252.0pt
COLUMNWIDTH = 252.0 * PT   # IEEEtran conference: \columnwidth = 252.0pt
FS = 7.0   # text size [pt] (at print size)
EPS = r"$\varepsilon$"   # only the symbol is italic in math (digits upright)
OVER = r"(1+$\varepsilon$)$R_q$"
VR = 100 / 30   # number of queries over the bound -> share of the 30 queries [%] (latency violation ratio)
VLAB = "Slowdown-bound violation ratio [%]"
RED = "#b42318"   # wait at the restore gate (colour is redundant; the hatch is distinguishable in black and white)


# ---------- common ----------
def otf_to_ttf(src, dst):
    """Same procedure as fontTools Snippets/otf2ttf.py (CFF cubic curves to quadratic glyf)."""
    from fontTools.ttLib import TTFont, newTable
    from fontTools.pens.cu2quPen import Cu2QuPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    f = TTFont(src)
    order = f.getGlyphOrder()
    gs = f.getGlyphSet()
    quad = {}
    for g in gs.keys():
        pen = TTGlyphPen(gs)
        gs[g].draw(Cu2QuPen(pen, 1.0, reverse_direction=True))
        quad[g] = pen.glyph()
    f["loca"] = newTable("loca")
    f["glyf"] = glyf = newTable("glyf")
    glyf.glyphOrder = order
    glyf.glyphs = quad
    del f["CFF "]
    if "VORG" in f:
        del f["VORG"]
    glyf.compile(f)
    for name, gl in glyf.glyphs.items():
        if hasattr(gl, "xMin"):
            f["hmtx"][name] = (f["hmtx"][name][0], gl.xMin)
    f["maxp"] = maxp = newTable("maxp")
    maxp.tableVersion = 0x00010000
    for a in ("maxZones", "maxTwilightPoints", "maxStorage", "maxFunctionDefs", "maxInstructionDefs",
              "maxStackElements", "maxSizeOfInstructions"):
        setattr(maxp, a, 0)
    maxp.maxZones = 1
    maxp.maxComponentElements = max(len(getattr(g, "components", []) or []) for g in glyf.glyphs.values())
    maxp.compile(f)
    post = f["post"]
    post.formatType, post.extraNames, post.mapping, post.glyphOrder = 2.0, [], {}, order
    f.sfntVersion = "\000\001\000\000"
    for rec in f["name"].names:   # give only the family a different name so it is not confused with the system OTF of the same name
        if rec.nameID in (1, 16):
            rec.string = FAMILY
    f.save(dst)


def setup_fonts():
    os.makedirs(FONT_DIR, exist_ok=True)
    for st in ("regular", "italic", "bold"):
        dst = os.path.join(FONT_DIR, f"texgyretermes-{st}.ttf")
        if not os.path.exists(dst):
            otf_to_ttf(TERMES_OTF.format(st), dst)
        fm.fontManager.addfont(dst)
    plt.rcParams.update({
        "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "path",
        "font.family": FAMILY, "font.size": FS,
        "mathtext.fontset": "custom", "mathtext.rm": FAMILY, "mathtext.it": f"{FAMILY}:italic",
        "mathtext.bf": f"{FAMILY}:bold", "mathtext.cal": FAMILY, "mathtext.sf": FAMILY,
        "mathtext.tt": FAMILY, "mathtext.default": "it",
        "axes.linewidth": 0.5, "xtick.major.width": 0.5, "ytick.major.width": 0.5,
        "xtick.major.size": 2.0, "ytick.major.size": 2.0, "xtick.major.pad": 1.5, "ytick.major.pad": 1.5,
        "xtick.labelsize": FS, "ytick.labelsize": FS, "axes.labelsize": FS, "legend.fontsize": FS,
        "hatch.linewidth": 0.4, "lines.linewidth": 0.8, "axes.unicode_minus": True,
        "savefig.dpi": 300,
    })


def names():
    return {k: v["label"] for k, v in json.load(open(NAMES)).items() if not k.startswith("_")}


# Length of the Off-the-shelf (T) timer [sec], selected by "_T_timer" in names.json (default 10).
# 10: exp1.csv method "T" and run s1g60_x28e1_T_s1; 30: method "T30" and run s1g60_x28e1_T30_s1_r2.
T_RUNS = {10: ("T", "s1g60_x28e1_T_s1"), 30: ("T30", "s1g60_x28e1_T30_s1_r2")}


def t_timer():
    return int(json.load(open(NAMES)).get("_T_timer", 10))


def t_method():
    return T_RUNS[t_timer()][0]


def read_csv(path):
    return list(csv.DictReader(l for l in open(path) if not l.startswith("#") and l.strip()))


def save(fig, stem, pdf_dir=FIGS, png_only=False):
    os.makedirs(FIGS, exist_ok=True)
    out = []
    if not png_only:
        pdf = os.path.join(pdf_dir, stem + ".pdf")
        fig.savefig(pdf, metadata={"CreationDate": None, "Creator": "figures.py"})
        svg = os.path.join(FIGS, stem + ".svg")
        fig.savefig(svg, metadata={"Date": None})
        out += [pdf, svg]
        src = pdf
    else:
        src = os.path.join(FIGS, "figures_tmp.pdf")
        fig.savefig(src)
    png = os.path.join(FIGS, stem + ".png")
    if shutil.which("pdftoppm"):
        subprocess.run(["pdftoppm", "-r", "300", "-png", "-singlefile", src, png[:-4]], check=True)
    else:
        fig.savefig(png, dpi=300)
    out.append(png)
    plt.close(fig)
    return out


def text_w(fig, s, size=FS):
    """Width of a string [mm], measured by rendering with Agg (same glyph metrics as the PDF)."""
    t = fig.text(0, 0, s, fontsize=size)
    w = t.get_window_extent(fig.canvas.get_renderer()).width / fig.dpi / MM
    t.remove()
    return w


def fit_label(fig, s, maxw, size=FS):
    """Break a label that does not fit in maxw [mm] at word boundaries (e.g. "Power-level windows" -> 2 lines)."""
    if text_w(fig, s, size) <= maxw:
        return s
    lines, cur = [], ""
    for w in s.split(" "):
        t = (cur + " " + w).strip()
        if cur and text_w(fig, t, size) > maxw:
            lines.append(cur)
            cur = w
        else:
            cur = t
    lines.append(cur)
    return "\n".join(lines)


# ---------- (a) run timeline ----------
TL_KEYS = ["L", "T", "Ddk"]   # first run of each method (L is B1)
LH, BH = 1.9, 1.45   # height of a query lane and of a bar [mm]
VH = 1.05   # height of a volume lane [mm]
VOL_FILL = {"stopping": "#c4c4c4", "off": "#6a6a6a"}   # stopping / stopped (restoring is hatched)
HATCH_GATE, HATCH_REST = "xxxxxx", "//////"
KEY_LH = 2.9   # height of one legend row [mm]


# Directories holding the per-run files (the first that has the run is used).
RUN_DIRS = [os.environ.get("CS2_RUNS", os.path.join(ROOT, "results", "runs"))]


def tl_load(runs, br):
    data = {}
    for k in TL_KEYS:
        run = os.path.join(runs, T_RUNS[t_timer()][1] if k == "T" else br.M[k][1])
        rows = sorted(csv.DictReader(open(os.path.join(run, "queries.csv"))), key=lambda r: int(r["idx"]))
        t0 = min(float(r["arrival"]) for r in rows)
        t1 = max(float(r["t_end"]) for r in rows)
        qs = [br.qtimes(r, t0) for r in rows]   # (arrival, start of gate wait, launch, end, tenant)
        ln, n = br.lanes([(q[0], q[3] + 4.0, q) for q in qs])   # pack arrival-to-end intervals into non-overlapping lanes (4 sec gap)
        st = br.vol_states(k, t0, t1, run=run)
        vs = {v: [(b0 - t0, b1 - t0, s) for b0, b1, s in st[v]] for v in br.VOLS}
        data[k] = dict(lanes=ln, n=n, vols=vs, span=t1 - t0)
    return data


def fig_timeline(nm, data, vols, window):
    span = max(d["span"] for d in data.values())
    if window == "full":
        x0, x1, step = 0.0, span, 200
    else:
        x0, x1 = (float(v) for v in window.split("-"))
        step = 100 if x1 - x0 > 500 else 50
    nl = max(d["n"] for d in data.values())
    W = TEXTWIDTH / MM
    left, right = 18.5, 1.0   # width of the left name column (fits "volume v1-v4") and right margin [mm]
    key_h, gap_key = 2 * KEY_LH, 0.6
    band = nl * LH + 0.5 + 4 * VH
    gap_m = 1.7
    axis_h = 7.0
    top = key_h + gap_key
    H = top + 3 * band + 2 * gap_m + axis_h
    fig = plt.figure(figsize=(W * MM, H * MM))
    ax_h = 3 * band + 2 * gap_m
    ax = fig.add_axes([left / W, axis_h / H, (W - left - right) / W, ax_h / H])
    ax.set_xlim(x0, x1)
    ax.set_ylim(ax_h, 0)   # y is mm from the top
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_position(("outward", 1.5))
    ax.set_yticks([])
    import math
    ticks = [t for t in range(int(math.ceil(x0 / step) * step), int(x1) + 1, step)]
    ax.set_xticks(ticks)
    ax.set_xlabel("time since the first arrival [sec]", labelpad=1.2)
    for t in ticks:   # time tick lines (to read the three methods on the same time axis)
        ax.axvline(t, color="0.85", lw=0.3, zorder=0)
    yb = 0.0
    lab_x = -0.8 / ((W - left - right)) * 1.0   # 0.8 mm left of the axis (fraction of the axis width)
    for k in TL_KEYS:
        d = data[k]
        # query lanes
        for j, s0, s1, q in d["lanes"]:
            a, gs, ln, en, _ = q
            yc = yb + j * LH + LH / 2
            y0 = yc - BH / 2
            if gs - a > 1.0:   # wait in the queue (a free MPL slot, or the gate wait of the query ahead)
                ax.add_patch(Rectangle((a, y0), gs - a, BH, fc="white", ec="black", lw=0.4, zorder=2))
            if ln - gs > 0.3:   # wait at the domain-ready gate (power)
                ax.add_patch(Rectangle((gs, y0), ln - gs, BH, fc="white", ec=RED, lw=0.4, hatch=HATCH_GATE, zorder=2))
            ax.add_patch(Rectangle((ln, y0), en - ln, BH, fc="black", ec="none", zorder=3))
            ax.plot([a, a], [y0 - 0.25, y0 + BH + 0.25], color="black", lw=0.6, solid_capstyle="butt", zorder=4)
        ax.text(lab_x, yb + nl * LH / 2, fit_label(fig, nm[k], left - 1.6), transform=ax.get_yaxis_transform(),
                ha="right", va="center", linespacing=1.0)
        # volume lanes (v1..v4 from the top)
        yv = yb + nl * LH + 0.5
        for i, v in enumerate(vols):
            yy = yv + i * VH
            ax.add_patch(Rectangle((x0, yy), x1 - x0, VH, fc="white", ec="0.55", lw=0.3, zorder=1))
            for b0, b1, s in d["vols"][v]:
                if s == "restore":
                    ax.add_patch(Rectangle((b0, yy), b1 - b0, VH, fc="white", ec="black", lw=0.3,
                                           hatch=HATCH_REST, zorder=2))
                else:
                    ax.add_patch(Rectangle((b0, yy), b1 - b0, VH, fc=VOL_FILL[s], ec="none", zorder=2))
        ax.text(lab_x, yv + 2 * VH, f"volume {vols[0]}–{vols[-1]}", transform=ax.get_yaxis_transform(),
                ha="right", va="center")
        yb += band + gap_m
    # legend (2 rows: queries, volumes)
    kax = fig.add_axes([0, (H - key_h) / H, 1, key_h / H])
    kax.set_xlim(0, W)
    kax.set_ylim(key_h, 0)
    kax.axis("off")
    sw, sh = 4.2, BH
    xend = []

    def item(x, yk, draw, label):
        draw(x, yk)
        kax.text(x + sw + 0.9, yk, label, va="center", ha="left")
        return x + sw + 0.9 + text_w(fig, label) + 3.4

    def line(yk, head, items):
        x = left
        if head:
            kax.text(x, yk, head, va="center", ha="left")
            x += text_w(fig, head) + 1.6
        for draw, label in items:
            x = item(x, yk, draw, label)
        xend.append(x)
    box = lambda h, **kw: (lambda x, yk: kax.add_patch(Rectangle((x, yk - h / 2), sw, h, **kw)))  # noqa: E731
    line(KEY_LH / 2, "queries:", [
        (lambda x, yk: kax.plot([x + sw / 2] * 2, [yk - sh / 2 - 0.25, yk + sh / 2 + 0.25], color="black", lw=0.6),
         "arrival"),
        (box(sh, fc="white", ec="black", lw=0.4), "queued (two run at a time)"),
        (box(sh, fc="white", ec=RED, lw=0.4, hatch=HATCH_GATE), "waiting for a restore"),
        (box(sh, fc="black", ec="none"), "running")])
    line(KEY_LH * 1.5, f"volumes {vols[0]}–{vols[-1]} (rows top to bottom):", [
        (box(VH, fc="white", ec="0.55", lw=0.3), "spinning"),
        (box(VH, fc=VOL_FILL["stopping"], ec="none"), "stopping"),
        (box(VH, fc=VOL_FILL["off"], ec="none"), "stopped"),
        (box(VH, fc="white", ec="black", lw=0.3, hatch=HATCH_REST), "restoring")])
    x = max(xend)
    return fig, (W / 10, H / 10), x


# ---------- (c) notice length ----------
NX = {"0": 0, "20": 20, "40": 40, "70": 70}
XINF = 96   # x position of "all arrivals known" (a break mark separates it from 70)


def mean(v):
    return sum(v) / len(v)


def fig_notice(nm):
    nrows = [r for r in read_csv(os.path.join(CASE, "notice.csv")) if r["notice_s"] in NX]
    e1 = read_csv(os.path.join(CASE, "exp1.csv"))
    ddk = [r for r in e1 if r["method"] == "Ddk"]   # all arrivals known = the 3 runs of Ddk (exp1.csv, same runs as Fig. 5)
    T = [r for r in e1 if r["method"] == t_method() and r.get("plot_fig3a", "1") == "1"]
    xs = [NX[r["notice_s"]] for r in nrows]
    W = COLUMNWIDTH / MM
    H = 47.2
    fig = plt.figure(figsize=(W * MM, H * MM))
    lm, rm = 7.0, 1.2
    b2, h2, gap, h1 = 7.0, 11.5, 3.4, 22.0
    ax1 = fig.add_axes([lm / W, (b2 + h2 + gap) / H, (W - lm - rm) / W, h1 / H])
    ax2 = fig.add_axes([lm / W, b2 / H, (W - lm - rm) / W, h2 / H], sharex=ax1)
    for ax in (ax1, ax2):
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
    xl = (-4, XINF + 4)
    ax1.set_xlim(*xl)
    # top: queries over the bound
    st = {"0.2": dict(col="over_eps02", ls="-", mfc="black"), "0.5": dict(col="over_eps05", ls="--", mfc="white")}
    for e, s in st.items():
        ys = [float(r[s["col"]]) * VR for r in nrows]
        ax1.plot(xs, ys, ls=s["ls"], color="black", lw=0.8, marker="o", ms=3.2, mfc=s["mfc"], mec="black", mew=0.7,
                 zorder=3)
        runs = [float(r[s["col"]]) * VR for r in ddk]
        m = mean(runs)
        ax1.errorbar([XINF], [m], yerr=[[m - min(runs)], [max(runs) - m]], fmt="o", ms=3.2, mfc=s["mfc"], mec="black",
                     mew=0.7, ecolor="black", elinewidth=0.6, capsize=1.6, capthick=0.6, zorder=3)
        tv = mean([float(r[s["col"]]) for r in T]) * VR
        ax1.plot(xl, [tv, tv], ls=":", color="black", lw=0.7, zorder=2)
        ax1.plot([xl[1] - 1.2], [tv], marker="s", ms=2.6, mfc=s["mfc"], mec="black", mew=0.6, ls="none", zorder=3,
                 clip_on=False)
    ax1.set_ylim(0, 120)
    ax1.set_yticks([0, 25, 50, 75, 100])
    ax1.text(0.0, 1.02, VLAB, transform=ax1.transAxes, ha="left", va="bottom")
    # label of the all-arrivals-known point (right end): right-aligned above the point (from names.json; wrapped if long)
    yinf = max(float(r["over_eps02"]) for r in ddk) * VR
    ax1.text(xl[1], yinf + 2.6 * VR, fit_label(fig, nm["Ddk"], 13.0), ha="right", va="bottom", linespacing=1.0)
    # label of the solid/dashed series (Power-level windows with varying notice), written beside the line (Ddk_notice in names.json)
    ax1.text(24, 18.5 * VR, nm["Ddk_notice"].format(n="$n$"), ha="left", va="center")
    # The Off-the-shelf dotted line and the square at the right end are references (no notice, mean of 3 runs); its name is written above the line
    thi = max(mean([float(r[s["col"]]) for r in T]) for s in st.values()) * VR
    ax1.text(27, thi + 0.9 * VR, f"{nm['T']} (w/ {t_timer()} sec, no notice), mean of 3 runs", ha="left", va="bottom")
    # legend (eps lines and marks) in one row in the top margin
    hs = [Line2D([], [], ls=s["ls"], color="black", lw=0.8, marker="o", ms=3.2, mfc=s["mfc"], mec="black", mew=0.7)
          for s in st.values()]
    ax1.legend(hs, [EPS + " = 0.2", EPS + " = 0.5"], loc="lower right", bbox_to_anchor=(1.0, 0.985), ncol=2,
               frameon=False, handlelength=2.6, handletextpad=0.4, columnspacing=1.0, borderpad=0.0, borderaxespad=0.0)
    # bottom: AC energy saved (against Baseline, positive upward)
    ys = [-float(r["ac_pct_vs_Lmean"]) for r in nrows]
    ax2.plot(xs, ys, ls="-", color="black", lw=0.8, marker="o", ms=3.2, mfc="black", mec="black", zorder=3)
    runs = [-float(r["ac_pct_vs_Lmean"]) for r in ddk]
    m = mean(runs)
    ax2.errorbar([XINF], [m], yerr=[[m - min(runs)], [max(runs) - m]], fmt="o", ms=3.2, mfc="black", mec="black",
                 ecolor="black", elinewidth=0.6, capsize=1.6, capthick=0.6, zorder=3)
    tv = mean([-float(r["ac_pct_vs_Lmean"]) for r in T])
    ax2.plot(xl, [tv, tv], ls=":", color="black", lw=0.7, zorder=2)
    ax2.set_ylim(0, 15)
    ax2.set_yticks([0, 5, 10, 15])
    ax2.text(0.0, 1.02, f"Energy saved against {nm['L']} [%]", transform=ax2.transAxes, ha="left", va="bottom")
    ax2.set_xticks([0, 20, 40, 70, XINF])
    # tick label of the all-arrivals-known point (Ddk) also from names.json ("notice_all"; "all" if absent)
    ax2.set_xticklabels(["0", "20", "40", "70", nm.get("notice_all", "all")])
    plt.setp(ax1.get_xticklabels(), visible=False)
    ax2.set_xlabel("notice before each arrival [sec]", labelpad=1.0)
    # break between 70 and infinity (both x axes)
    xb = (70 + XINF) / 2
    for ax in (ax1, ax2):
        ax.plot([xb - 1.2, xb + 1.2], [-0.03, 0.03], transform=ax.get_xaxis_transform(), color="black", lw=0.6,
                clip_on=False, zorder=5)
        ax.plot([xb + 0.4, xb + 2.8], [-0.03, 0.03], transform=ax.get_xaxis_transform(), color="black", lw=0.6,
                clip_on=False, zorder=5)
    return fig, (W / 10, H / 10)


# ---------- (b) Fig. 5: energy saved and violation ratio ----------
def rng(v):
    lo, hi = min(v), max(v)
    return f"{lo:.0f}" if round(lo) == round(hi) else f"{lo:.0f}–{hi:.0f}"


def fig_results(nm):
    e1 = read_csv(os.path.join(CASE, "exp1.csv"))
    e2 = read_csv(os.path.join(CASE, "exp2.csv"))
    by1 = lambda m: [r for r in e1 if r["method"] == m and r.get("plot_fig3a", "1") == "1"]  # noqa: E731
    by2 = lambda s, m: [r for r in e2 if r["seed"] == s and r["method"] == m]  # noqa: E731
    # rows: (group, trace name, method, run rows, saving column, over-bound column, bar kind, wait note)
    # Exp 1 has no Baseline row; Off-the-shelf has two rows (10 sec and 30 sec timers)
    rows1 = [("T10", by1("T"), "cmp"), ("T30", by1("T30"), "cmp"), ("Ddk", by1("Ddk"), "win")]
    lab1 = {"T10": f"{nm['T']} (w/ 10 sec)", "T30": f"{nm['T']} (w/ 30 sec)", "Ddk": nm["Ddk"]}
    rows2 = []
    for s in ("1", "2", "3"):
        rows2 += [(s, "Uncomb", by2(s, "Uncomb"), "cmp"), (s, "Comb", by2(s, "Comb"), "win")]
    W = COLUMNWIDTH / MM
    rh = 3.2   # row height [mm]
    bt = 0.65 * rh   # bar thickness
    tgap = 0.3 * rh   # gap between traces
    lm, cg, rmg = 23.0, 3.6, 0.6   # left name column, gap between columns, right margin [mm]
    head_top, head_g = 6.0, 3.3   # column headings (two lines on the right), group headings
    xgap = 2.6   # gap between Exp 1 and Exp 2 [mm]
    tick_h = 3.6
    h1 = 3 * rh
    h2 = 6 * rh + 2 * tgap
    H = head_top + head_g + h1 + xgap + head_g + h2 + tick_h + 0.6
    fig = plt.figure(figsize=(W * MM, H * MM))
    lm = max(lm, max(text_w(fig, v) for v in lab1.values()) + 2.6)   # make the left column wide enough for the longest name (1 mm spare on the left)
    aw = W - lm - cg - rmg
    wl, wr = aw * 2 / 5, aw * 3 / 5
    yb2 = tick_h
    yb1 = yb2 + h2 + head_g + xgap
    axes = {}
    for g, (yb, hh) in (("1", (yb1, h1)), ("2", (yb2, h2))):
        axl = fig.add_axes([lm / W, yb / H, wl / W, hh / H])
        axr = fig.add_axes([(lm + wl + cg) / W, yb / H, wr / W, hh / H])
        for ax, xl in ((axl, (0, 22)), (axr, (0, 120))):
            for s in ("top", "right", "bottom"):
                ax.spines[s].set_visible(False)
            ax.set_xlim(*xl)
            ax.set_ylim(hh, 0)
            ax.set_yticks([])
        axl.set_xticks([0, 10, 20])
        axr.set_xticks([0, 50, 100])
        if g == "1":
            axl.tick_params(axis="x", length=0, labelbottom=False)
            axr.tick_params(axis="x", length=0, labelbottom=False)
        axes[g] = (axl, axr, hh)
    fill = {"win": dict(fc="0.55", ec="black"), "cmp": dict(fc="white", ec="black")}
    offs = (-0.08 * rh, 0.0, 0.08 * rh)

    def draw_row(axl, axr, yc, runs, kind, base, ocol, wait=None):
        # saving [%] from kJ (the % columns of the CSV are rounded to 0.1, and their mean can differ by 0.1)
        sv = [(1 - float(r["ac_kJ"]) / base) * 100 for r in runs]
        ov = [float(r[ocol]) * VR for r in runs]
        # no per-run points; the bar value (mean of 3 runs) is printed (one decimal in both columns)
        ms = mean(sv)
        axl.add_patch(Rectangle((0, yc - bt / 2), ms, bt, lw=0.5, **fill[kind], zorder=2))
        axl.text(ms + 0.6, yc, f"{ms:.1f}", ha="left", va="center", clip_on=False)
        mo = mean(ov)
        if mo > 0:
            axr.add_patch(Rectangle((0, yc - bt / 2), mo, bt, lw=0.5, **fill[kind], zorder=2))
        lab = f"{mo:.1f}"
        xe = mo + 0.9 * VR
        axr.text(xe, yc, lab if wait is None or mo > 50 else f"{lab} ({wait:.0f} sec)",
                 ha="left", va="center", clip_on=False)
        if wait is not None and mo > 50:   # inside a long white bar, print the total restore wait (mean of 3 runs)
            axr.text(1.1 * VR, yc, f"({wait:.0f} sec)", ha="left", va="center", zorder=3)

    base1 = mean([float(r["ac_kJ"]) for r in by1("L")])   # Exp 1 reference = mean of the 3 L runs
    base2 = {s: float([r for r in by2(s, "L2") if r["run"] == "1"][0]["ac_kJ"]) for s in ("1", "2", "3")}   # first L2 run
    axl, axr, hh = axes["1"]
    for i, (m, runs, kind) in enumerate(rows1):
        yc = i * rh + rh / 2
        wait = mean([float(r["gate_wait_s"]) for r in runs])
        draw_row(axl, axr, yc, runs, kind, base1, "over_eps02", wait)
        axl.text(-1.0 / wl * 22, yc, lab1[m], ha="right", va="center", clip_on=False)
    axl, axr, hh = axes["2"]
    tname = {"1": "Trace 1", "2": "Trace 2", "3": "Trace 3\n(densest)"}
    for i, (s, m, runs, kind) in enumerate(rows2):
        t = i // 2
        yc = i * rh + t * tgap + rh / 2
        draw_row(axl, axr, yc, runs, kind, base2[s], "over_eps05")
        axl.text(-1.0 / wl * 22, yc, nm[m], ha="right", va="center", clip_on=False)
        if i % 2 == 0:
            fig.text(0.6 / W, 1 - (H - (yb2 + h2 - (yc + rh / 2))) / H, tname[s], ha="left", va="center",
                     linespacing=0.95)
    # group headings (eps is written here) and column headings
    fig.text(0.6 / W, (yb1 + h1 + 0.5) / H, "Exp 2-A: one dispatcher, " + EPS + " = 0.2", ha="left", va="bottom")
    fig.text(0.6 / W, (yb2 + h2 + 0.5) / H, "Exp 2-B: two tenants, " + EPS + " = 0.5", ha="left", va="bottom")
    ytop = (yb1 + h1 + head_g + 0.3) / H
    fig.text(lm / W, ytop, "Energy saved [%]", ha="left", va="bottom")
    fig.text((lm + wl + cg) / W, ytop, "Slowdown-bound violation\nratio [%]", ha="left", va="bottom",
             linespacing=0.95)
    return fig, (W / 10, H / 10)


# ---------- main ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="timeline,notice,results")
    ap.add_argument("--window", default="full")
    ap.add_argument("--compare-windows", action="store_true")
    ap.add_argument("--runs", default=None)
    a = ap.parse_args()
    setup_fonts()
    nm = names()
    todo = a.only.split(",")
    if "timeline" in todo:
        sys.path.insert(0, HERE)
        import runs_lib as br
        runs = a.runs or next(d for d in RUN_DIRS if os.path.isdir(os.path.join(d, T_RUNS[t_timer()][1])))
        data = tl_load(runs, br)
        fig, sz, xend = fig_timeline(nm, data, br.VOLS, a.window)
        print("timeline", a.window, "%.2f x %.2f cm" % sz, "key ends at %.1f mm" % xend, *save(fig, "fig_timeline"))
        if a.compare_windows:
            for w in ("full", "0-1000", "680-1000"):
                fig, sz, _ = fig_timeline(nm, data, br.VOLS, w)
                print("  compare", w, *save(fig, "cmp_timeline_" + w, png_only=True))
    if "notice" in todo:
        fig, sz = fig_notice(nm)
        print("notice", "%.2f x %.2f cm" % sz, *save(fig, "fig_notice"))
    if "results" in todo:
        fig, sz = fig_results(nm)
        print("results_a", "%.2f x %.2f cm" % sz, *save(fig, "fig_results_a"))


if __name__ == "__main__":
    main()
