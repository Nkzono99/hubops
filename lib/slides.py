#!/usr/bin/env python3
"""Progress slides kept in the hub: one card per result, one deck per presentation.

    slides.py status                      decks, and board answers newer than the last presentation
    slides.py new DECK [--title TEXT] [--presenter TEXT]
    slides.py add DECK SLUG --section PROJECT [--title TEXT] [--figure PATH]... [--board TEXT]
                            [--recap] [--library]
    slides.py add DECK _library/SECTION/SLUG      put a card of the library into the deck
    slides.py build DECK [--typst PATH] [--font-path DIR]
    slides.py archive DECK [--force]

Layout, under ``<hub>/slides/``::

    <deck>/INDEX.md            the order: one ``## section`` per project, one table row per card.
                               Each section opens with a cover slide (its 表示名 and 説明) unless
                               the deck says ``- 節の表紙: なし``. The second slide lists the
                               sections that have something new, each with its ``- 要点:`` (one
                               line on this time's result); ``- 今回行ったこと: card`` in the
                               deck's head lists the titles of the new cards instead
    <deck>/cards/<slug>/       card.toml and its figures (copies, so the deck keeps what was shown)
    <deck>/out/                deck_YYYYMMDD_hhhhh.{pdf,html}, png/NN.png, check.json
                               only the latest build; deck.pdf and deck.html link to it
    _library/<section>/<slug>/ cards reused across decks (setups, schematics, model explanations)
    _archive/<deck>/           presented decks, with a copy of the library cards they used

A card says what a slide shows; this file decides where things go. The figure gets the whole
area under the title, and the text goes under a wide figure or beside a tall one, whichever
leaves the figure larger. Names of panels and curves, and the values a claim rests on, belong
on the figure (``marks``, or a figure drawn for the slide), not in the text. A figure that is
the point of its slide can take the page: ``layout = "full"`` gives it the width of the page
under the title and keeps one line of text under it, ``layout = "bleed"`` also drops the title.
A small figure that says where a value was measured (``inset``) sits beside the title, or, larger,
in a corner of the figure (``inset_at``, ``inset_h``); it links to the slide it was cut from
(the slide that shows the same file, or ``inset_to``), in the PDF and in the HTML deck. A deck
that says ``- 現在地: 左下`` (or 右下) shows at the foot of each slide where it is in its section:
the steps of the section (設定, 全体像, 測る場所, 指標, or the section's own ``- 段階:``) with the
card's ``stage`` dark. Figures drawn for a slide share one style, lib/slidestyle/slidefig.py
(sizes that match these layouts, type as large as the slide's, colours). A slide can show
a table instead of a figure (``table = "x.csv"``), set in the largest type that fits. A figure
made, even in part, by an image-generation model carries ``ai_image = "tool"`` in its card and
gets a fixed mark on the slide, so it is never taken for a plot of results. The source of a card
is recorded in card.toml and is not shown. Text heights are measured by Typst first
(``typst query``), so the choice uses real line breaks. A figure is PNG, JPEG or SVG.

The same pages also go into ``deck.html``, one file to present from a browser in the viewer of
slides_viewer.html, with an overview of all slides by section and a slide list on the left
(S, kept open across visits, ``?side=1`` / ``?side=0``). A figure may name a movie (``movie = "x.mp4"``, webm, gif or animated webp)
or an interactive page (``interactive = "x.html"``, one self-contained file) beside its still
(``file``): the PDF and the PNG show the still, and the HTML puts the movie or the page in the
figure's place, under the marks. Two kinds of figure are made by the build from data named in the
card (slide_views.py): ``[figures.mesh3d]``, BEACH surfaces in 3D that turn together, and
``[figures.frames]``, images switched by sliders. In the HTML deck a movie or an interactive figure
first shows the still and is swapped in once loaded; interactive figures stay loaded after their first
visit, and those marked preload are loaded one by one while the browser is idle. An animated WebP
(Pillow writes one) keeps full colour where a GIF has 256; MP4 needs ffmpeg to make. The pages there
are Typst's SVG, so text stays sharp at any size; movies and figures are embedded in the file.
Long text in that file (pages, interactive figures) is gzipped and inflated by the browser when
its page is shown, and the still of a page with media is the PNG of the build where that is
smaller than the SVG.

``build`` exits 1 when a check fails (text that does not fit, a title that is empty or longer
than one line, a missing card or figure) and prints softer notes for text that is long or
carries several numbers, a table set at 12 pt, or more than a line of text under a full figure. Only the standard library is used; Typst >= 0.12 does the typesetting
(``--typst``, ``$HUB_TYPST``, PATH, or ~/.local/bin/typst).
"""
from __future__ import annotations

import argparse
import base64
import csv
import gzip
import hashlib
import html
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import board as bd  # noqa: E402
import slide_views as sv  # noqa: E402
from projects import member_paths  # noqa: E402

HUB = Path(os.environ.get("RUNOPS_HUB_DIR") or Path.cwd()).resolve()
SLIDES = HUB / "slides"

PAGE_W, PAGE_H = 960.0, 540.0
MX = 40.0                      # left and right margin
TITLE_Y, TITLE_PT = 24.0, 34
TOP, BOTTOM = 84.0, 514.0      # the area for figure and text
GAP = 14.0
BODY_PT, SMALL_PT = 20, 12
RIGHT_WIDTHS = (240.0, 280.0, 320.0)   # candidate widths of a text column beside the figure
INSET_H, INSET_MAX_W = 72.0, 200.0
INSET_CORNER_H = 110.0         # an inset in a corner of the figure, unless the card gives inset_h
INSET_CORNERS = ("top-right", "bottom-right", "top-left", "bottom-left")
# A figure shown large: `layout = "full"` keeps the title and fills the rest of the page,
# `layout = "bleed"` drops the title too. Both take narrower margins than text does.
LAYOUTS = ("", "full", "bleed")
FULL_MX, FULL_TOP, FULL_BOTTOM, BLEED_TOP = 20.0, 66.0, BOTTOM, 12.0
STAGES = ("設定", "全体像", "測る場所", "指標")   # the order of a section (the skill); a section may name its own
TRAILS = {"なし": "", "無し": "", "右下": "right", "左下": "left"}
TABLE_SMALL = 12               # a table set this small is noted
TEXT_WARN = 80                 # characters of look + found + open on one slide
NUMBER_WARN = 2                # numbers in that text; more than this belongs in the figure
FIGURE_WARN = 0.60             # figure area with text, relative to the same figure alone on the slide
TABLE_SIZES = (20, 18, 16, 14, 12)     # a table is set in the largest of these that fits
TABLE_NOWRAP_MIN = 16                  # below this size, wrapping cells is better than shrinking further
NUMBER_CELL = re.compile(r"^[+\-−]?\d+(?:[.,]\d+)?\s*%?$")
FONTS = ("Noto Sans CJK JP", "Noto Sans JP", "Hiragino Sans", "Yu Gothic")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
DECK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
AI_MARK = "生成AI画像"          # shown on a figure whose card says ai_image
KINDS = {"new": "新規", "recap": "おさらい"}
MOVIE_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".gif": "image/gif", ".webp": "image/webp"}
MOVIE_WARN = 30e6              # bytes of one movie; the whole deck.html is loaded at once
INDEX_HEADER = "| card | 区分 | タイトル | 追加日 |\n|---|---|---|---|\n"
VIEWER = Path(__file__).resolve().parent / "slides_viewer.html"   # the HTML deck around the slides


def preamble(font: str) -> str:
    return f"""#set page(width: {PAGE_W}pt, height: {PAGE_H}pt, margin: 0pt, fill: white)
#set text(font: ("{font}",), lang: "ja", region: "jp", size: {BODY_PT}pt, fill: rgb("#111111"))
#set par(leading: 0.55em, spacing: 0.8em, justify: false)
#let accent = rgb("#E36C0A")
#let muted = rgb("#6B6B6B")
#let faint = rgb("#B4B4B4")
#let at(x, y, body) = place(top + left, dx: x * 1pt, dy: y * 1pt, body)
#let key(s) = text(fill: accent, weight: "bold", s)
#let title(body) = text(size: {TITLE_PT}pt, weight: "light", body)
#let mq(id, w, body) = context [#metadata((id: id, w: w, h: measure(width: w * 1pt, body).height.pt())) <m>]
#let mt(id, size, body) = context {{ let m = measure(width: {PAGE_W - 2 * MX}pt, body); let n = measure(body); [#metadata((id: id, s: size, w: m.width.pt(), h: m.height.pt(), wn: n.width.pt(), hn: n.height.pt())) <t>] }}
"""


def die(msg: str) -> None:
    sys.exit(f"hub slides: {msg}")


def lit(s: str) -> str:
    """A Typst string literal; text never passes through Typst markup."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def rich(s: str) -> str:
    """``**key phrase**`` becomes the accent colour; everything else is literal text."""
    out = []
    for i, part in enumerate(s.split("**")):
        if part:
            out.append(f"#key({lit(part)});" if i % 2 else f"#{lit(part)};")
    return "".join(out)


def plain_len(s: str) -> int:
    return len(s.replace("**", ""))


def image_size(path: Path) -> tuple[float, float]:
    data = path.read_bytes()[:65536]
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":  # JPEG: the first SOF marker carries the size
        i = 2
        while i + 9 < len(data):
            marker, size = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            i += 2 + size
    tag = re.search(rb"<svg\b[^>]*>", data) if path.suffix.lower() == ".svg" else None
    if tag:   # SVG: the viewBox, else width and height in px or pt
        num = rb"([-+]?[\d.]+(?:[eE][-+]?\d+)?)"
        box = re.search(rb"viewBox\s*=\s*[\"']\s*" + rb"[\s,]+".join([num] * 4), tag.group(0))
        if box and float(box.group(3)) > 0 and float(box.group(4)) > 0:
            return float(box.group(3)), float(box.group(4))
        w, h = (re.search(rb"\b" + key + rb"\s*=\s*[\"']\s*" + num + rb"\s*(?:px|pt)?\s*[\"']", tag.group(0)) for key in (b"width", b"height"))
        if w and h and float(w.group(1)) > 0 and float(h.group(1)) > 0:
            return float(w.group(1)), float(h.group(1))
    die(f"{path}: only PNG, JPEG and SVG figures are supported (an SVG needs a viewBox, or a width and height)")


def movie_size(path: Path) -> tuple[int, int] | None:
    """Pixel size of a GIF, an animated WebP, or the first video track of an MP4 (its ``tkhd`` box);
    None otherwise."""
    data = path.read_bytes()
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", data[6:10])
    if data[:4] == b"RIFF" and data[8:16] == b"WEBPVP8X":   # the extended header that animation needs
        return (int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1)
    i = data.find(b"tkhd")
    while i >= 4:
        # version, flags, times, track id and duration; reserved, layer, group, volume; the matrix
        off = i + 8 + (32 if data[i + 4] == 1 else 20) + 16 + 36
        if off + 8 > len(data):
            break
        w, h = struct.unpack(">II", data[off:off + 8])
        if w and h:
            return w >> 16, h >> 16
        i = data.find(b"tkhd", i + 4)
    return None


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- decks, INDEX.md and cards

def deck_dir(name: str) -> Path:
    for cand in (SLIDES / name, SLIDES / "_archive" / name, Path(name)):
        if (cand / "INDEX.md").is_file():
            return cand.resolve()
    die(f"no deck {name!r} (looked for {SLIDES / name}/INDEX.md and in _archive/)")


def slides_root(deck: Path) -> Path:
    """The slides directory a deck belongs to: also the Typst root, so figures resolve from it."""
    return deck.parent.parent if deck.parent.name == "_archive" else deck.parent


def card_dir(deck: Path, ref: str) -> Path:
    """A library card is read from the copy inside an archived deck when there is one."""
    if ref.startswith("_library/"):
        kept = deck / ref
        return kept if (kept / "card.toml").is_file() else slides_root(deck) / ref
    return deck / "cards" / ref


def decks() -> tuple[list[Path], list[Path]]:
    def listing(parent: Path) -> list[Path]:
        if not parent.is_dir():
            return []
        return sorted(p for p in parent.iterdir() if not p.name.startswith("_") and (p / "INDEX.md").is_file())
    return listing(SLIDES), listing(SLIDES / "_archive")


def read_index(deck: Path) -> tuple[dict, list[dict]]:
    meta: dict[str, str] = {}
    sections: list[dict] = []
    for raw in (deck / "INDEX.md").read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if s.startswith("## "):
            sections.append({"name": s[3:].strip(), "meta": {}, "cards": []})
        elif s.startswith("- ") and re.search(r"[:：]", s):
            key, value = re.split(r"[:：]", s[2:], maxsplit=1)
            (sections[-1]["meta"] if sections else meta)[key.strip()] = value.strip()
        elif s.startswith("|") and sections:
            cell = s.strip("|").split("|")[0].strip().strip("`")
            if cell and cell != "card" and not set(cell) <= set("-: "):
                sections[-1]["cards"].append(cell)
    return meta, sections


def load_card(deck: Path, ref: str) -> dict | None:
    path = card_dir(deck, ref) / "card.toml"
    if not path.is_file():
        return None
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        die(f"{path}: {exc}")


def load_pages(deck: Path, sections: list[dict], problems: list[str]) -> list[dict]:
    """One dict per slide. A card with several figures gives several slides."""
    root = slides_root(deck)
    pages: list[dict] = []
    for sec in sections:
        for ref in sec["cards"]:
            cdir = card_dir(deck, ref)
            card = load_card(deck, ref)
            if card is None:
                problems.append(f"{ref}: card.toml が無い（{cdir}）")
                continue
            if not str(card.get("title", "")).strip():
                problems.append(f"{ref}: タイトルが空")
            figures = card.get("figures") or [{}]
            for n, fig in enumerate(figures):
                page = {
                    "id": ref if len(figures) == 1 else f"{ref}#{n + 1}",
                    "card": ref, "first": n == 0, "card_title": str(card.get("title", "")),
                    "section": sec["meta"].get("表示名", sec["name"]), "about": sec["meta"].get("説明", ""),
                    "kind": card.get("kind", "new"),
                    "title": fig.get("title") or str(card.get("title", "")) + (f"：{fig['label']}" if fig.get("label") else ""),
                    "text": fig.get("text") or (card.get("text", {}) if n == 0 else {}),
                    "marks": fig.get("marks", []), "figure": None, "inset": None, "ai_image": bool(fig.get("ai_image")),
                    "movie": None, "interactive": None, "preload": bool(fig.get("preload")),
                    "view": None,
                    "layout": str(fig.get("layout", card.get("layout", "")) or ""),
                    "stage": str(fig.get("stage", card.get("stage", "")) or ""),
                    "stages": [x.strip() for x in re.split(r"[,、]", sec["meta"]["段階"]) if x.strip()] if sec["meta"].get("段階") else list(STAGES),
                    "inset_at": str(fig.get("inset_at", "title")), "inset_h": fig.get("inset_h"), "inset_to": str(fig.get("inset_to", "")),
                }
                if page["layout"] not in LAYOUTS:
                    problems.append(f"{page['id']}: layout は full か bleed（{page['layout']}）")
                    page["layout"] = ""
                if page["stage"] and page["stage"] not in page["stages"]:
                    problems.append(f"{page['id']}: stage「{page['stage']}」がこの節の段階（{'、'.join(page['stages'])}）に無い")
                if page["inset_at"] != "title" and page["inset_at"] not in INSET_CORNERS:
                    problems.append(f"{page['id']}: inset_at は title か {'・'.join(INSET_CORNERS)}（{page['inset_at']}）")
                    page["inset_at"] = "title"
                if not isinstance(page["inset_h"], (int, float, type(None))) or (page["inset_h"] is not None and page["inset_h"] <= 0):
                    problems.append(f"{page['id']}: inset_h は pt の数")
                    page["inset_h"] = None
                if fig.get("file"):
                    path = cdir / fig["file"]
                    if path.is_file():
                        page["figure"] = path
                        page["px"] = image_size(path)
                        orig = HUB / fig["from"] if fig.get("from") else None
                        if orig and orig.is_file():
                            page["stale"] = sha256(orig) != sha256(path)
                    else:
                        problems.append(f"{page['id']}: 図が無い（{path}）")
                if fig.get("movie"):
                    path = cdir / fig["movie"]
                    if path.suffix.lower() not in MOVIE_TYPES:
                        problems.append(f"{page['id']}: 動画は mp4・webm・gif・webp（{path.name}）")
                    elif not path.is_file():
                        problems.append(f"{page['id']}: 動画が無い（{path}）")
                    elif not fig.get("file"):
                        problems.append(f"{page['id']}: 動画には PDF に出す静止画（file）も要る")
                    else:
                        page["movie"], page["loop"] = path, bool(fig.get("loop", True))
                if fig.get("interactive"):
                    path = cdir / fig["interactive"]
                    if path.suffix.lower() not in (".html", ".htm"):
                        problems.append(f"{page['id']}: 触れる図は 1 つの HTML の file（{path.name}）")
                    elif not path.is_file():
                        problems.append(f"{page['id']}: 触れる図が無い（{path}）")
                    elif not fig.get("file"):
                        problems.append(f"{page['id']}: 触れる図には PDF に出す静止画（file）も要る")
                    elif page["movie"]:
                        problems.append(f"{page['id']}: movie と interactive は 1 枚にどちらか一方")
                    else:
                        page["interactive"] = path
                made = [k for k in ("mesh3d", "frames") if fig.get(k)]
                if len(made) + bool(page["movie"]) + bool(page["interactive"]) > 1:
                    problems.append(f"{page['id']}: movie・interactive・mesh3d・frames は 1 枚にどれか一つ")
                elif made:
                    page["view"] = (made[0], fig[made[0]], cdir, n)
                if fig.get("table"):
                    path = cdir / fig["table"]
                    rows = []
                    if path.is_file():
                        with path.open(encoding="utf-8", newline="") as f:
                            rows = [r for r in csv.reader(line for line in f if not line.startswith("#")) if r]
                    if len(rows) < 2:
                        problems.append(f"{page['id']}: 表が無いか、見出しだけ（{path}）")
                    else:
                        page["table"] = rows
                if fig.get("inset"):
                    ipath = deck / fig["inset"] if (deck / fig["inset"]).is_file() else root / fig["inset"]
                    if ipath.is_file():
                        page["inset"] = ipath
                    else:
                        problems.append(f"{page['id']}: 隅に置く図が無い（{ipath}）")
                pages.append(page)
    return pages


def make_views(pages: list[dict], deck: Path, problems: list[str]) -> None:
    """Pages whose figure the build makes from data ([figures.mesh3d], [figures.frames]): the
    interactive page and, unless the card gives `file`, the still for the PDF (out/gen/)."""
    gen = deck / "out" / "gen"
    if gen.is_dir():
        shutil.rmtree(gen)
    for p in pages:
        if not p["view"]:
            continue
        gen.mkdir(parents=True, exist_ok=True)
        kind, spec, cdir, n = p["view"]
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", p["card"]) + f"-{n + 1}"
        notes = p.setdefault("view_notes", [])
        try:
            if kind == "mesh3d":
                data = sv.mesh3d_data(spec, cdir, cdir / f"mesh3d-{n + 1}.json", notes)
                labels = [str(x) for x in (spec.get("labels") or [Path(v["run"]).name for v in data["views"]])]
                if len(labels) != len(data["views"]):
                    raise ValueError(f"{len(labels)} labels for {len(data['views'])} runs")
                html = gen / f"{stem}.html"
                html.write_text(sv.mesh3d_page(data, labels, str(spec.get("note", ""))), encoding="utf-8")
                if not p["figure"]:
                    still = gen / f"{stem}.svg"
                    sv.mesh3d_still(data, labels, still)
                    p["figure"], p["px"] = still, (sv.W, sv.H)
                p["interactive"], p["preload"] = html, bool(spec.get("preload", True))
                p["view_info"] = f"{len(data['views'])} 図、三角形 {data['triangles']}"
            else:
                page, still = sv.frames_page(spec, cdir, notes)
                html = gen / f"{stem}.html"
                html.write_text(page, encoding="utf-8")
                if not p["figure"]:
                    if still.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                        raise ValueError(f"PDF に出すコマ {still.name} は PNG か JPEG にする（still = か file =）")
                    p["figure"], p["px"] = still, image_size(still)
                p["interactive"] = html
                p["view_info"] = f"コマ {page.count('data:image/')}"
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            problems.append(f"{p['id']}: {kind} を作れない（{exc}）")


# ---------------------------------------------------------------- Typst pieces

def text_block(t: dict) -> str | None:
    rows = []
    if t.get("look"):
        rows.append(f"grid.cell(colspan: 2)[{rich(t['look'])}]")
    if t.get("found"):
        rows.append(f"[→], [{rich(t['found'])}]")
    if t.get("open"):
        mark = "？" if t["open"].rstrip().endswith(("？", "?")) else "次"
        rows.append(f"[#text(fill: accent)[{mark}]], [{rich(t['open'])}]")
    if not rows and not t.get("limits"):
        return None
    out = ""
    if rows:
        out += "#grid(columns: (auto, 1fr), column-gutter: 7pt, row-gutter: 11pt, " + ", ".join(rows) + ")\n"
    if t.get("limits"):
        out += f"#text(size: {SMALL_PT}pt, fill: muted)[{rich(t['limits'])}]\n"
    return out


def rel(path: Path, root: Path) -> str:
    return "/" + path.resolve().relative_to(root.resolve()).as_posix()


def inset_width(page: dict) -> float:
    """Width of an inset beside the title (0 when there is none, or when it sits in the figure)."""
    if not page["inset"] or page.get("inset_at", "title") != "title" or page.get("layout") == "bleed":
        return 0.0
    w, h = image_size(page["inset"])
    return min(INSET_MAX_W, min(INSET_H, page.get("inset_h") or INSET_H) * w / h)


def inset_box(page: dict, fig: tuple[float, float, float, float] | None) -> tuple[float, float, float, float, bool] | None:
    """Where the inset goes (x, y, w, h, whether it lies on the figure): right of the title, at most
    INSET_H high, or in a corner of the figure (`inset_at`), `inset_h` high but no more than 45% of the
    figure's height and 40% of its width."""
    if not page["inset"]:
        return None
    w, h = image_size(page["inset"])
    at = page.get("inset_at", "title")
    if at == "title" and page.get("layout") == "bleed":
        at = "top-right"          # no title to sit beside
    if at == "title" or fig is None:
        ih = min(INSET_H, page.get("inset_h") or INSET_H)
        iw = min(INSET_MAX_W, ih * w / h)
        return (PAGE_W - MX - iw, 12.0 + (INSET_H - ih) / 2, iw, ih, False)
    x, y, fw, fh = fig
    ih = min(page.get("inset_h") or INSET_CORNER_H, fh * 0.45)
    iw = ih * w / h
    if iw > fw * 0.4:
        iw, ih = fw * 0.4, fw * 0.4 * h / w
    pad = 6.0
    return (x + pad if at.endswith("left") else x + fw - iw - pad, y + pad if at.startswith("top") else y + fh - ih - pad, iw, ih, True)


def title_width(page: dict) -> float:
    iw = inset_width(page)
    return PAGE_W - 2 * MX - (iw + GAP if iw else 0.0)


def contain(bw: float, bh: float, ar: float) -> tuple[float, float]:
    return (bw, bw / ar) if bw / ar <= bh else (bh * ar, bh)


def full_area(layout: str) -> tuple[float, float, float, float]:
    """The area (x, y, w, h) a figure may fill under `layout = "full"` or `"bleed"`."""
    top = BLEED_TOP if layout == "bleed" else FULL_TOP
    return (FULL_MX, top, PAGE_W - 2 * FULL_MX, FULL_BOTTOM - top)


def choose_layout(page: dict, heights: dict[float, float]) -> dict:
    """Where figure and text go: the candidate that leaves the figure the largest area."""
    aw, ah = PAGE_W - 2 * MX, BOTTOM - TOP
    if not page["figure"]:
        return {"mode": "text", "text": (MX, TOP, aw, ah), "fits": heights.get(aw, 0) <= ah}
    ar = page["px"][0] / page["px"][1]
    if page.get("layout"):   # the figure fills the page; a line of text, if any, stays under it
        x0, y0, bw, bh = full_area(page["layout"])
        th = heights.get(aw, 0.0)
        room = bh - (th + GAP if th else 0.0)
        fits = room > 80
        fw, fh = contain(bw, room if fits else bh * 0.5, ar)
        y = y0 + (room - fh) / 3 if fits else y0
        lay = {"mode": page["layout"], "fig": (x0 + (bw - fw) / 2, y, fw, fh), "fits": fits}
        if th:
            lay["text"] = (MX, y + fh + GAP, aw, th)
        return lay
    if not heights:
        fw, fh = contain(aw, ah, ar)
        return {"mode": "figure", "fig": (MX + (aw - fw) / 2, TOP + (ah - fh) / 2, fw, fh), "fits": True}
    cands = []
    th = heights[aw]
    if ah - th - GAP > 80:
        fw, fh = contain(aw, ah - th - GAP, ar)
        y = TOP + (ah - fh - GAP - th) / 4   # a width-limited figure leaves room: do not hang it from the top
        cands.append({"mode": "below", "fig": (MX + (aw - fw) / 2, y, fw, fh),
                      "text": (MX, y + fh + GAP, aw, th), "fits": True})
    for tw in RIGHT_WIDTHS:
        if heights[tw] <= ah:
            fw, fh = contain(aw - tw - 1.5 * GAP, ah, ar)
            x = MX + fw + 1.5 * GAP
            cands.append({"mode": "beside", "fig": (MX, TOP + (ah - fh) / 2, fw, fh),
                          "text": (x, TOP + max(0.0, (ah - heights[tw]) / 2 - 10), PAGE_W - MX - x, heights[tw]), "fits": True})
    if not cands:  # the text is too long for every arrangement: show it anyway and report it
        fw, fh = contain(aw, ah * 0.5, ar)
        return {"mode": "below", "fig": (MX + (aw - fw) / 2, TOP, fw, fh),
                "text": (MX, TOP + fh + GAP, aw, th), "fits": False}
    return max(cands, key=lambda c: c["fig"][2] * c["fig"][3])


def table_typst(rows: list[list[str]], size: int) -> str:
    """A ruled table: the first row is the header, columns of numbers are right-aligned, and a
    thin rule separates groups when the first column repeats (``**cell**`` takes the accent).
    Long cells wrap: the table is measured inside the width of the slide."""
    head, body = rows[0], [r + [""] * (len(rows[0]) - len(r)) for r in rows[1:]]
    n = len(head)
    def numeric(c: int) -> bool:
        cells = [r[c].replace("**", "").strip() for r in body if r[c].strip()]
        return bool(cells) and all(NUMBER_CELL.match(x) for x in cells)
    align = "".join(("right" if numeric(c) else "left") + ", " for c in range(n))
    grouped = len({r[0] for r in body}) < len(body)
    parts = ["table.hline(stroke: 1.2pt)",
             "table.header(" + ", ".join(f'[#text(weight: "medium")[{rich(h.strip())}]]' for h in head) + ")",
             "table.hline(stroke: 0.7pt)"]
    for i, r in enumerate(body):
        if grouped and i and r[0] != body[i - 1][0]:
            parts.append("table.hline(stroke: 0.5pt + muted)")
        parts += [f"[{rich(c.strip())}]" for c in r[:n]]
    parts.append("table.hline(stroke: 1.2pt)")
    return (f"#text(size: {size}pt)[#table(columns: {n}, stroke: none, inset: (x: 12pt, y: 7pt), align: ({align}),\n  "
            + ",\n  ".join(parts) + ")]")


def table_layout(text_h: float, sizes: dict[int, tuple[float, float]]) -> dict:
    """A table alone on the slide, centred, with the text under it. ``sizes[pt]`` is (width, height)
    with cells wrapped to the slide, optionally followed by the same without wrapping. The largest
    type that fits without wrapping is used when it is at least TABLE_NOWRAP_MIN; otherwise cells wrap."""
    aw, ah = PAGE_W - 2 * MX, BOTTOM - TOP
    room = ah - (text_h + GAP if text_h else 0.0)
    size = next((s for s in TABLE_SIZES if s >= TABLE_NOWRAP_MIN and sizes[s][-2] <= aw and sizes[s][-1] <= room), None)
    wrapped = size is None
    if wrapped:
        size = next((s for s in TABLE_SIZES if sizes[s][0] <= aw and sizes[s][1] <= room), None)
    fits = size is not None
    w, h = sizes[size or TABLE_SIZES[-1]][:2] if wrapped else sizes[size][-2:]
    y = TOP + max(0.0, (room - h) / 3)
    lay = {"mode": "table", "table": (MX + max(0.0, (aw - w) / 2), y, size or TABLE_SIZES[-1]), "fits": fits}
    if text_h:
        lay["text"] = (MX, y + h + GAP, aw, text_h)
    return lay


def mark_typst(m: dict, fw: float, fh: float) -> str:
    kind = m.get("type")
    if kind == "label":   # ink on a white plate unless a colour is asked for (naming a curve by its colour)
        color = f'rgb({lit(m["color"])})' if m.get("color") else 'rgb("#111111")'
        body = f"text(size: {m.get('size', 17)}pt, fill: {color}, weight: \"medium\", {lit(str(m['text']))})"
        if m.get("bg", True):
            body = f"box(fill: white.transparentize(12%), inset: (x: 4pt, y: 2.5pt), radius: 2pt, {body})"
        return f"#place(top + left, dx: {m['x'] * fw:.1f}pt, dy: {m['y'] * fh:.1f}pt, {body})"
    color = f'rgb({lit(m["color"])})' if m.get("color") else "accent"
    if kind == "arrow":   # from (x1, y1) to the head at (x2, y2)
        x1, y1, x2, y2 = m["x1"] * fw, m["y1"] * fh, m["x2"] * fw, m["y2"] * fh
        n = max(1e-6, ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5)
        ux, uy = (x2 - x1) / n, (y2 - y1) / n
        bx, by = x2 - ux * 11, y2 - uy * 11
        pts = ", ".join(f"({px:.1f}pt, {py:.1f}pt)" for px, py in ((x2, y2), (bx - uy * 4.5, by + ux * 4.5), (bx + uy * 4.5, by - ux * 4.5)))
        return (f"#place(top + left, line(start: ({x1:.1f}pt, {y1:.1f}pt), end: ({bx:.1f}pt, {by:.1f}pt), stroke: 2pt + {color}))"
                f"#place(top + left, polygon(fill: {color}, {pts}))")
    shape = {"rect": "rect", "ellipse": "ellipse"}.get(kind)
    if not shape:
        die(f"unknown mark type {kind!r} (rect, ellipse, label, arrow)")
    return (f"#place(top + left, dx: {m['x'] * fw:.1f}pt, dy: {m['y'] * fh:.1f}pt, {shape}(width: {m['w'] * fw:.1f}pt, height: {m['h'] * fh:.1f}pt, "
            f"stroke: (paint: {color}, thickness: 2pt, dash: \"dashed\")))")


def trail_typst(page: dict, where: str) -> str:
    """Where the slide is in its section, in small type at the foot: the steps of the section with this
    slide's `stage` dark (``right``: beside the page number; ``left``: after the section's name, with a
    mark on a recap slide). Nothing when the deck does not ask for it (- 現在地: 右下 | 左下)."""
    if not where:
        return ""
    steps = ""
    if page.get("stage"):
        steps = '#text(fill: faint, " › ")'.join(
            f'#text(fill: rgb("#111111"), weight: "medium", {lit(st)})' if st == page["stage"] else f"#text(fill: faint, {lit(st)})"
            for st in page["stages"])
    if where == "right":
        return f"#place(bottom + right, dx: -{MX + 34}pt, dy: -10pt, text(size: 11pt)[{steps}])" if steps else ""
    parts = [f"#text(fill: muted, {lit(page['section'])})"] + ([steps] if steps else [])
    if page.get("kind") == "recap":
        parts.append(f'#box(stroke: 0.6pt + faint, inset: (x: 4pt, y: 1.5pt), outset: (y: 1.5pt), radius: 2pt, text(fill: muted, size: 9.5pt, {lit(KINDS["recap"])}))')
    return f"#place(bottom + left, dx: {MX}pt, dy: -10pt, text(size: 11pt)[{'#h(12pt)'.join(parts)}])"


def page_typst(page: dict, lay: dict, number: int, root: Path, hole: bool = False, trail: str = "") -> str:
    """One slide. ``hole`` leaves the figure out and the page transparent, for the HTML deck to
    play the movie beneath (the marks stay on top). The page carries the label ``<pN>``, which an
    inset of another slide links to (`inset_to`)."""
    out = ["#page(fill: none)[" if hole else "#page[", f"#metadata({number}) <p{number}>"]
    if page.get("layout") != "bleed":
        out.append(f"#at({MX}, {TITLE_Y})[#block(width: {title_width(page):.1f}pt)[#title[{rich(page['title'])}]]]")
    inset = inset_box(page, lay.get("fig"))
    def inset_typst() -> str:
        ix, iy, iw, ih, on_figure = inset
        body = f"image({lit(rel(page['inset'], root))}, width: {iw:.1f}pt, height: {ih:.1f}pt, fit: \"contain\")"
        if on_figure:         # on a white plate with a thin rule, so it reads as a separate picture
            body = f"box(fill: white, stroke: 0.7pt + muted, {body})"
        if page.get("inset_page"):
            body = f"link(<p{page['inset_page']}>, {body})"
        return f"#at({ix:.1f}, {iy:.1f})[#{body}]"
    if inset and not inset[4]:
        out.append(inset_typst())
    if "fig" in lay:
        x, y, fw, fh = lay["fig"]
        try:
            marks = "".join(mark_typst(m, fw, fh) for m in page["marks"])
        except KeyError as exc:
            die(f"{page['id']}: a mark lacks {exc}")
        if page["ai_image"]:
            marks += (f"#place(bottom + right, dx: -4pt, dy: -4pt, box(fill: white.transparentize(8%), stroke: 0.7pt + muted, "
                      f"inset: (x: 6pt, y: 3pt), radius: 2pt, text(size: 11pt, fill: muted, {lit(AI_MARK)})))")
        still = "" if hole else f"#place(top + left, image({lit(rel(page['figure'], root))}, width: {fw:.1f}pt, height: {fh:.1f}pt, fit: \"stretch\"))"
        out.append(f"#at({x:.1f}, {y:.1f})[#box(width: {fw:.1f}pt, height: {fh:.1f}pt)[{still}{marks}]]")
        if inset and inset[4]:
            out.append(inset_typst())
    if "table" in lay:
        x, y, size = lay["table"]
        out.append(f"#at({x:.1f}, {y:.1f})[#block(width: {PAGE_W - 2 * MX - (x - MX):.1f}pt)[{table_typst(page['table'], size)}]]")
    if "text" in lay:
        x, y, tw, _ = lay["text"]
        out.append(f"#at({x:.1f}, {y:.1f})[#block(width: {tw:.1f}pt)[\n{text_block(page['text'])}]]")
    if trail:
        out.append(trail_typst(page, trail))
    out.append(f"#place(bottom + right, dx: -{MX}pt, dy: -10pt, text(size: 11pt, fill: muted, {lit(str(number))}))")
    out.append("]")
    return "\n".join([x for x in out if x])


AGENDA_Y = TOP + 12            # top of the list on the page "今回行ったこと"
AGENDA_W = PAGE_W - 2 * MX - 20
AGENDA_GAP, AGENDA_GUTTER = 10.0, 30.0
AGENDA_SECTION_GAP = 18.0      # between sections when the list is by section
AGENDA_HALF = (AGENDA_W - AGENDA_GUTTER) / 2
AGENDA_SCALES = (1.0, 0.92, 0.85, 0.78)   # the list's type shrinks in these steps until two columns hold it


def agenda_blocks(sections: list[dict], pages: list[dict], scale: float = 1.0, by_card: bool = False) -> list[str]:
    """What was done this time: one block per section that has something new. The block is the section's
    name and, under it, its 要点 (one line on this time's result, written in INDEX.md). ``by_card`` lists
    the titles of the section's new cards instead (the deck says ``- 今回行ったこと: card``).

    By section since 2026-12-14: the list by card grew with every card, ran off the page, and cards
    were merged only to make it fit."""
    blocks = []
    for sec in sections:
        name = sec["meta"].get("表示名", sec["name"])
        new = [p for p in pages if p["section"] == name and p["kind"] != "recap" and p["first"]]
        if not new:
            continue
        if by_card:
            subs = ", ".join(f"[#text(size: {18 * scale:.1f}pt, {lit(p['card_title'])})]" for p in new)
            blocks.append(f"#list(marker: [•], spacing: {10 * scale:.1f}pt, [#text(size: {24 * scale:.1f}pt, {lit(name)}) "
                          f"#list(marker: [–], spacing: {8 * scale:.1f}pt, {subs})])")
        else:
            point = sec["meta"].get("要点", "").strip()
            under = f"#block(above: {8 * scale:.1f}pt, text(size: {18 * scale:.1f}pt, fill: muted)[{rich(point)}])" if point else ""
            blocks.append(f"#list(marker: [•], [#text(size: {24 * scale:.1f}pt, {lit(name)}){under}])")
    return blocks


def agenda_column(blocks: list[str], members: list[int], scale: float = 1.0, gap: float = AGENDA_GAP) -> str:
    """One column of the list, the same markup for the measure and for the page. The body size is set
    too, since the leading and the paragraph spacing are in em of it, not of the list's own text."""
    body = f"\n#v({gap * scale:.1f}pt)\n".join(blocks[k] for k in members)
    return f"#set text(size: {BODY_PT * scale:.1f}pt)\n{body}" if scale != 1.0 and body else body


def agenda_splits(n: int) -> list[list[list[int]]]:
    """The layouts to try: one column for a single section, else every split into two (in order).
    Two columns even when one would fit (2026-11-26 user: the list reads better in two columns)."""
    if n < 2:
        return [[list(range(n))]]
    return [[list(range(k)), list(range(k, n))] for k in range(1, n)]


def agenda_layout(tall: dict[tuple[float, int, int], float], n: int, one: float | None = None) -> tuple[float, list[list[int]], bool]:
    """The largest type in AGENDA_SCALES at which the list fits, the columns, and whether it fits.
    ``tall[(scale, a, b)]`` is the measured height of blocks a..b-1 set as one column: the columns are
    measured whole, since a sum of the blocks missed the paragraph spacing Typst puts between them
    (2026-12-09: the last section ran off the page while the check said it fit). ``one`` is the height
    of the whole list in a single column of the full width, at full size: a list by section that fits
    so stays in one column, read from top to bottom."""
    room = BOTTOM - AGENDA_Y
    if one is not None and one <= room:
        return (1.0, [list(range(n))], True)
    height = lambda scale, cols: max((tall[(scale, c[0], c[-1] + 1)] for c in cols if c), default=0.0)
    best = (AGENDA_SCALES[-1], [list(range(n))], False)
    for scale in AGENDA_SCALES:
        cols = min(agenda_splits(n), key=lambda cols: height(scale, cols))
        best = (scale, cols, height(scale, cols) <= room)
        if best[2]:
            break
    return best


def front_typst(meta: dict, blocks: list[str], columns: list[list[int]], scale: float = 1.0, gap: float = AGENDA_GAP) -> str:
    """The title page, and the page of what was done this time."""
    out = ["#page[#align(center + horizon)[",
           f"#text(size: 48pt, weight: \"light\", {lit(meta.get('題', '進捗報告'))})\\",
           f"#v(6pt)#text(size: 22pt, {lit('　'.join(x for x in (meta.get('日付', ''), meta.get('発表者', '')) if x))})",
           "]]", "#page[", f"#at({MX}, {TITLE_Y})[#title[今回行ったこと]]"]
    width = AGENDA_W if len(columns) == 1 else AGENDA_HALF
    for c, members in enumerate(columns):
        x = MX + 10 + c * (AGENDA_HALF + AGENDA_GUTTER)
        body = agenda_column(blocks, members, scale, gap)
        out.append(f"#at({x:.1f}, {AGENDA_Y})[#block(width: {width:.1f}pt)[\n{body}\n]]")
    out.append("]")
    return "\n".join(out)


def section_typst(name: str, about: str, number: int) -> str:
    """The cover of a section: its name, and one line on what the project is about."""
    out = [f"#page[#metadata({number}) <p{number}>", "#align(center + horizon)[", f"#text(size: 44pt, weight: \"light\", {lit(name)})"]
    if about:
        out.append(f"#v(4pt)#block(width: {PAGE_W - 200}pt)[#text(size: 20pt, fill: muted, {lit(about)})]")
    out.append("]")
    out.append(f"#place(bottom + right, dx: -{MX}pt, dy: -10pt, text(size: 11pt, fill: muted, {lit(str(number))}))")
    out.append("]")
    return "\n".join(out)


# ---------------------------------------------------------------- the HTML deck

def media_entry(page: dict, fig: tuple[float, float, float, float], notes: list[str]) -> dict:
    """What the HTML deck puts in a figure's place: a movie (its bytes) or an interactive page (its
    text), with the figure's box in percent of the slide."""
    x, y, w, h = fig
    box = [round(100 * x / PAGE_W, 3), round(100 * y / PAGE_H, 3), round(100 * w / PAGE_W, 3), round(100 * h / PAGE_H, 3)]
    if page["interactive"]:
        text = page["interactive"].read_text(encoding="utf-8")
        local = sorted({m for m in re.findall(r"""(?:src|href)\s*=\s*["']([^"'#][^"']*)""", text)
                        if not re.match(r"(?:data|https?|blob|javascript|mailto):", m)})
        if local:
            notes.append(f"触れる図が別の file を読む（{', '.join(local[:3])}）。deck.html には入らないので、1 つの HTML にまとめる")
        if len(text.encode("utf-8")) > MOVIE_WARN:
            notes.append(f"触れる図が {len(text.encode('utf-8')) / 1e6:.0f} MB。deck.html が重くなる")
        return {"kind": "frame", "html": text, "box": box, "preload": bool(page.get("preload"))}
    path = page["movie"]
    size = path.stat().st_size
    px = movie_size(path)
    if px and abs((px[0] / px[1]) / (page["px"][0] / page["px"][1]) - 1) > 0.03:
        notes.append(f"動画（{px[0]}×{px[1]}）と静止画（{page['px'][0]}×{page['px'][1]}）の縦横比が違う。HTML では動画の周りに余白が出る")
    if size > MOVIE_WARN:
        notes.append(f"動画が {size / 1e6:.0f} MB。deck.html が重くなる（webp か mp4 にするか、コマを減らす）")
    mime = MOVIE_TYPES[path.suffix.lower()]
    return {"kind": "image" if mime.startswith("image/") else "video", "mime": mime, "loop": page["loop"], "box": box,
            "data": base64.b64encode(path.read_bytes()).decode("ascii")}


def packed(key: str, text: str) -> dict:
    """A text of the HTML deck under ``key``, or gzipped and in base64 under ``key + "z"`` when that is
    shorter (the viewer inflates it when the page is shown). A page of text and plots is mostly glyph
    outlines and shrinks to a third; a page that is mostly an embedded PNG gains nothing and stays plain."""
    small = base64.b64encode(gzip.compress(text.encode("utf-8"), 6, mtime=0)).decode("ascii")
    return {key + "z": small} if len(small) < len(text) else {key: text}


def still_entry(svg: str, png: Path | None) -> dict:
    """The still of a page with a movie or an interactive figure, as the HTML deck keeps it: the page as
    SVG, or the PNG the build has rendered anyway when that is smaller (a 3D still is megabytes of
    triangles as SVG; five of them were a third of a 110 MB deck)."""
    entry = packed("still", svg)
    if png and png.is_file():
        raster = base64.b64encode(png.read_bytes()).decode("ascii")
        if len(raster) < len(next(iter(entry.values()))):
            return {"stillPng": raster}
    return entry


def deck_html(title: str, svgs: list[str], stills: dict[int, dict], media: dict[int, dict], sections: list[dict],
              links: dict[int, list[dict]] | None = None) -> str:
    """One self-contained file: the viewer of slides_viewer.html with the pages as SVG text (decoded one
    at a time), the movies and interactive figures, and the sections for the overview and the slide list
    on the left. A page with media also keeps its still (still_entry), for those thumbnails; a page
    whose inset leads to another slide has that box and target in ``links``. The data is JSON inside a
    script element, so nothing in it may close the element or open an HTML comment there."""
    pages = []
    for k, svg in enumerate(svgs, start=1):
        page = packed("svg", svg)
        if k in media:
            page["media"] = dict(media[k])
            if "html" in page["media"]:
                page["media"].update(packed("html", page["media"].pop("html")))
            page.update(stills.get(k, {}))
        if links and k in links:
            page["links"] = links[k]
        pages.append(page)
    data = (json.dumps({"pages": pages, "sections": sections}, ensure_ascii=False, separators=(",", ":"))
            .replace("</", "<\\/").replace("<!--", "\\u003c!--"))
    return VIEWER.read_text(encoding="utf-8").replace("__DECK_TITLE__", html.escape(title), 1).replace("__DECK_DATA__", data, 1)



# ---------------------------------------------------------------- build

def run(cmd: list[str]) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        die("failed: " + " ".join(cmd) + "\n" + r.stderr)
    return r


def find_typst(given: str) -> str:
    for cand in (given, os.environ.get("HUB_TYPST", ""), shutil.which("typst") or "", str(Path.home() / ".local/bin/typst")):
        if cand and (shutil.which(cand) or Path(cand).is_file()):
            return cand
    die("typst not found (install it from https://github.com/typst/typst/releases, or pass --typst PATH)")


BUILD_NAME = re.compile(r"deck_.+_[0-9a-f]{5}\.(?:pdf|html)")


def write_deck(deck: Path, meta: dict, web: bytes, typst: list[str], common: list[str]) -> tuple[Path, Path]:
    """Name both downloads after the presentation day and the self-contained HTML.

    The HTML includes the PDF stills as well as movies and interactive figures,
    without the PDF creation timestamp. Keep the short, relative links after archive,
    and only the latest build: older names leave no way to tell which one is current.
    """
    out = deck / "out"
    day = deck_day(deck, meta)
    stamp = day.strftime("%Y%m%d") if day else deck.name
    stem = f"deck_{stamp}_{hashlib.sha256(web).hexdigest()[:5]}"
    pdf, page = out / f"{stem}.pdf", out / f"{stem}.html"
    with tempfile.TemporaryDirectory(dir=out / "tmp") as tmp:
        stage = Path(tmp)
        # Untagged: an older poppler reports a syntax error for the tags Typst writes by default.
        run(typst + ["compile", "--no-pdf-tags"] + common + [str(out / "deck.typ"), str(stage / pdf.name)])
        (stage / page.name).write_bytes(web)
        for target in (pdf, page):
            (stage / target.name).replace(target)
            alias = stage / f"deck{target.suffix}"
            alias.symlink_to(target.name)
            alias.replace(out / alias.name)
    for earlier in out.iterdir():
        if BUILD_NAME.fullmatch(earlier.name) and earlier.name not in (pdf.name, page.name):
            earlier.unlink()
    return pdf, page


def cmd_build(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="./hub slides build")
    ap.add_argument("deck")
    ap.add_argument("--typst", default="")
    ap.add_argument("--font-path", default="")
    args = ap.parse_args(argv)
    deck = deck_dir(args.deck)
    root = slides_root(deck)
    out = deck / "out"
    (out / "png").mkdir(parents=True, exist_ok=True)
    typst = [find_typst(args.typst)]
    font_args = ["--font-path", args.font_path] if args.font_path else []
    common = ["--root", str(root)] + font_args
    listed = run(typst + ["fonts"] + font_args).stdout.splitlines()
    font = next((f for f in FONTS if f in listed), None)
    if font is None:
        die(f"none of the fonts {', '.join(FONTS)} is visible to typst here; pass --font-path DIR")
    head = preamble(font)

    problems: list[str] = []
    meta, sections = read_index(deck)
    pages = load_pages(deck, sections, problems)
    make_views(pages, deck, problems)

    # Pass 1: measure every text block at every width it may get, and every title.
    aw = PAGE_W - 2 * MX
    probe = [head, f'#mq("ref", {aw}, title[あ])']
    by_card = meta.get("今回行ったこと", "節").strip().lower() in ("card", "cards", "カード")
    agenda_gap = AGENDA_GAP if by_card else AGENDA_SECTION_GAP
    agendas = {scale: agenda_blocks(sections, pages, scale, by_card) for scale in AGENDA_SCALES}
    n_agenda = len(agendas[1.0])
    spans = {(c[0], c[-1] + 1) for cols in agenda_splits(n_agenda) for c in cols if c}
    agenda_w = AGENDA_W if n_agenda < 2 else AGENDA_HALF
    for scale, blocks in agendas.items():
        for a, b in sorted(spans):
            probe.append(f'#mq("agenda/{scale}/{a}-{b}", {agenda_w}, [\n{agenda_column(blocks, list(range(a, b)), scale, agenda_gap)}])')
    if not by_card and n_agenda >= 2:   # the whole list in one column of the full width
        probe.append(f'#mq("agenda/one", {AGENDA_W}, [\n{agenda_column(agendas[1.0], list(range(n_agenda)), 1.0, agenda_gap)}])')
    for p in pages:
        shown = rich(p["title"]) or '#"";'
        probe.append(f"#mq({lit(p['id'] + '/title')}, {title_width(p):.1f}, title[{shown}])")
        block = text_block(p["text"])
        if block:
            for w in (aw,) + RIGHT_WIDTHS:
                probe.append(f"#mq({lit(p['id'])}, {w}, [\n{block}])")
        if p.get("table"):
            for size in TABLE_SIZES:
                probe.append(f"#mt({lit(p['id'])}, {size}, [{table_typst(p['table'], size)}])")
    measure = out / "tmp" / "measure.typ"
    measure.parent.mkdir(exist_ok=True)
    measure.write_text("\n".join(probe) + "\n", encoding="utf-8")
    measured = json.loads(run(typst + ["query"] + common + [str(measure), "<m>", "--field", "value"]).stdout)
    heights: dict[str, dict[float, float]] = {}
    for m in measured:
        heights.setdefault(m["id"], {})[float(m["w"])] = m["h"]
    line = heights["ref"][aw]
    tables: dict[str, dict[int, tuple[float, float]]] = {}
    if any(p.get("table") for p in pages):
        for m in json.loads(run(typst + ["query"] + common + [str(measure), "<t>", "--field", "value"]).stdout):
            tables.setdefault(m["id"], {})[int(m["s"])] = (m["w"], m["h"], m.get("wn", m["w"]), m.get("hn", m["h"]))

    # Pass 2: place everything.
    scale, columns, fits = agenda_layout({(sc, a, b): heights[f"agenda/{sc}/{a}-{b}"][agenda_w]
                                          for sc in AGENDA_SCALES for a, b in spans}, n_agenda,
                                         heights.get("agenda/one", {}).get(AGENDA_W))
    pointless = [] if by_card else [sec["meta"].get("表示名", sec["name"]) for sec in sections
                                    if not sec["meta"].get("要点", "").strip()
                                    and any(p["section"] == sec["meta"].get("表示名", sec["name"]) and p["kind"] != "recap" for p in pages)]
    if not fits:
        problems.append(f"「今回行ったこと」が2列で文字を{scale:.0%}にしても収まらない。"
                        + ("新規の card のタイトルを短くするか、節をまとめる" if by_card else "節の要点を短くする"))
    body, report = [head, front_typst(meta, agendas[scale], columns, scale, agenda_gap)], []
    html_body, media, links = list(body), {}, {}   # the HTML deck differs only on the pages with a movie or an interactive figure
    covers = meta.get("節の表紙", "あり").strip() not in ("なし", "無し", "no", "off")
    asked = meta.get("現在地", "なし").strip()
    if asked not in TRAILS:
        problems.append(f"INDEX.md の「現在地」は {'・'.join(TRAILS)}（{asked}）")
    trail = TRAILS.get(asked, "")
    n, opened = 2, None
    for p in pages:      # the page numbers first: an inset may lead to a later slide
        n += 2 if covers and p["section"] != opened else 1
        opened = p["section"]
        p["page"] = n
    first_of: dict[str, int] = {}
    shows: dict[Path, int] = {}
    for p in pages:
        first_of.setdefault(p["card"], p["page"])
        if p["figure"]:
            shows.setdefault(p["figure"].resolve(), p["page"])
    by_id = {p["id"]: p["page"] for p in pages}
    for p in pages:      # where an inset leads: the slide named by inset_to, else the slide that shows the same file
        if not p["inset"]:
            continue
        target = by_id.get(p["inset_to"]) or first_of.get(p["inset_to"]) if p["inset_to"] else shows.get(p["inset"].resolve())
        if p["inset_to"] and not target:
            problems.append(f"{p['id']}: inset_to の枚が無い（{p['inset_to']}）。card の名前か「card#番号」")
        p["inset_page"] = target if target != p["page"] else None
    opened = None
    for p in pages:
        n = p["page"]
        if covers and p["section"] != opened:
            body.append(section_typst(p["section"], p["about"], n - 1))
            html_body.append(body[-1])
            report.append({"page": n - 1, "id": f"（{p['section']}）", "section": p["section"], "kind": "section", "title": p["section"],
                           "layout": "section", "figure_share": None, "text_chars": 0, "notes": []})
        opened = p["section"]
        if p.get("table"):
            lay = table_layout(heights.get(p["id"], {}).get(aw, 0.0), tables[p["id"]])
        else:
            lay = choose_layout(p, heights.get(p["id"], {}))
        body.append(page_typst(p, lay, n, root, trail=trail))
        said = "".join(p["text"].get(k, "") for k in ("look", "found", "open"))
        chars = plain_len(said)
        notes = []
        if (p["movie"] or p["interactive"]) and "fig" in lay:
            media[n] = media_entry(p, lay["fig"], notes)
            html_body.append(page_typst(p, lay, n, root, hole=True, trail=trail))
        else:
            html_body.append(body[-1])
        box = inset_box(p, lay.get("fig"))
        if box and p.get("inset_page"):
            links[n] = [{"box": [round(100 * box[0] / PAGE_W, 3), round(100 * box[1] / PAGE_H, 3),
                                 round(100 * box[2] / PAGE_W, 3), round(100 * box[3] / PAGE_H, 3)], "to": p["inset_page"] - 1}]
        if p.get("layout") and "text" in lay and heights[p["id"]][aw] > line * 1.6:
            notes.append(f"layout = \"{p['layout']}\" の文が 1 行を超える。図を大きく見せる枚なので 1 行にするか、文を外す")
        if lay["mode"] == "table" and lay["table"][2] <= TABLE_SMALL:
            notes.append(f"表の字が {lay['table'][2]} pt。行か列を減らすか、表を分けると読みやすい")
        if not lay["fits"] and p.get("table"):
            problems.append(f"{p['id']}: 表が収まらない。行か列を減らすか、表を分ける")
        elif not lay["fits"]:
            problems.append(f"{p['id']}: 文が収まらない（{chars}字）。文を削るか、card を分ける")
        if max(heights[p["id"] + "/title"].values()) > line * 1.3:
            problems.append(f"{p['id']}: タイトルが1行に収まらない（{plain_len(p['title'])}字）")
        if chars > TEXT_WARN:
            notes.append(f"文が{chars}字（目安{TEXT_WARN}字）")
        numbers = len(re.findall(r"\d+(?:\.\d+)?(?![\d.°])", said))   # an angle such as 60° names a condition
        if numbers > NUMBER_WARN:
            notes.append(f"文に数値が{numbers}個（目安{NUMBER_WARN}個）。図に載せる")
        share = None
        if "fig" in lay:
            fw, fh = lay["fig"][2:]
            share = fw * fh / (PAGE_W * PAGE_H)
            alone = contain(*(full_area(p["layout"])[2:] if p.get("layout") else (aw, BOTTOM - TOP)), p["px"][0] / p["px"][1])
            if "text" in lay and fw * fh < FIGURE_WARN * alone[0] * alone[1]:
                notes.append(f"図が文なしのときの{fw * fh / (alone[0] * alone[1]):.0%}（目安{FIGURE_WARN:.0%}以上）。文を減らすと図が大きくなる")
            if p["figure"].suffix.lower() != ".svg" and p["px"][0] < fw * 2 * 0.7:
                notes.append(f"図の解像度が低い（幅{p['px'][0]}px を {fw * 2:.0f}px に拡大）")
        if p.get("stale"):
            notes.append("元の図が写しの後に更新されている")
        notes += p.get("view_notes", [])
        report.append({"page": n, "id": p["id"], "section": p["section"], "kind": p["kind"], "title": p["title"],
                       "layout": lay["mode"], "figure_share": round(share, 3) if share else None,
                       "text_chars": chars, "stage": p["stage"] or None, "table_pt": lay["table"][2] if lay["mode"] == "table" else None,
                       "inset_to": p.get("inset_page"), "ai_image": p["ai_image"], "movie": p["movie"].name if n in media and p["movie"] else None,
                       "interactive": p["interactive"].name if n in media and p["interactive"] else None,
                       "generated": p["view"][0] if p["view"] else None, "notes": notes})
    (out / "deck.typ").write_text("\n".join(body) + "\n", encoding="utf-8")
    (out / "deck-html.typ").write_text("\n".join(html_body) + "\n", encoding="utf-8")
    for old in (out / "png").glob("*.png"):
        old.unlink()
    run(typst + ["compile"] + common + ["--ppi", "144", str(out / "deck.typ"), str(out / "png" / "{0p}.png")])
    for f in (out / "png").glob("*.png"):   # Typst pads to the digits of the page count: keep at least two
        if f.stem.isdigit() and len(f.stem) < 2:
            f.rename(f.with_name(f"{int(f.stem):02d}.png"))
    made = len(list((out / "png").glob("*.png")))
    if made != len(report) + 2:
        problems.append(f"ページ数が合わない（{made} 枚、予定は {len(report) + 2} 枚）")
    def svg_pages(source: Path) -> list[str]:
        with tempfile.TemporaryDirectory(prefix="hub-slides-") as tmp:
            run(typst + ["compile", "--format", "svg"] + common + [str(source), str(Path(tmp) / "{0p}.svg")])
            return [f.read_text(encoding="utf-8") for f in sorted(Path(tmp).glob("*.svg"), key=lambda f: int(f.stem))]
    svgs = svg_pages(out / "deck-html.typ")
    if len(svgs) != made:
        problems.append(f"HTML のページ数が PDF と合わない（{len(svgs)} 枚と {made} 枚）")
    stills = {}
    if media:   # the overview shows these pages as the PDF does
        full = svg_pages(out / "deck.typ")
        rendered = {int(f.stem): f for f in (out / "png").glob("*.png") if f.stem.isdigit()}
        stills = {k: still_entry(full[k - 1], rendered.get(k)) for k in media if k <= len(full)}
    groups = [{"name": "表紙と今回行ったこと", "pages": [0, 1]}]
    for r in report:
        if len(groups) == 1 or groups[-1]["name"] != r["section"]:
            groups.append({"name": r["section"], "pages": []})
        groups[-1]["pages"].append(r["page"] - 1)
    title = "　".join(x for x in (meta.get("題", "進捗報告"), meta.get("日付", "")) if x)
    pdf, page = write_deck(deck, meta, deck_html(title, svgs, stills, media, groups, links).encode("utf-8"), typst, common)
    movies = sorted(k for k, m in media.items() if m["kind"] != "frame")
    frames = sorted(k for k, m in media.items() if m["kind"] == "frame")
    (out / "check.json").write_text(json.dumps({
        "built": datetime.now().astimezone().isoformat(timespec="seconds"), "typst": run(typst + ["--version"]).stdout.strip(),
        "files": {"pdf": pdf.name, "html": page.name},
        "font": font, "pages": made, "html": {"bytes": page.stat().st_size, "movies": movies, "interactive": frames},
        "agenda_scale": scale, "agenda": {"by": "card" if by_card else "section", "columns": len(columns), "no_point": pointless},
        "problems": problems, "slides": report}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"{deck.name}: {made} 枚 -> {pdf}")
    if scale < 1.0:
        print(f"  「今回行ったこと」は2列に収めるため文字を{scale:.0%}にした")
    if pointless:
        print(f"  「今回行ったこと」に要点の無い節: {'、'.join(pointless)}（INDEX.md の節に「- 要点: 今回の結果を 1 行で」）")
    print(f"  HTML -> {page}（{page.stat().st_size / 1e6:.1f} MB"
          + (f"、動画は {', '.join(str(k) for k in movies)} 枚目" if movies else "")
          + (f"、触れる図は {', '.join(str(k) for k in frames)} 枚目" if frames else "") + "）")
    for r in report:
        share = f"{r['figure_share']:.0%}" if r["figure_share"] else " - "
        print(f"  {r['page']:>2} {r['layout']:<7} 図{share:>4} 文{r['text_chars']:>4}字  {r['id']}" + ("  ※ " + "、".join(r["notes"]) if r["notes"] else ""))
    marked = [r["page"] for r in report if r.get("ai_image")]
    if marked:
        print(f"  「{AI_MARK}」の印: {', '.join(str(n) for n in marked)} 枚目")
    for msg in problems:
        print(f"  !! {msg}")
    return 1 if problems else 0


# ---------------------------------------------------------------- new, add

def cmd_new(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="./hub slides new")
    ap.add_argument("deck", help="directory name, usually the date of the presentation (YYYYMMDD)")
    ap.add_argument("--title", default="")
    ap.add_argument("--presenter", default="")
    args = ap.parse_args(argv)
    if not DECK_RE.match(args.deck):
        die("DECK is a directory name such as 20261127 (letters, digits, - and _; not starting with _)")
    deck = SLIDES / args.deck
    if deck.exists() or (SLIDES / "_archive" / args.deck).exists():
        die(f"{args.deck} already exists")
    active, archived = decks()
    previous = (active + archived)[-1:]   # the presenter rarely changes: take it from the latest deck
    presenter = args.presenter or (read_index(previous[0])[0].get("発表者", "") if previous else "")
    day = re.match(r"(\d{4})(\d{2})(\d{2})", args.deck)
    (deck / "cards").mkdir(parents=True)
    (deck / "logs").mkdir()
    (deck / "INDEX.md").write_text(
        f"# 進捗スライド {args.deck}\n\n"
        f"- 題: {args.title or '進捗報告'}\n"
        f"- 日付: {'/'.join(day.groups()) if day else date.today().strftime('%Y/%m/%d')}\n"
        f"- 発表者: {presenter}\n"
        "- 節の表紙: あり\n\n"
        "この表がスライドの並び順です。節は project ごとで、追加日に関係なくその project の節に入れます。\n"
        "内容の正本は各 card の `card.toml` で、タイトルと区分の列はその写しです。\n"
        "`_library/` で始まる card は使い回す素材、それ以外は `cards/` にあります。\n"
        "各節の前に、表示名と説明の表紙が 1 枚入ります（「節の表紙: なし」で入れない）。\n"
        "2 枚目の「今回行ったこと」には、新規の card がある節の表示名と、その節の「要点」（今回の結果を 1 行で）が出ます。\n", encoding="utf-8")
    print(f"created {deck}")
    if active:
        print("other decks in progress: " + ", ".join(p.name for p in active))
    return 0


def toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def commented(label: str, text: str) -> str:
    return f"# {label}\n" + "".join(f"#   {line}\n" for line in re.split(r"(?<=。)", text.strip()) if line.strip())


def append_row(deck: Path, section: str, display: str, ref: str, kind: str, title: str, added: str, about: str = "") -> None:
    """Add the card at the end of its section; a section that is not there yet goes last."""
    index = deck / "INDEX.md"
    lines = index.read_text(encoding="utf-8").splitlines()
    row = f"| `{ref}` | {KINDS.get(kind, kind)} | {title} | {added} |"
    heads = [i for i, s in enumerate(lines) if s.startswith("## ")]
    start = next((i for i in heads if lines[i][3:].strip() == section), None)
    if start is None:
        head = ([f"- 表示名: {display}"] if display else []) + ([f"- 説明: {about}"] if about else []) + ["- 要点: "]
        block = ["", f"## {section}", ""] + (head + [""] if head else []) + INDEX_HEADER.splitlines() + [row]
        lines = lines + block
    else:
        end = next((i for i in heads if i > start), len(lines))
        rows = [i for i in range(start, end) if lines[i].startswith("|")]
        if rows:
            lines.insert(rows[-1] + 1, row)
        else:
            lines[end:end] = INDEX_HEADER.splitlines() + [row, ""]
    index.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")


def board_row(member: Path, text: str) -> dict:
    readme = member / "analysis" / "README.md"
    if not readme.is_file():
        die(f"{readme} not found")
    rows = [r for line in bd.parse_board(readme.read_text(encoding="utf-8")) for r in line["rows"]
            if r.get(bd.QUESTION) and text in r[bd.QUESTION]]
    if len(rows) != 1:
        found = "\n".join("  " + r[bd.QUESTION] for r in rows) or "  (none)"
        die(f"--board {text!r} must match one 問い in {readme}; matched:\n{found}")
    if bd.is_open(rows[0]):
        die(f"the board row {rows[0][bd.QUESTION]!r} has no answer yet")
    return rows[0]


def origin_of(path: Path) -> str:
    """Where a figure came from: its real path, or the path from the hub for a file of the hub itself.

    A file of a member or a paper is not written through its link (projects/NAME/...), because
    ./hub archive and defer move the link.
    """
    return path.relative_to(HUB).as_posix() if HUB in path.parents else str(path)


def cmd_add(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="./hub slides add")
    ap.add_argument("deck")
    ap.add_argument("slug", help="name of the new card, or _library/SECTION/SLUG to use a library card")
    ap.add_argument("--section", default="", help="member project (or any label) the card is filed under")
    ap.add_argument("--title", default="")
    ap.add_argument("--figure", action="append", default=[], help="figure to copy into the card (repeatable)")
    ap.add_argument("--board", default="", help="text of the 問い of a board row: its figure and source are taken")
    ap.add_argument("--recap", action="store_true", help="a reminder slide: not listed under 今回行ったこと")
    ap.add_argument("--library", action="store_true", help="create the card in _library/ (reused across decks)")
    args = ap.parse_args(argv)
    deck = deck_dir(args.deck)
    if deck.parent.name == "_archive":
        die(f"{deck.name} is archived")
    members = {m.name: m for m in member_paths(HUB)}
    today = date.today().isoformat()

    def display_of(section: str) -> str:
        readme = members[section] / "analysis" / "README.md" if section in members else None
        return bd.project_title(readme.read_text(encoding="utf-8"), "") if readme and readme.is_file() else ""

    listed = [c for sec in read_index(deck)[1] for c in sec["cards"]]
    if args.slug.startswith("_library/"):   # an existing library card: only the row is added
        card = load_card(deck, args.slug)
        if card is None:
            die(f"no library card {SLIDES / args.slug}/card.toml")
        if args.slug in listed:
            die(f"{args.slug} is already in {deck.name}")
        section = args.section or card.get("section", "")
        if not section:
            die(f"{args.slug} names no section; pass --section")
        append_row(deck, section, display_of(section), args.slug, card.get("kind", "recap"), card.get("title", ""), today,
                   bd.descriptions(HUB).get(section, ""))
        print(f"added {args.slug} to {deck.name} ({section})")
        return 0

    if not SLUG_RE.match(args.slug):
        die("SLUG is a short lower-case name such as offset-uv")
    if not args.section:
        die("--section PROJECT is required for a new card")
    ref = f"_library/{args.section}/{args.slug}" if args.library else args.slug
    cdir = SLIDES / ref if args.library else deck / "cards" / args.slug
    if cdir.exists() or ref in listed:
        die(f"card {ref} already exists")

    notes, source, figures = "", {}, []
    for raw in args.figure:
        path = next((p for p in (Path(raw), HUB / raw) if p.is_file()), None)
        if path is None:
            die(f"figure {raw} not found")
        figures.append(path.resolve())
    if args.board:
        if args.section not in members:
            die(f"--board needs --section to be a member project ({', '.join(members)})")
        row = board_row(members[args.section], args.board)
        how, fig = bd.figure_of(row.get(bd.FIGURE, ""))
        base = str(members[args.section].resolve())  # the real path: the link moves when it is set aside
        if fig and not figures:
            path = (members[args.section] / "analysis" / fig)
            if not path.is_file():
                die(f"the figure of the board row is missing: {path}")
            figures.append(path.resolve())
        short = [f"{key}: {row[key]}" for key in (bd.HEADLINE, bd.POINT, bd.CONDITIONS) if row.get(key, "").strip()]
        notes = ("# board の見出し・要点・条件（title・found・limits の下書きに使える）:\n"
                 + "".join(f"#   {line}\n" for line in short)) if short else ""
        notes += commented("board の答え（ここから主張を 1〜2 文にする。数値は文に並べず、図に載せる）:", row[bd.ANSWER])
        if how:
            notes += commented("図の読み方（段や曲線の名前は [[figures.marks]] の label で図に書く）:", how)
        read = bd.LINK_RE.search(row.get(bd.READ, ""))
        source = {"board": row[bd.QUESTION], "read": f"{base}/analysis/{read.group(2)}" if read else "",
                  "runs": row.get(bd.RUNS, ""), "asof": row.get(bd.ASOF, "")}

    cdir.mkdir(parents=True)
    blocks = []
    for path in figures:
        name = path.name
        while (cdir / name).exists():
            name = f"{Path(name).stem}-{len(blocks) + 1}{Path(name).suffix}"
        shutil.copy2(path, cdir / name)
        origin = origin_of(path)
        blocks.append(f"[[figures]]\nfile = {toml_str(name)}\nfrom = {toml_str(origin)}        # 元の図（実体の path）\n"
                      f"sha256 = {toml_str(sha256(path))}\n"
                      '# layout = "full"          # 図を頁いっぱいに見せる枚（文は 1 行まで）。"bleed" は題も出さない\n'
                      '# stage = "全体像"          # 節の中の位置（設定・全体像・測る場所・指標）。deck が「現在地」を出すとき下に出る\n'
                      '# inset = "cards/x/inset.png"   # 測った場所などの小さな図。inset_at = "top-right" などで図の隅に大きく置ける\n'
                      '# ai_image = "道具の名前"   # 画像生成 AI で作った絵なら書く（スライドに印が出る）\n'
                      '# movie = "x.webp"         # HTML 版で図の場所に流す動画（mp4・webm・gif・webp）。PDF には file の静止画が出る\n'
                      '# interactive = "x.html"   # HTML 版で図の場所に置く触れる図（1 つの HTML）。PDF には file の静止画が出る\n')
    kind = "recap" if args.recap or args.library else "new"
    card = (notes + ("\n" if notes else "")
            + f"section = {toml_str(args.section)}\nkind = {toml_str(kind)}          # new（新規）| recap（おさらい）\n"
            + f"title = {toml_str(args.title)}        # 1 行に収まる短い語句。結果が言えるなら結果の形で\nadded = {toml_str(today)}\n\n"
            + "[text]              # 主張を 1〜2 文で。合わせて 80 字、数値は 2 個までが目安\n"
            + 'look = ""           # 図の見方のうち、図に書けないことだけ\n'
            + 'found = ""          # 分かったこと。**鍵になる語句** は色が付く\n'
            + 'open = ""           # 疑問、または次にやること\n'
            + 'limits = ""         # 単一 seed など、結果の限界（小さく出る）\n\n'
            + ("\n".join(blocks) if blocks else "# [[figures]]\n# file = \"fig.png\"\n")
            + "\n# 出どころ（スライドには出さない）\n[source]\n"
            + "".join(f"{k} = {toml_str(v)}\n" for k, v in source.items() if v))
    (cdir / "card.toml").write_text(card, encoding="utf-8")
    append_row(deck, args.section, display_of(args.section), ref, kind, args.title or "（タイトル未記入）", today,
               bd.descriptions(HUB).get(args.section, ""))
    print(f"created {cdir / 'card.toml'}" + (f" with {len(figures)} figure(s)" if figures else ""))
    print("next: write title and [text] in card.toml, build, then open the PNG of the new slide")
    return 0


# ---------------------------------------------------------------- status, archive

def deck_day(deck: Path, meta: dict) -> datetime | None:
    """The day a deck was presented: from its name (YYYYMMDD...), else from 日付 in INDEX.md."""
    for text in (deck.name, meta.get("日付", "")):
        m = re.search(r"(\d{4})[-/]?(\d{2})[-/]?(\d{2})", text)
        if m:
            try:
                return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 23, 59).astimezone()
            except ValueError:
                continue
    return None


def cmd_status(argv: list[str]) -> int:
    active, archived = decks()
    if not SLIDES.is_dir():
        print("no slides/ yet: ./hub slides new YYYYMMDD")
        return 0
    shown: dict[str, set[str]] = {}     # section -> 問い already on a card of a deck in progress
    print("decks in progress:" if active else "decks in progress: none (./hub slides new YYYYMMDD)")
    for deck in active:
        meta, sections = read_index(deck)
        check = deck / "out" / "check.json"
        state = "not built"
        files = {}
        if check.is_file():
            data = json.loads(check.read_text(encoding="utf-8"))
            files = data.get("files", {})
            newer = any(p.stat().st_mtime > check.stat().st_mtime for p in [deck / "INDEX.md", *deck.glob("cards/*/card.toml")])
            state = f"{data['pages']} 枚, built {data.get('built', '?')[:16]}" + (f", {len(data['problems'])} problem(s)" if data["problems"] else "") + (", cards changed since" if newer else "")
        print(f"  {deck.name}  {meta.get('題', '')}  ({state})")
        if files:
            print(f"      out/{files['pdf']}  out/{files['html']}")
        for sec in sections:
            new = 0
            for ref in sec["cards"]:
                card = load_card(deck, ref) or {}
                new += card.get("kind", "new") != "recap"
                if card.get("source", {}).get("board"):
                    shown.setdefault(sec["name"], set()).add(card["source"]["board"])
            print(f"      {sec['name']:<26} {len(sec['cards'])} card(s), {new} new")
    last: dict[str, datetime] = {}      # section -> day it was last presented
    for deck in archived:
        meta, sections = read_index(deck)
        day = deck_day(deck, meta)
        for sec in sections:
            if day and (sec["name"] not in last or day > last[sec["name"]]):
                last[sec["name"]] = day
    print(f"archived: {', '.join(p.name for p in archived) or 'none'}")
    print("board answers confirmed after the last presentation, not on a card yet:")
    any_row = False
    for member in member_paths(HUB):
        readme = member / "analysis" / "README.md"
        if not readme.is_file():
            continue
        since = last.get(member.name)
        rows = []
        for line in bd.parse_board(readme.read_text(encoding="utf-8")):
            for r in line["rows"]:
                asof = bd.stated_time(r.get(bd.ASOF, ""))
                if not r.get(bd.QUESTION) or bd.is_open(r) or r[bd.QUESTION] in shown.get(member.name, ()) or (since and (asof is None or asof <= since)):
                    continue
                rows.append((asof, r[bd.QUESTION]))
        if not rows:
            continue
        any_row = True
        rows.sort(key=lambda x: x[0].timestamp() if x[0] else 0.0, reverse=True)
        print(f"  {member.name}  ({len(rows)}; last presented {since.date().isoformat() if since else 'never'})")
        for asof, question in rows[:5]:
            print(f"      {asof.date().isoformat() if asof else '----------'}  {question}")
        if len(rows) > 5:
            print(f"      ... {len(rows) - 5} more")
    if not any_row:
        print("  none")
    return 0


def cmd_archive(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="./hub slides archive")
    ap.add_argument("deck")
    ap.add_argument("--force", action="store_true", help="archive although the last build is missing, stale or has problems")
    args = ap.parse_args(argv)
    deck = deck_dir(args.deck)
    if deck.parent.name == "_archive":
        die(f"{deck.name} is already archived")
    check = deck / "out" / "check.json"
    if not args.force:
        if not check.is_file() or not (deck / "out" / "deck.pdf").is_file():
            die("build the deck first (the archive keeps the PDF that was shown), or pass --force")
        if json.loads(check.read_text(encoding="utf-8"))["problems"]:
            die("the last build reported problems; fix them or pass --force")
    target = SLIDES / "_archive" / deck.name
    if target.exists():
        die(f"{target} already exists")
    kept = 0
    for sec in read_index(deck)[1]:
        for ref in sec["cards"]:
            src = SLIDES / ref
            if ref.startswith("_library/") and src.is_dir() and not (deck / ref).exists():
                shutil.copytree(src, deck / ref)   # the library may change later; the deck keeps what was shown
                kept += 1
    target.parent.mkdir(exist_ok=True)
    deck.rename(target)
    print(f"archived {deck.name} -> {target} ({kept} library card(s) copied into it)")
    print("cards worth reusing (a setup, a schematic, a model explanation) can be moved to slides/_library/<section>/")
    return 0


def main(argv: list[str]) -> int:
    commands = {"status": cmd_status, "new": cmd_new, "add": cmd_add, "build": cmd_build, "archive": cmd_archive}
    if not argv:
        return cmd_status([])
    if argv[0] not in commands:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    return commands[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
