"""Figure style shared with Case Study 2's figures: TeX Gyre Termes at 7 pt, IEEEtran column width, thin lines.
The font is converted once from the TeX Gyre Termes OpenType files to TrueType (FONT_DIR) so that matplotlib embeds it
as Type 42. Environment: FIG_FONT_DIR (where the converted fonts go, default ~/.cache/figstyle-fonts) and TERMES_OTF
(the OTF path pattern with {} for regular, italic or bold; default: the TeX Live system path).
"""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager as fm  # noqa: E402

FONT_DIR = os.environ.get("FIG_FONT_DIR", os.path.join(os.path.expanduser("~"), ".cache", "figstyle-fonts"))
TERMES_OTF = os.environ.get("TERMES_OTF", "/usr/share/texmf/fonts/opentype/public/tex-gyre/texgyretermes-{}.otf")
FAMILY = "TeX Gyre Termes TT"
PT = 1 / 72.27                 # TeX pt -> inch
MM = 1 / 25.4                  # mm -> inch
TEXTWIDTH = 516.0 * PT         # IEEEtran conference: \textwidth = 516.0pt, \columnwidth = 252.0pt
COLUMNWIDTH = 252.0 * PT
FS = 7.0                       # font size [pt] at print size
EPS = r"$\varepsilon$"


def otf_to_ttf(src, dst):
    """Convert an OpenType (CFF) font to TrueType, as fontTools' Snippets/otf2ttf.py does."""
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
    for rec in f["name"].names:   # a family name of its own, so that it is not confused with the OTF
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


def text_w(fig, s, size=FS):
    """Width of a string [mm], measured with the Agg renderer."""
    t = fig.text(0, 0, s, fontsize=size)
    w = t.get_window_extent(fig.canvas.get_renderer()).width / fig.dpi / MM
    t.remove()
    return w

