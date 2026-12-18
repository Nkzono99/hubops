"""Figures drawn for a progress slide, in one style (matplotlib).

A card's ``make_fig.py`` imports this instead of repeating the font, the sizes and the colours::

    import sys
    from pathlib import Path
    HERE = Path(__file__).resolve().parent
    hub = next(p for p in HERE.parents if (p / ".hub" / "runtime").is_dir())
    sys.path.insert(0, str(hub / ".hub/runtime/lib/slidestyle"))
    import slidefig as sf

    fig, ax = sf.figure("below")              # sized for the layout the slide will get
    ax.plot(x, y, color=sf.BLUE)
    sf.end_label(ax, x, y, "接合あり")         # the name at the line, in ink (mark=sf.BLUE adds a dot of the line's colour)
    sf.reference(ax, 0.0, "接合なし")          # a control: gray, dashed, named
    sf.save(fig, HERE / "fig.png")

What the style fixes, and why:

* **Size.** ``figure(kind)`` gives the figure the shape of the box the build puts it in (lib/hubops/slides.py):
  ``below`` (text under a wide figure), ``beside`` (text to the right), ``full`` and ``bleed``
  (``layout = "full" | "bleed"`` in the card), ``inset`` (the small figure beside the title) and
  ``corner`` (an inset in a corner of the figure). One inch of figure is 100 pt of slide, so type
  set with ``pt(20)`` is as large as the 20 pt text of the slide; the defaults are 20 pt for names
  and values, 17 pt for ticks.
* **Ink.** Text, values and axes are ink or gray, never a series colour; colour only tells series
  apart. Grid and axes recede. The orange ``ACCENT`` is the slide's emphasis (the same orange as
  ``**key**`` in the text) and is kept for the one thing the slide is about, not used as a series.
* **Series colours** are ``SERIES`` in this order, never cycled past the sixth (fold the rest into
  gray, or split the figure). The order was chosen with a colour-vision-deficiency check: adjacent
  slots stay apart for protan and deutan readers (worst pair 14.8 in OKLab x100; 8 is the target),
  and the first four also pass with every pair compared, for scatter plots and small multiples.
  ``AMBER`` is light on white (contrast 2.5): name it at the mark, which the style asks for anyway.
  ``GRAY`` is for a control or a reference, dashed and named.
* **Direction of colour.** A rise or a positive value is warm, a fall or a negative value is blue:
  ``WARM`` and ``COOL`` are one-hue ramps, ``DIVERGING`` runs blue - light gray - red-brown with
  the neutral in the middle (``signed(limit)`` gives the norm and the map for a field).
* **A schematic says so.** ``schematic(fig)`` writes 模式図 in the corner of a figure that is not
  a plot of results.

``python slidefig.py OUT.png`` draws a sample sheet of the style. Only matplotlib and numpy are needed.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, SymLogNorm, TwoSlopeNorm  # noqa: E402

# ---------------------------------------------------------------- sizes

SCALE = 100.0            # slide points per inch of figure: an 8.8 in figure is placed 880 pt wide
DPI = 220
SIZES = {                # inches; the boxes of lib/hubops/slides.py divided by SCALE
    "below": (8.8, 3.5),     # text under the figure: two lines and the small print fit below
    "beside": (4.2, 4.2),    # text to the right of a square figure
    "full": (9.2, 4.48),     # layout = "full": the page under the title
    "bleed": (9.2, 5.02),    # layout = "bleed": the page, no title
    "inset": (2.0, 0.72),    # beside the title: 72 pt high, at most 200 pt wide
    "corner": (1.6, 1.1),    # inset_at = a corner of the figure, 110 pt high
}
LINE_IN = 0.42           # one line of slide text and the gap above it, in inches of figure


def pt(slide_points: float) -> float:
    """The matplotlib font size that shows as ``slide_points`` on the slide."""
    return slide_points * 72.0 / SCALE


# ---------------------------------------------------------------- colours

INK, MUTED, FAINT, GRID = "#111111", "#6B6B6B", "#B4B4B4", "#E4E6E8"
ACCENT = "#E36C0A"       # emphasis, as in the slide's text; not a series colour
BLUE, RED, AMBER, TEAL, PURPLE, GREEN = "#1F6BA0", "#B54B2C", "#D9A21B", "#2A9D8F", "#6F52A0", "#5E8C31"
GRAY = "#747B83"         # a control or a reference
SERIES = (BLUE, RED, AMBER, TEAL, PURPLE, GREEN)
BODY = "#A4A9AF"         # a solid body in a field (ground, a grain, a conductor)

WARM = LinearSegmentedColormap.from_list("slide_warm", ["#FBEADB", "#F2B98A", "#DD7F45", "#B54B2C", "#7A2A16"])
COOL = LinearSegmentedColormap.from_list("slide_cool", ["#E3EEF6", "#A9CBE3", "#5E9BC6", "#1F6BA0", "#123F63"])
DIVERGING = LinearSegmentedColormap.from_list(
    "slide_diverging", ["#123F63", "#1F6BA0", "#7FB0D3", "#EEF0F1", "#E3A27C", "#B54B2C", "#6E2414"])
for _cmap in (WARM, COOL, DIVERGING):
    try:
        matplotlib.colormaps.register(_cmap)
    except ValueError:       # imported twice
        pass


def signed(limit: float, linear: float | None = None, low: float | None = None) -> dict:
    """``norm`` and ``cmap`` for a field with both signs, zero at the neutral middle of DIVERGING:
    ``ax.pcolormesh(x, y, phi, **sf.signed(100))``. ``low`` sets a different negative end
    (``signed(6, low=-30)``); ``linear`` makes the scale logarithmic outside +-linear, for a field
    that spans decades."""
    if linear:
        return {"norm": SymLogNorm(linthresh=linear, vmin=low if low is not None else -limit, vmax=limit), "cmap": DIVERGING}
    return {"norm": TwoSlopeNorm(vmin=low if low is not None else -limit, vcenter=0.0, vmax=limit), "cmap": DIVERGING}


# ---------------------------------------------------------------- the style

FONT_FILES = (
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
)
FONT_NAMES = ("Noto Sans CJK JP", "Noto Sans JP", "Hiragino Sans", "Yu Gothic", "IPAexGothic")


def _font() -> str | None:
    """The family for Japanese text: $SLIDEFIG_FONT (a file), a known file, or an installed family."""
    for path in (os.environ.get("SLIDEFIG_FONT", ""),) + FONT_FILES:
        if path and Path(path).is_file():
            font_manager.fontManager.addfont(path)
            return font_manager.FontProperties(fname=path).get_name()
    known = {f.name for f in font_manager.fontManager.ttflist}
    return next((name for name in FONT_NAMES if name in known), None)


def use() -> None:
    """Set the style (called on import; call again after something else changed rcParams)."""
    family = _font()
    if family is None:
        print("slidefig: no Japanese font found; set SLIDEFIG_FONT to a font file", file=sys.stderr)
    plt.rcParams.update({
        **({"font.family": family} if family else {}),
        "font.size": pt(20), "axes.labelsize": pt(20), "axes.titlesize": pt(20),
        "xtick.labelsize": pt(17), "ytick.labelsize": pt(17), "legend.fontsize": pt(17),
        "text.color": INK, "axes.labelcolor": INK, "axes.titlecolor": INK,
        "xtick.color": "#404040", "ytick.color": "#404040",
        "axes.edgecolor": "#808080", "axes.linewidth": 0.8,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRID, "grid.linewidth": 0.7, "axes.axisbelow": True,
        "axes.prop_cycle": matplotlib.cycler(color=SERIES),
        "lines.linewidth": 2.2, "lines.markersize": 8, "lines.solid_capstyle": "round",
        "patch.linewidth": 0.0, "legend.frameon": False,
        "axes.unicode_minus": True, "mathtext.fontset": "dejavusans",
        "figure.facecolor": "white", "savefig.facecolor": "white", "figure.dpi": 110, "savefig.dpi": DPI,
        "image.cmap": "slide_diverging",
    })


use()


def figure(kind: str = "below", nrows: int = 1, ncols: int = 1, text: int = 0, **kwargs):
    """A figure the shape of its place on the slide, and its axes: ``fig, ax = figure("below")``.
    ``text`` is the number of lines of slide text kept under a ``full`` or ``bleed`` figure (the
    figure is made that much lower, so that it still fills the width). The layout is constrained,
    so labels are not cut; pass ``layout=None`` and adjust the subplots when panels must line up
    with something by hand. Field panels (``sharex``, ``sharey``, ``gridspec_kw`` ...) go through."""
    if kind not in SIZES:
        raise ValueError(f"kind is one of {', '.join(SIZES)}")
    w, h = SIZES[kind]
    if text and kind in ("full", "bleed"):
        h -= LINE_IN * text
    kwargs.setdefault("layout", "constrained")
    fig, axes = plt.subplots(nrows, ncols, figsize=kwargs.pop("figsize", (w, h)), **kwargs)
    return fig, axes


def save(fig, path, **kwargs) -> Path:
    """Write the figure at the size it was made (no tight crop: the shape is the slide's) and close it."""
    path = Path(path)
    fig.savefig(path, dpi=kwargs.pop("dpi", DPI), **kwargs)
    plt.close(fig)
    return path


# ---------------------------------------------------------------- names and values on the figure

def label(ax, x, y, text, *, dx: float = 0, dy: float = 0, ha: str = "left", va: str = "center",
          size: float = 17, color: str = INK, plate: bool = False, **kwargs):
    """A name or a value at a data point, in ink, offset by (dx, dy) slide points. ``plate`` puts it
    on a white plate, for a label over a field or a crowded plot."""
    box = dict(facecolor="white", edgecolor="none", alpha=0.85, pad=1.5) if plate else None
    return ax.annotate(text, (x, y), xytext=(dx * 72 / SCALE, dy * 72 / SCALE), textcoords="offset points",
                       ha=ha, va=va, fontsize=pt(size), color=color, bbox=box, **kwargs)


def end_label(ax, x, y, text, *, dx: float = 8, dy: float = 0, mark: str | None = None, **kwargs):
    """The name of a curve at its last point, instead of a legend. Where curves end close together,
    move the names apart with ``dy`` and pass the curve's colour as ``mark``: a dot of that colour
    goes before the name, so the name stays in ink and still says which curve it is."""
    if mark:
        label(ax, x[-1], y[-1], "●", dx=dx, dy=dy, size=11, color=mark)
        dx += 15
    return label(ax, x[-1], y[-1], text, dx=dx, dy=dy, **kwargs)


def num(value: float, spec: str = "+.1f") -> str:
    """A number as the figure writes it: with its sign, and a real minus sign as on the axes."""
    return format(value, spec).replace("-", "−")


def reference(ax, value, text: str = "", *, axis: str = "y", at: float = 0.99, **kwargs):
    """A control, a threshold or zero: a gray dashed line across the plot, named at its end."""
    style = dict(color=GRAY, lw=1.3, ls=(0, (5, 3)), zorder=1.5)
    style.update(kwargs)
    line = ax.axhline(value, **style) if axis == "y" else ax.axvline(value, **style)
    if text:
        if axis == "y":
            ax.annotate(text, (at, value), xycoords=("axes fraction", "data"), xytext=(0, 4), textcoords="offset points",
                        ha="right", va="bottom", fontsize=pt(15), color=MUTED)
        else:
            ax.annotate(text, (value, at), xycoords=("data", "axes fraction"), xytext=(4, 0), textcoords="offset points",
                        ha="left", va="top", fontsize=pt(15), color=MUTED)
    return line


def delta(ax, x, y0, y1, text, *, side: str = "right", color: str = INK, size: float = 18):
    """The difference a claim rests on: an arrow from y0 to y1 at x, with the number beside it."""
    ax.annotate("", (x, y1), (x, y0), arrowprops=dict(arrowstyle="-|>", color=color, lw=1.6, shrinkA=0, shrinkB=0, mutation_scale=14))
    off = 8 if side == "right" else -8
    return ax.annotate(text, (x, (y0 + y1) / 2), xytext=(off, 0), textcoords="offset points", ha="left" if side == "right" else "right",
                       va="center", fontsize=pt(size), color=color, fontweight="bold")


def panel(ax, text, *, loc: str = "upper left", size: float = 17):
    """The name of a panel inside it, on a white plate (a row of field panels, a condition)."""
    x, ha = (0.015, "left") if "left" in loc else (0.985, "right")
    y, va = (0.95, "top") if "upper" in loc else (0.05, "bottom")
    return ax.text(x, y, text, transform=ax.transAxes, ha=ha, va=va, fontsize=pt(size),
                   bbox=dict(facecolor="white", edgecolor="none", alpha=0.85, pad=1.5))


def schematic(fig, text: str = "模式図"):
    """Mark a figure that is not a plot of results."""
    return fig.text(0.992, 0.012, text, ha="right", va="bottom", fontsize=pt(14), color=MUTED)


def colorbar(fig, mappable, ax, text: str = "", **kwargs):
    """A thin colour bar beside the axes, with its unit. For one Axes the bar is as high as the axes
    (also when an equal aspect makes them lower than their cell); for several it spans them."""
    if hasattr(ax, "inset_axes"):
        bar = fig.colorbar(mappable, cax=ax.inset_axes([1.025, 0.0, 0.035, 1.0]), **kwargs)
    else:
        kwargs.setdefault("fraction", 0.035)
        kwargs.setdefault("pad", 0.015)
        kwargs.setdefault("aspect", 28)
        bar = fig.colorbar(mappable, ax=ax, **kwargs)
    bar.outline.set_visible(False)
    bar.ax.tick_params(labelsize=pt(15), length=3, color="#808080")
    if text:
        bar.set_label(text, fontsize=pt(16))
    return bar


def field(ax) -> None:
    """Axes that show a field or a picture rather than a graph: no grid, all four sides drawn thin."""
    ax.grid(False)
    for side in ("top", "right"):
        ax.spines[side].set_visible(True)
    for spine in ax.spines.values():
        spine.set_linewidth(0.6)
        spine.set_color("#9AA0A6")


# ---------------------------------------------------------------- the sample sheet

def _sample(path: Path) -> None:
    """A sheet that shows the style: a comparison with a control, a difference, a field, the colours."""
    fig = plt.figure(figsize=SIZES["full"], layout="constrained")
    grid = fig.add_gridspec(2, 3, height_ratios=(1.0, 0.36), width_ratios=(1.15, 0.8, 1.05))
    t = np.linspace(0, 30, 80)

    ax = fig.add_subplot(grid[0, 0])               # curves named at their ends, a control in gray
    for k, (name, color) in enumerate((("接合あり", BLUE), ("接合なし", RED))):
        y = (5.4 - 1.5 * k) * (1 - np.exp(-t / (6 + 3 * k)))
        ax.plot(t, y, color=color)
        end_label(ax, t, y, name)
    reference(ax, 3.2, "対照", at=0.42)
    ax.set(xlabel="時間（ms）", ylabel="表面電位（V）", xlim=(0, 40), ylim=(0, 6.4))
    ax.set_xticks([0, 10, 20, 30])

    ax = fig.add_subplot(grid[0, 1])               # two bars and the one difference the slide is about
    ax.bar([0, 1], [1.13, 3.91], width=0.5, color=[GRAY, RED])
    for x, v in ((0, 1.13), (1, 3.91)):
        label(ax, x, v, num(v, "+.2f"), dy=6, ha="center", va="bottom")
    delta(ax, 0.5, 1.13, 3.91, "+2.78 V", side="left", color=ACCENT)
    ax.set_xticks([0, 1], ["日陰", "日なた"])
    ax.set(ylabel="月面電位（V）", ylim=(0, 4.9), xlim=(-0.75, 1.55))

    ax = fig.add_subplot(grid[0, 2])               # a field: positive warm, negative blue, zero neutral
    x, z = np.meshgrid(np.linspace(-3, 9, 240), np.linspace(-3, 3, 120))
    r = np.hypot(x, z)
    phi = 5 * np.exp(-((x + 1.2) ** 2 + z ** 2) / 0.8) - 26 * np.exp(-((x - 2.2) ** 2) / 9 - z ** 2 / 1.1)
    mesh = ax.pcolormesh(x, z, np.ma.masked_where(r < 1, phi), shading="nearest", rasterized=True, **signed(6, low=-30))
    ax.add_patch(plt.Circle((0, 0), 1, facecolor=BODY, edgecolor="#404040", lw=0.8))
    ax.set_aspect("equal")
    field(ax)
    panel(ax, "電位（上流基準）")
    ax.set(xlabel="下流への距離（R）", ylabel="横（R）")
    colorbar(fig, mesh, ax, "V", ticks=[-30, -20, -10, 0, 5])

    ax = fig.add_subplot(grid[1, :])               # the colours, in their order
    ax.set(xlim=(0, 24), ylim=(0, 1))
    ax.axis("off")
    names = ("BLUE", "RED", "AMBER", "TEAL", "PURPLE", "GREEN", "GRAY\n対照", "ACCENT\n強調")
    for k, (name, color) in enumerate(zip(names, SERIES + (GRAY, ACCENT))):
        x0 = k * 1.6 + (0.5 if k >= 6 else 0.05)       # the six series, then the two that are not series
        ax.add_patch(plt.Rectangle((x0, 0.56), 1.4, 0.34, color=color))
        ax.text(x0, 0.46, name, fontsize=pt(12.5), color=MUTED, va="top", linespacing=1.25)
    for k, (name, cmap) in enumerate((("WARM　上昇・正", WARM), ("COOL　低下・負", COOL), ("DIVERGING　正負", DIVERGING))):
        x0 = 14.4 + k * 3.25
        ax.imshow(np.linspace(0, 1, 128)[None, :], cmap=cmap, extent=(x0, x0 + 3.0, 0.56, 0.90), aspect="auto")
        ax.text(x0, 0.46, name, fontsize=pt(12.5), color=MUTED, va="top")
    ax.set(xlim=(0, 24), ylim=(0, 1))
    save(fig, path)


if __name__ == "__main__":
    _sample(Path(sys.argv[1] if len(sys.argv) > 1 else "slidefig-sample.png"))
