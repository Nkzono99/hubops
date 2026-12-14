from __future__ import annotations

import base64
import contextlib
import gzip
import hashlib
import io
import json
import struct
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from helpers import load, member

BOARD = """# 解析

<!-- board -->
- 表示名: 高さの研究
### 高さの走査

| 問い | いまの答え | 図 | 対象 run | 読む場所 | 確認日 |
|---|---|---|---|---|---|
| 高さは効くか | 効かない。差は 0.4% 以内。 | ![帯が目安。上段が電位](scan/out/a.png) | `runs/scan/coupled` R20261105-0009 | [結果](scan/README.md) | 2026-11-06 12:00 |
| 幅は効くか | 0.25 s で収束する。 | | `runs/scan/width/` | [結果](scan/README.md) | 2026-10-20 |
| 接合なしでも同じか | | | `runs/scan/open/` | | |
<!-- /board -->
"""

# Stands in for Typst: lists a font, answers the measuring query, and writes the files a compile would.
FAKE_TYPST = '''#!PYTHON
import json, sys
from pathlib import Path
args = sys.argv[1:]
if args[0] == "--version":
    print("typst 0.0-fake")
elif args[0] == "fonts":
    print("Noto Sans CJK JP")
elif args[0] == "query":
    lines = Path(next(a for a in args if a.endswith(".typ"))).read_text(encoding="utf-8").splitlines()
    out = []
    for n, line in enumerate(lines):
        if "<t>" in args and line.startswith("#mt("):
            size = int(line.split('", ', 1)[1].split(",")[0])
            out.append({"id": line.split('"')[1], "s": size, "w": 30.0 * size, "h": 12.0 * size})
        if "<t>" in args or not line.startswith("#mq("):
            continue
        ident = line.split('"')[1]
        width = float(line.split('", ', 1)[1].split(",")[0])
        block = []
        for later in lines[n + 1:]:
            if later.startswith("#mq("):
                break
            block.append(later)
        if ident == "ref":
            height = 50.0
        elif ident.endswith("/title"):
            height = 50.0 if len(line) < 60 else 100.0
        else:
            height = 3000.0 if "LONG" in "".join(block) else 60.0
        out.append({"id": ident, "w": width, "h": height})
    print(json.dumps(out))
elif args[0] == "compile":
    files = [a for a in args[1:] if a.endswith((".typ", ".pdf", ".png", ".svg"))]
    source, target = Path(files[0]), files[1]
    if target.endswith(".pdf"):
        Path(target).write_bytes(b"%PDF-fake")
    else:
        text = source.read_text(encoding="utf-8")
        for n in range(text.count("#page[") + text.count("#page(fill: none)[")):
            page = target.replace("{0p}", f"{n + 1:02d}")
            Path(page).write_bytes(f"<svg>{n + 1}</svg>".encode() if page.endswith(".svg") else b"png")
'''


def unpacked(entry: dict, key: str) -> str:
    """A text of the HTML deck, which is kept plain under `key` or gzipped under `key + "z"`."""
    if key in entry:
        return entry[key]
    return gzip.decompress(base64.b64decode(entry[key + "z"])).decode("utf-8")


def png(path: Path, width: int, height: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", width, height) + b"\0" * 16)


class SlidesTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name).resolve() / "hub"
        self.hub.mkdir()
        self.alpha = member(self.hub, "alpha")
        (self.alpha / "analysis").mkdir()
        (self.alpha / "analysis" / "README.md").write_text(BOARD, encoding="utf-8")
        png(self.alpha / "analysis" / "scan" / "out" / "a.png", 1600, 400)
        member(self.hub, "beta")
        self.slides = load("slides", self.hub)
        self.typst = Path(tmp.name) / "typst"
        self.typst.write_text(FAKE_TYPST.replace("PYTHON", sys.executable), encoding="utf-8")
        self.typst.chmod(0o755)

    def call(self, command, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = command(list(args))
        return code, out.getvalue()

    def card(self, deck: str, slug: str) -> Path:
        return self.hub / "slides" / deck / "cards" / slug / "card.toml"

    def fill(self, path: Path, title: str, found: str) -> None:
        text = path.read_text(encoding="utf-8")
        text = text.replace('title = ""', f'title = "{title}"').replace('found = ""', f'found = "{found}"')
        path.write_text(text, encoding="utf-8")

    def test_a_board_row_becomes_a_card_with_its_figure_and_source(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127", "--title", "個別ミーティング", "--presenter", "誰か")
        self.call(s.cmd_add, "20261127", "height", "--section", "alpha", "--board", "高さは効くか")
        raw = self.card("20261127", "height").read_text(encoding="utf-8")
        card = tomllib.loads(raw)
        self.assertEqual(card["section"], "alpha")
        self.assertEqual(card["figures"][0]["file"], "a.png")
        alpha = (self.hub / "projects/alpha").resolve()      # real paths: the link moves when it is set aside
        self.assertEqual(card["figures"][0]["from"], str(alpha / "analysis/scan/out/a.png"))
        self.assertEqual(card["source"]["board"], "高さは効くか")
        self.assertEqual(card["source"]["read"], str(alpha / "analysis/scan/README.md"))
        self.assertIn("#   効かない。", raw)            # the answer is left as a comment to condense
        self.assertIn("帯が目安", raw)
        self.assertTrue((self.card("20261127", "height").parent / "a.png").is_file())
        index = (self.hub / "slides/20261127/INDEX.md").read_text(encoding="utf-8")
        self.assertIn("- 表示名: 高さの研究", index)
        self.assertIn("- 要点: \n", index)                 # the section's line on the page of what was done, to fill in
        self.assertIn("| `height` | 新規 |", index)

    def test_the_short_columns_of_a_board_row_are_left_as_a_draft(self) -> None:
        readme = self.hub / "projects" / "alpha" / "analysis" / "README.md"
        text = readme.read_text(encoding="utf-8")
        text = text.replace("| 問い | いまの答え |", "| 問い | 見出し | 要点 | 条件 | いまの答え |")
        text = text.replace("|---|---|---|---|---|---|", "|---|---|---|---|---|---|---|---|---|")
        text = text.replace("| 高さは効くか | 効かない。", "| 高さは効くか | 高さは電荷を変えない | 差は **0.4% 以内**。 | 単一 seed。 | 効かない。")
        text = text.replace("| 幅は効くか | 0.25 s", "| 幅は効くか | | | | 0.25 s")
        text = text.replace("| 接合なしでも同じか | |", "| 接合なしでも同じか | | | | |")
        readme.write_text(text, encoding="utf-8")
        s = self.slides
        self.call(s.cmd_new, "20261127", "--title", "個別ミーティング", "--presenter", "誰か")
        self.call(s.cmd_add, "20261127", "height", "--section", "alpha", "--board", "高さは効くか")
        raw = self.card("20261127", "height").read_text(encoding="utf-8")
        tomllib.loads(raw)                                 # the draft stays valid TOML
        self.assertIn("#   見出し: 高さは電荷を変えない\n#   要点: 差は **0.4% 以内**。\n#   条件: 単一 seed。\n", raw)
        self.assertIn("#   効かない。", raw)

    def test_a_figure_from_a_paper_is_recorded_by_its_real_path(self) -> None:
        s = self.slides
        paper = self.hub.parent / "paper-x"
        png(paper / "figures" / "f" / "f.png", 800, 400)
        (self.hub / "papers").mkdir(exist_ok=True)
        (self.hub / "papers" / "x").symlink_to(paper)
        self.call(s.cmd_new, "20261127")
        self.call(s.cmd_add, "20261127", "fig", "--section", "x", "--title", "図", "--figure", "papers/x/figures/f/f.png")
        card = tomllib.loads(self.card("20261127", "fig").read_text(encoding="utf-8"))
        self.assertEqual(card["figures"][0]["from"], str(paper.resolve() / "figures/f/f.png"))

    def test_cards_are_filed_under_their_section_whatever_the_order_added(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127")
        self.call(s.cmd_add, "20261127", "first", "--section", "alpha", "--title", "一つ目")
        self.call(s.cmd_add, "20261127", "other", "--section", "beta", "--title", "別の話")
        self.call(s.cmd_add, "20261127", "second", "--section", "alpha", "--title", "二つ目")
        _, sections = s.read_index(self.hub / "slides/20261127")
        self.assertEqual([(x["name"], x["cards"]) for x in sections],
                         [("alpha", ["first", "second"]), ("beta", ["other"])])
        with self.assertRaises(SystemExit):
            self.call(s.cmd_add, "20261127", "first", "--section", "alpha")

    def test_the_figure_is_as_large_as_the_text_allows(self) -> None:
        s = self.slides
        wide = {"figure": Path("x"), "px": (3600, 1000)}
        square = {"figure": Path("x"), "px": (1000, 1000)}
        heights = {880.0: 60.0, 240.0: 200.0, 280.0: 170.0, 320.0: 150.0}
        self.assertEqual(s.choose_layout(wide, heights)["mode"], "below")
        self.assertEqual(s.choose_layout(square, heights)["mode"], "beside")
        self.assertEqual(s.choose_layout(wide, {})["mode"], "figure")
        long = {880.0: 900.0, 240.0: 3000.0, 280.0: 2600.0, 320.0: 2300.0}
        self.assertFalse(s.choose_layout(wide, long)["fits"])
        short, more = s.choose_layout(wide, heights), s.choose_layout(wide, {**heights, 880.0: 300.0})
        self.assertGreater(short["fig"][2] * short["fig"][3], more["fig"][2] * more["fig"][3])

    def test_a_long_list_of_what_was_done_goes_into_two_columns(self) -> None:
        s = self.slides
        room = s.BOTTOM - s.AGENDA_Y

        def tall(heights: list[float], gap: float = 26.0, shrink: float = 1.0) -> dict:
            """Measured columns: blocks a..b-1 with the spacing Typst puts between them, at each scale."""
            return {(sc, a, b): sum(heights[a:b]) * (sc / shrink if sc < 1 else 1) + gap * (b - a - 1)
                    for sc in s.AGENDA_SCALES for a in range(len(heights)) for b in range(a + 1, len(heights) + 1)}
        self.assertEqual(s.agenda_layout(tall([100.0]), 1), (1.0, [[0]], True))
        self.assertEqual(s.agenda_layout(tall([100.0, 100.0]), 2), (1.0, [[0], [1]], True))
        self.assertEqual(s.agenda_layout(tall([200.0, 130.0, 150.0, 100.0]), 4), (1.0, [[0, 1], [2, 3]], True))
        self.assertEqual(s.agenda_layout({}, 0), (1.0, [[]], True))
        # 154 + 108 + 63 + 63 with three gaps sums to 388 < room, but is 466 as measured: shrink the type
        right = [154.0, 108.0, 63.0, 63.0]
        scale, columns, fits = s.agenda_layout(tall([176.0, 108.0, 63.0] + right), 7)
        self.assertEqual((columns, fits), ([[0, 1, 2], [3, 4, 5, 6]], True))
        self.assertLess(scale, 1.0)
        self.assertFalse(s.agenda_layout(tall([room, room, room]), 3)[2])
        self.assertEqual(s.agenda_column(["#A;", "#B;"], [0, 1]), "#A;\n#v(10.0pt)\n#B;")
        self.assertEqual(s.agenda_column(["#A;", "#B;"], [0, 1], 0.85), "#set text(size: 17.0pt)\n#A;\n#v(8.5pt)\n#B;")
        blocks = s.agenda_blocks([{"name": "a", "meta": {"表示名": "A"}}, {"name": "b", "meta": {}}],
                                 [{"section": "A", "kind": "new", "first": True, "card_title": "結果"},
                                  {"section": "A", "kind": "recap", "first": True, "card_title": "おさらい"},
                                  {"section": "b", "kind": "new", "first": False, "card_title": "続き"}])
        self.assertEqual(len(blocks), 1)
        self.assertIn('"A"', blocks[0])
        self.assertNotIn("結果", blocks[0])                 # by section: the cards are not listed
        one = [{"section": "a", "kind": "new", "first": True, "card_title": "x"}]
        self.assertIn("size: 20.4pt", s.agenda_blocks([{"name": "a", "meta": {}}], one, 0.85)[0])
        point = s.agenda_blocks([{"name": "a", "meta": {"要点": "谷は **0.4%** 以内で合う"}}], one)[0]
        self.assertIn('#key("0.4%");', point)               # the section's line for this time, under its name
        self.assertIn("size: 18.0pt, fill: muted", point)
        pages = [{"section": "A", "kind": "new", "first": True, "card_title": "結果"},
                 {"section": "A", "kind": "recap", "first": True, "card_title": "おさらい"}]
        by_card = s.agenda_blocks([{"name": "a", "meta": {"表示名": "A", "要点": "書いても出ない"}}], pages, by_card=True)[0]
        self.assertIn('"結果"', by_card)                    # - 今回行ったこと: card keeps the list of cards
        self.assertNotIn("おさらい", by_card)
        self.assertNotIn("書いても出ない", by_card)
        # a list by section that fits one column of the full width stays in one column
        self.assertEqual(s.agenda_layout(tall([100.0, 100.0]), 2, one=220.0), (1.0, [[0, 1]], True))
        self.assertEqual(s.agenda_layout(tall([100.0, 100.0]), 2, one=room + 1), (1.0, [[0], [1]], True))
        page = s.front_typst({"題": "題"}, ["#A;", "#B;"], [[0], [1]])
        self.assertEqual(page.count(f"#block(width: {s.AGENDA_HALF:.1f}pt)"), 2)
        self.assertEqual(s.front_typst({"題": "題"}, ["#A;", "#B;"], [[0, 1]]).count(f"#block(width: {s.AGENDA_W:.1f}pt)"), 1)

    def test_a_figure_can_fill_the_slide(self) -> None:
        s = self.slides
        wide = {"figure": Path("x"), "px": (2000, 1000), "inset": None, "title": "題", "text": {"found": "一行"}, "marks": [],
                "ai_image": False, "id": "a", "section": "節", "kind": "new", "stage": "", "stages": list(s.STAGES)}
        heights = {880.0: 30.0, 240.0: 120.0, 280.0: 100.0, 320.0: 90.0}
        usual = s.choose_layout(wide, heights)
        full = s.choose_layout({**wide, "layout": "full"}, heights)
        bleed = s.choose_layout({**wide, "layout": "bleed"}, heights)
        area = lambda lay: lay["fig"][2] * lay["fig"][3]
        self.assertEqual((full["mode"], bleed["mode"]), ("full", "bleed"))
        self.assertGreater(area(full), 1.05 * area(usual))
        self.assertGreater(area(bleed), area(full))
        for lay in (full, bleed):                           # the line of text stays under the figure, on the page
            x, y, w, h = lay["fig"]
            self.assertGreaterEqual(x, s.FULL_MX - 0.1)
            self.assertLessEqual(x + w, s.PAGE_W - s.FULL_MX + 0.1)
            self.assertAlmostEqual(lay["text"][1], y + h + s.GAP)
            self.assertLessEqual(lay["text"][1] + lay["text"][3], s.BOTTOM + 0.1)
        self.assertEqual(s.choose_layout({**wide, "layout": "full"}, {})["fig"][3], s.FULL_BOTTOM - s.FULL_TOP)   # no text: the whole area
        self.assertFalse(s.choose_layout({**wide, "layout": "full"}, {880.0: 900.0})["fits"])
        root = Path("/")
        self.assertIn("#title[", s.page_typst({**wide, "figure": Path("/x.png"), "layout": "full"}, full, 5, root))
        self.assertNotIn("#title[", s.page_typst({**wide, "figure": Path("/x.png"), "layout": "bleed"}, bleed, 5, root))   # bleed has no title

    def test_an_inset_sits_by_the_title_or_in_a_corner_and_leads_to_its_slide(self) -> None:
        s = self.slides
        small = self.hub / "small.png"
        png(small, 400, 200)
        page = {"inset": small, "inset_at": "title", "inset_h": None, "layout": ""}
        fig = (40.0, 100.0, 800.0, 400.0)
        x, y, w, h, on_figure = s.inset_box(page, fig)
        self.assertEqual((w, h, on_figure), (144.0, 72.0, False))                 # beside the title: 72 pt high
        self.assertEqual(s.title_width(page), s.PAGE_W - 2 * s.MX - 144.0 - s.GAP)
        corner = {**page, "inset_at": "bottom-left"}
        x, y, w, h, on_figure = s.inset_box(corner, fig)
        self.assertEqual((w, h, on_figure), (220.0, 110.0, True))                 # in the figure: larger, and the title keeps its width
        self.assertEqual((x, y + h), (46.0, 494.0))
        self.assertEqual(s.title_width(corner), s.PAGE_W - 2 * s.MX)
        self.assertEqual(s.inset_box({**corner, "inset_h": 400}, fig)[2:4], (320.0, 160.0))   # at most 40% of the width
        self.assertEqual(s.inset_box({**corner, "inset_at": "top-right", "inset_h": 150}, fig)[:4], (534.0, 106.0, 300.0, 150.0))
        self.assertTrue(s.inset_box({**page, "layout": "bleed"}, fig)[4])         # no title to sit beside
        self.assertIsNone(s.inset_box({**page, "inset": None}, fig))

        self.call(s.cmd_new, "20261127", "--title", "個別ミーティング")
        self.call(s.cmd_add, "20261127", "whole", "--section", "alpha", "--title", "全体像", "--figure", str(self.alpha / "analysis/scan/out/a.png"))
        self.call(s.cmd_add, "20261127", "metric", "--section", "alpha", "--title", "指標", "--figure", str(self.alpha / "analysis/scan/out/a.png"))
        card = self.card("20261127", "metric")
        text = card.read_text(encoding="utf-8")
        card.write_text(text.replace('file = "a.png"', 'file = "a.png"\ninset = "cards/whole/a.png"'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        deck = self.hub / "slides/20261127/out"
        source = (deck / "deck.typ").read_text(encoding="utf-8")
        self.assertIn("#metadata(4) <p4>", source)
        self.assertIn("#link(<p4>, image(", source)            # the slide that shows the same file
        data = json.loads((deck / "deck.html").read_text(encoding="utf-8").split('type="application/json">', 1)[1].split("</script>", 1)[0])
        (link,) = data["pages"][4]["links"]
        self.assertEqual(link["to"], 3)
        self.assertAlmostEqual(link["box"][3], 100 * 72 / 540, places=2)
        check = json.loads((deck / "check.json").read_text(encoding="utf-8"))
        self.assertEqual([r.get("inset_to") for r in check["slides"]], [None, None, 4])
        card.write_text(card.read_text(encoding="utf-8").replace('inset = "cards/whole/a.png"',
                        'inset = "cards/whole/a.png"\ninset_at = "top-left"\ninset_to = "nowhere"'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 1)
        self.assertIn("inset_to の枚が無い", out)
        card.write_text(card.read_text(encoding="utf-8").replace('inset_to = "nowhere"', 'inset_to = "whole"\nlayout = "wide"'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 1)
        self.assertIn("layout は full か bleed", out)
        self.assertIn("#link(<p4>, box(fill: white", (deck / "deck.typ").read_text(encoding="utf-8"))   # in the corner, on a plate

    def test_a_slide_with_a_stage_shows_its_place_in_the_section(self) -> None:
        s = self.slides
        page = {"section": "高さの研究", "kind": "recap", "stage": "全体像", "stages": list(s.STAGES)}
        trail = s.trail_typst(page)
        self.assertIn('#text(fill: rgb("#111111"), weight: "medium", "全体像")', trail)
        self.assertIn('#text(fill: faint, "指標")', trail)
        self.assertIn("#place(bottom + right", trail)       # beside the page number
        self.assertNotIn("高さの研究", trail)                # the steps only
        self.assertEqual(s.trail_typst({**page, "stage": ""}), "")

        self.call(s.cmd_new, "20261127", "--title", "個別ミーティング")
        self.call(s.cmd_add, "20261127", "whole", "--section", "alpha", "--title", "全体像", "--figure", str(self.alpha / "analysis/scan/out/a.png"))
        deck = self.hub / "slides/20261127"
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        self.assertNotIn("測る場所", (deck / "out/deck.typ").read_text(encoding="utf-8"))   # no stage in the card: nothing shown
        index = deck / "INDEX.md"
        index.write_text(index.read_text(encoding="utf-8").replace("## alpha\n", "## alpha\n- 段階: 配置, 結果\n"), encoding="utf-8")
        card = self.card("20261127", "whole")
        card.write_text('stage = "結果"\n' + card.read_text(encoding="utf-8"), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        shown = '#text(fill: faint, "配置")#text(fill: faint, " › ")#text(fill: rgb("#111111"), weight: "medium", "結果")'
        self.assertIn(shown, (deck / "out/deck.typ").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((deck / "out/check.json").read_text(encoding="utf-8"))["slides"][-1]["stage"], "結果")
        index.write_text(index.read_text(encoding="utf-8").replace("- 節の表紙: あり", "- 節の表紙: あり\n- 現在地: なし"), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        self.assertNotIn(shown, (deck / "out/deck.typ").read_text(encoding="utf-8"))        # the deck turns it off
        index.write_text(index.read_text(encoding="utf-8").replace("- 現在地: なし", "- 現在地: 左下"), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 1)
        self.assertIn("「現在地」は 右下 か なし（左下）", out)
        index.write_text(index.read_text(encoding="utf-8").replace("- 現在地: 左下\n", ""), encoding="utf-8")
        card.write_text(card.read_text(encoding="utf-8").replace('stage = "結果"', 'stage = "指標"'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 1)
        self.assertIn("stage「指標」がこの節の段階（配置、結果）に無い", out)

    def test_the_html_deck_keeps_long_text_gzipped_and_a_heavy_still_as_png(self) -> None:
        s = self.slides
        long = "<svg>" + "<path d='M0 0L1 1'/>" * 400 + "</svg>"
        entry = s.packed("svg", long)
        self.assertEqual(list(entry), ["svgz"])
        self.assertLess(len(entry["svgz"]), len(long) / 5)
        self.assertEqual(unpacked(entry, "svg"), long)
        self.assertEqual(s.packed("svg", long), entry)                         # the same bytes every build
        self.assertEqual(s.packed("svg", "<svg/>"), {"svg": "<svg/>"})         # nothing to gain
        image = self.hub / "p.png"
        image.write_bytes(b"\x89PNG" + b"\0" * 60)
        self.assertEqual(s.still_entry(long, image), {"stillPng": base64.b64encode(image.read_bytes()).decode()})
        image.write_bytes(bytes(range(256)) * 40)
        self.assertEqual(s.still_entry(long, image), s.packed("still", long))   # the PNG is larger: keep the SVG
        self.assertEqual(s.still_entry(long, None), s.packed("still", long))
        page = s.deck_html("題", [long, "<svg/>"], {2: {"stillPng": "AAAA"}}, {2: {"kind": "frame", "html": "<body>" + "x" * 2000 + "</body>", "box": [0, 0, 1, 1]}},
                           [{"name": "節", "pages": [0, 1]}], {1: [{"box": [1, 2, 3, 4], "to": 1}]})
        data = json.loads(page.split('type="application/json">', 1)[1].split("</script>", 1)[0])
        self.assertEqual([sorted(d) for d in data["pages"]], [["links", "svgz"], ["media", "stillPng", "svg"]])
        self.assertEqual(unpacked(data["pages"][1]["media"], "html"), "<body>" + "x" * 2000 + "</body>")
        self.assertIn("DecompressionStream", page)                              # the viewer inflates them

    def test_text_reaches_typst_as_literals_and_marks_as_placed_shapes(self) -> None:
        s = self.slides
        self.assertEqual(s.rich('a "b" **key** #c'), '#"a \\"b\\" ";#key("key");#" #c";')
        arrow = s.mark_typst({"type": "arrow", "x1": 0.1, "y1": 0.1, "x2": 0.5, "y2": 0.1}, 800, 400)
        self.assertIn("line(start: (80.0pt, 40.0pt), end: (389.0pt, 40.0pt)", arrow)
        self.assertIn("polygon(", arrow)
        label = s.mark_typst({"type": "label", "x": 0.5, "y": 0.5, "text": "電位"}, 800, 400)
        self.assertIn('dx: 400.0pt, dy: 200.0pt', label)
        self.assertIn("white.transparentize", label)

    def test_build_writes_the_deck_and_reports_what_does_not_fit(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127", "--title", "個別ミーティング")
        self.call(s.cmd_add, "20261127", "height", "--section", "alpha", "--board", "高さは効くか")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 1)
        self.assertIn("タイトルが空", out)
        self.fill(self.card("20261127", "height"), "高さは効かない", "箱を高くしても**変わらない**。差は0.4%以内で、0.25 s、3 mまで見た。")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        deck = self.hub / "slides/20261127"
        check = json.loads((deck / "out/check.json").read_text(encoding="utf-8"))
        self.assertEqual((check["pages"], check["problems"]), (4, []))     # title, agenda, section cover, card
        self.assertTrue((deck / "out/deck.pdf").is_file() and (deck / "out/png/04.png").is_file())
        self.assertEqual([(x["page"], x["layout"]) for x in check["slides"]], [(3, "section"), (4, "below")])
        self.assertIn("文に数値が3個", "".join(check["slides"][1]["notes"]))
        source = (deck / "out/deck.typ").read_text(encoding="utf-8")
        self.assertIn("今回行ったこと", source)
        self.assertIn("「今回行ったこと」に要点の無い節: 高さの研究", out)
        self.assertEqual(check["agenda"], {"by": "section", "columns": 1, "no_point": ["高さの研究"]})
        self.assertIn("/20261127/cards/height/a.png", source)
        self.assertNotIn("scan/README.md", source)       # the source of a card is not shown
        self.assertNotIn("生成AI画像", source)
        card = self.card("20261127", "height")
        card.write_text(card.read_text(encoding="utf-8").replace('# ai_image = "道具の名前"', 'ai_image = "some image model"'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        self.assertIn("「生成AI画像」の印: 4 枚目", out)
        self.assertIn('"生成AI画像"', (deck / "out/deck.typ").read_text(encoding="utf-8"))
        self.assertIn('#text(size: 44pt, weight: "light", "高さの研究")', source)   # the cover of the section
        index = deck / "INDEX.md"
        index.write_text(index.read_text(encoding="utf-8").replace("- 節の表紙: あり", "- 節の表紙: なし"), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual((code, json.loads((deck / "out/check.json").read_text(encoding="utf-8"))["pages"]), (0, 3))

        text = self.card("20261127", "height").read_text(encoding="utf-8").replace("高さは効かない", "高" * 40)
        self.card("20261127", "height").write_text(text.replace('open = ""', 'open = "LONG"'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 1)
        self.assertIn("タイトルが1行に収まらない", out)
        self.assertIn("文が収まらない", out)

    def test_downloads_keep_only_the_latest_build_and_its_links_survive_archive(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127", "--title", "初稿")
        deck = self.hub / "slides/20261127"
        out = deck / "out"
        out.mkdir(exist_ok=True)
        for ext in ("pdf", "html"):  # A build from before versioned filenames
            (out / f"deck.{ext}").write_bytes(b"old")

        def build() -> dict:
            code, message = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
            self.assertEqual(code, 0, message)
            files = json.loads((out / "check.json").read_text(encoding="utf-8"))["files"]
            digest = hashlib.sha256((out / "deck.html").read_bytes()).hexdigest()[:5]
            _, status = self.call(s.cmd_status)
            for ext in ("pdf", "html"):
                name = f"deck_20261127_{digest}.{ext}"
                self.assertEqual(files[ext], name)
                self.assertIn(name, message)
                self.assertIn(name, status)
                self.assertFalse((out / name).is_symlink())
                self.assertTrue((out / name).samefile(out / f"deck.{ext}"))
            return files

        first = build()
        self.assertTrue((out / "tmp/measure.typ").is_file())
        self.assertFalse((out / "measure.typ").exists())
        screenshot = out / "tmp/check-59.png"
        screenshot.write_bytes(b"preview")
        self.assertEqual(build(), first)
        self.assertEqual(screenshot.read_bytes(), b"preview")
        index = deck / "INDEX.md"
        index.write_text(index.read_text(encoding="utf-8").replace("初稿", "改訂版"), encoding="utf-8")
        latest = build()
        self.assertNotEqual(first, latest)
        for name in first.values():   # only the latest build stays
            self.assertFalse((out / name).exists())
        others = sorted(x.name for x in out.iterdir() if x.name.startswith("deck") and x.suffix in (".pdf", ".html"))
        self.assertEqual(others, sorted(["deck.pdf", "deck.html", *latest.values()]))
        self.call(s.cmd_archive, "20261127")
        kept = self.hub / "slides/_archive/20261127/out"
        for ext, name in latest.items():
            self.assertTrue((kept / name).samefile(kept / f"deck.{ext}"))

    def test_a_movie_plays_in_the_html_deck_where_the_pdf_shows_its_still(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127", "--title", "個別ミーティング")
        self.call(s.cmd_add, "20261127", "height", "--section", "alpha", "--board", "高さは効くか")
        card = self.card("20261127", "height")
        self.fill(card, "高さは効かない", "箱を高くしても**変わらない**。")
        text = card.read_text(encoding="utf-8")
        self.assertIn('# movie = "x.webp"', text)          # the template says how to add one
        card.write_text(text.replace('# movie = "x.webp"', 'movie = "growth.gif"'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 1)
        self.assertIn("動画が無い", out)

        gif = b"GIF89a" + struct.pack("<HH", 1600, 400) + b"\0" * 32
        (card.parent / "growth.gif").write_bytes(gif)
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        self.assertIn("動画は 4 枚目", out)
        deck = self.hub / "slides/20261127/out"
        check = json.loads((deck / "check.json").read_text(encoding="utf-8"))
        self.assertEqual((check["html"]["movies"], check["slides"][1]["movie"], check["slides"][1]["notes"]), ([4], "growth.gif", []))
        self.assertEqual(check["html"]["interactive"], [])
        pdf, web = (deck / "deck.typ").read_text(encoding="utf-8"), (deck / "deck-html.typ").read_text(encoding="utf-8")
        self.assertIn("/20261127/cards/height/a.png", pdf)       # the PDF keeps the still
        self.assertNotIn("/20261127/cards/height/a.png", web)    # the HTML page leaves a hole for the movie
        self.assertIn("#page(fill: none)[", web)
        page = (deck / "deck.html").read_text(encoding="utf-8")
        self.assertIn("<title>個別ミーティング　", page)
        self.assertIn('id="side"', page)                       # the slide list on the left (S)
        data = json.loads(page.split('type="application/json">', 1)[1].split("</script>", 1)[0])
        self.assertEqual(len(data["pages"]), 4)
        kept = lambda d: any(k in d for k in ("still", "stillz", "stillPng"))    # the page as the PDF shows it, for the overview
        self.assertEqual([("media" in d, kept(d)) for d in data["pages"]], [(False, False)] * 3 + [(True, True)])
        self.assertEqual(data["sections"], [{"name": "表紙と今回行ったこと", "pages": [0, 1]}, {"name": "高さの研究", "pages": [2, 3]}])
        movie = data["pages"][3]["media"]
        self.assertEqual((movie["kind"], movie["mime"], movie["loop"], base64.b64decode(movie["data"])), ("image", "image/gif", True, gif))
        x, y, w, h = movie["box"]
        self.assertAlmostEqual(w / h, (1600 / 400) * (540 / 960), places=2)   # the figure's box, in percent of the page

        (card.parent / "growth.gif").write_bytes(b"GIF89a" + struct.pack("<HH", 400, 400) + b"\0" * 32)
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        self.assertIn("縦横比が違う", out)
        changed = json.loads((deck / "check.json").read_text(encoding="utf-8"))
        self.assertNotEqual(changed["files"]["pdf"], check["files"]["pdf"])  # only the movie changed
        card.write_text(card.read_text(encoding="utf-8").replace("file = \"a.png\"", "# no still"), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 1)
        self.assertIn("静止画（file）も要る", out)

    def test_an_interactive_figure_is_a_page_in_the_html_deck_and_a_still_in_the_pdf(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127", "--title", "個別ミーティング")
        self.call(s.cmd_add, "20261127", "height", "--section", "alpha", "--board", "高さは効くか")
        card = self.card("20261127", "height")
        self.fill(card, "高さは効かない", "箱を高くしても**変わらない**。")
        text = card.read_text(encoding="utf-8")
        self.assertIn('# interactive = "x.html"', text)
        card.write_text(text.replace('# interactive = "x.html"', 'interactive = "viewer.html"'), encoding="utf-8")
        page = ('<!doctype html><script src="three.js"></script><script>document.title = "</script>"</script><body>3D</body>'
                "<!-- 閉じない注釈")
        (card.parent / "viewer.html").write_text(page, encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        self.assertIn("触れる図は 4 枚目", out)
        deck = self.hub / "slides/20261127/out"
        check = json.loads((deck / "check.json").read_text(encoding="utf-8"))
        self.assertEqual((check["html"]["interactive"], check["slides"][1]["interactive"]), ([4], "viewer.html"))
        self.assertIn("別の file を読む（three.js）", "".join(check["slides"][1]["notes"]))
        source = (deck / "deck.html").read_text(encoding="utf-8")
        data = json.loads(source.split('type="application/json">', 1)[1].split("</script>", 1)[0])   # a "</script>" in the figure stays escaped
        self.assertNotIn("<!-- 閉じない注釈", source)          # an open comment in the data would swallow the viewer
        frame = data["pages"][3]["media"]
        self.assertEqual((frame["kind"], unpacked(frame, "html")), ("frame", page))
        self.assertIn("#page(fill: none)[", (deck / "deck-html.typ").read_text(encoding="utf-8"))

        card.write_text(card.read_text(encoding="utf-8").replace('interactive = "viewer.html"', 'interactive = "viewer.html"\nmovie = "growth.gif"'), encoding="utf-8")
        (card.parent / "growth.gif").write_bytes(b"GIF89a" + struct.pack("<HH", 1600, 400) + b"\0" * 32)
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 1)
        self.assertIn("どちらか一方", out)

    def beach_run(self, name: str, potential: float) -> Path:
        """A tiny BEACH run: a floor (mesh 1) and a tetrahedron (mesh 2) cut by the periodic side x = 0."""
        run = self.hub / "runs" / name
        (run / "work" / "latest").mkdir(parents=True)
        (run / "input").mkdir()
        p = 1.0e-4
        floor = [[0, 0, 0, p, 0, 0, 0, p, 0], [p, 0, 0, p, p, 0, 0, p, 0]]
        a, b, c, d = (0.98e-4, 0.5e-4, 0.3e-4), (0.02e-4, 0.5e-4, 0.3e-4), (0.01e-4, 0.55e-4, 0.33e-4), (0.99e-4, 0.52e-4, 0.36e-4)
        tetra = [[*a, *b, *c], [*a, *b, *d], [*a, *c, *d], [*b, *c, *d]]
        rows = [(1, t) for t in floor] + [(2, t) for t in tetra]
        lines = ["elem_idx,v0x,v0y,v0z,v1x,v1y,v1z,v2x,v2y,v2z,charge_C,mesh_id"]
        lines += [f"{i + 1}," + ",".join(f"{x:.6e}" for x in t) + f",{-1e-15 * (i + 1):.3e},{m}" for i, (m, t) in enumerate(rows)]
        (run / "work/latest/mesh_triangles.csv").write_text("\n".join(lines) + "\n")
        (run / "work/latest/mesh_potential.csv").write_text(
            "elem_idx,potential_V\n" + "".join(f"{i + 1},{potential * (1 if i % 2 else -1) * (i + 1):.4e}\n" for i in range(len(rows))))
        (run / "work/latest/checkpoint_latest.txt").write_text("schema_version=1\nbatches=1000\n")
        (run / "input/beach.toml").write_text(
            "[run.batch]\nduration_s = 2.0\n[domain]\nbox_min = [0.0, 0.0, 0.0]\nbox_max = [1.0e-4, 1.0e-4, 3.0e-4]\n"
            "periodic_axes = [\"x\", \"y\"]\n[[particles.species]]\ndrift_velocity_m_s = [0.0, 0.0, -4.0e5]\n"
            "[[particles.species]]\nray_direction = [0.70710678, 0.0, -0.70710678]\n")
        return run

    def test_a_3d_surface_is_made_from_beach_runs_and_turns_together(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127", "--title", "個別ミーティング")
        self.call(s.cmd_add, "20261127", "surface", "--section", "alpha", "--title", "表面電位")
        one, two = self.beach_run("R1", 3.0), self.beach_run("R2", 50.0)
        card = self.card("20261127", "surface")
        card.write_text(card.read_text(encoding="utf-8").replace('# [[figures]]\n# file = "fig.png"\n',
            f'[[figures]]\n[figures.mesh3d]\nruns = ["{one}", "{two}"]\nlabels = ["45°", "60°"]\n'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        self.assertIn("触れる図は 4 枚目", out)
        deck = self.hub / "slides/20261127"
        snap = json.loads((deck / "cards/surface/mesh3d-1.json").read_text(encoding="utf-8"))
        self.assertEqual((len(snap["views"]), len(snap["geoms"]), snap["triangles"], snap["scale"]["bound"]), (2, 1, 6, 500.0))
        verts = snap["geoms"][0]["vertices"]
        tet = [verts[3 * k] for k in snap["geoms"][0]["triangles"][6:]]       # the tetrahedron, after unwrapping
        self.assertLess(max(tet) - min(tet), 10.0)                             # in one piece (a radius-100 frame)
        self.assertTrue((deck / "out/gen/surface-1.svg").is_file())
        self.assertIn("/20261127/out/gen/surface-1.svg", (deck / "out/deck.typ").read_text(encoding="utf-8"))
        page = (deck / "out/deck.html").read_text(encoding="utf-8")
        data = json.loads(page.split('type="application/json">', 1)[1].split("</script>", 1)[0])
        media = data["pages"][3]["media"]
        self.assertEqual((media["kind"], media["preload"]), ("frame", True))
        self.assertIn("45°", unpacked(media, "html"))
        (one / "work/latest/mesh_potential.csv").write_text("elem_idx,potential_V\n" + "".join(f"{i + 1},1.0\n" for i in range(6)))
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        self.assertIn("run の出力が mesh3d-1.json を作った後に変わっている", out)

    def test_frames_switch_with_one_or_two_sliders(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127", "--title", "個別ミーティング")
        self.call(s.cmd_add, "20261127", "sweep", "--section", "alpha", "--title", "走査")
        card = self.card("20261127", "sweep")
        for name in ("f-a1.png", "f-a2.png", "f-b1.png"):
            png(card.parent / "frames" / name, 800, 400)
        (card.parent / "frames.csv").write_text("# test\nfile,a,b\nframes/f-a1.png,1,x\nframes/f-a2.png,2,x\nframes/f-b1.png,1,y\n", encoding="utf-8")
        card.write_text(card.read_text(encoding="utf-8").replace('# [[figures]]\n# file = "fig.png"\n',
            '[[figures]]\n[figures.frames]\nindex = "frames.csv"\nstill = "frames/f-a2.png"\n'
            '[[figures]]\ntitle = "コマ送り"\n[figures.frames]\nfiles = "frames/*.png"\nfps = 2\n'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        source = (self.hub / "slides/20261127/out/deck.typ").read_text(encoding="utf-8")
        self.assertIn("/20261127/cards/sweep/frames/f-a2.png", source)          # the still named in the card
        self.assertIn("/20261127/cards/sweep/frames/f-a1.png", source)          # the first frame by default
        page = (self.hub / "slides/20261127/out/deck.html").read_text(encoding="utf-8")
        data = json.loads(page.split('type="application/json">', 1)[1].split("</script>", 1)[0])
        grid = json.loads(unpacked(data["pages"][3]["media"], "html").split("const D = ", 1)[1].split(";\n", 1)[0])
        self.assertEqual([p["values"] for p in grid["params"]], [["1", "2"], ["x", "y"]])
        self.assertEqual((len(grid["frames"]), grid["start"]), (3, [1, 0]))
        flat = json.loads(unpacked(data["pages"][4]["media"], "html").split("const D = ", 1)[1].split(";\n", 1)[0])
        self.assertEqual((flat["params"][0]["values"], flat["fps"]), (["f-a1", "f-a2", "f-b1"], 2.0))

    def test_an_svg_figure_is_sized_by_its_view_box(self) -> None:
        s = self.slides
        svg = self.hub / "f.svg"
        svg.write_text('<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0 0 1600 800"></svg>', encoding="utf-8")
        self.assertEqual(s.image_size(svg), (1600.0, 800.0))
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="320pt" height="240pt"></svg>', encoding="utf-8")
        self.assertEqual(s.image_size(svg), (320.0, 240.0))

    def test_the_size_of_a_movie_is_read_from_its_header(self) -> None:
        path = self.hub / "clip.mp4"
        tkhd = b"\0" * 4 + b"\0" * 20 + b"\0" * 16 + b"\0" * 36 + struct.pack(">II", 1280 << 16, 720 << 16)
        path.write_bytes(b"\0\0\0\x18ftypisom" + b"\0" * 12 + struct.pack(">I", 8 + len(tkhd)) + b"tkhd" + tkhd)
        self.assertEqual(self.slides.movie_size(path), (1280, 720))
        path.write_bytes(b"not a movie")
        self.assertIsNone(self.slides.movie_size(path))
        path = self.hub / "clip.webp"
        path.write_bytes(b"RIFF\0\0\0\0WEBPVP8X" + b"\0" * 8 + (703).to_bytes(3, "little") + (472).to_bytes(3, "little"))
        self.assertEqual(self.slides.movie_size(path), (704, 473))

    def test_a_table_is_set_in_the_largest_type_that_fits(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127")
        self.call(s.cmd_add, "20261127", "values", "--section", "alpha", "--title", "条件ごとの値")
        card = self.card("20261127", "values")
        (card.parent / "t.csv").write_text("# 写し\n条件,放出分布,表面電位 [V]\n通常,Maxwell,+5.783\n通常,月試料,**+0.350**\n希薄,Maxwell,−7.5\n", encoding="utf-8")
        card.write_text(card.read_text(encoding="utf-8").replace('# [[figures]]\n# file = "fig.png"', '[[figures]]\ntable = "t.csv"'), encoding="utf-8")
        code, out = self.call(s.cmd_build, "20261127", "--typst", str(self.typst))
        self.assertEqual(code, 0, out)
        deck = self.hub / "slides/20261127"
        self.assertEqual(json.loads((deck / "out/check.json").read_text(encoding="utf-8"))["slides"][-1]["layout"], "table")
        source = (deck / "out/deck.typ").read_text(encoding="utf-8")
        self.assertIn("#text(size: 20pt)[#table(columns: 3,", source)     # 600 x 240 pt at 20 pt fits
        self.assertIn("align: (left, left, right, )", source)             # the column of numbers
        self.assertIn('#key("+0.350");', source)
        self.assertEqual(source.count("table.hline(stroke: 0.5pt + muted)"), 1)   # between 通常 and 希薄
        rows = [["a", "b"]] + [["x", "1"]] * 3
        self.assertEqual(s.table_layout(0.0, {z: (40.0 * z, 30.0 * z) for z in s.TABLE_SIZES})["table"][2], 14)
        self.assertFalse(s.table_layout(0.0, {z: (90.0 * z, 30.0 * z) for z in s.TABLE_SIZES})["fits"])
        wide = {z: (880.0, 9.0 * z, 60.0 * z, 5.0 * z) for z in s.TABLE_SIZES}     # wraps at 20 and 18, fits unwrapped at 14
        self.assertEqual(s.table_layout(0.0, wide)["table"][2], 20)                 # 14 is below the floor: wrap at 20
        fair = {z: (880.0, 9.0 * z, 50.0 * z, 5.0 * z) for z in s.TABLE_SIZES}     # fits unwrapped at 16
        self.assertEqual(s.table_layout(0.0, fair)["table"][2], 16)
        self.assertIn("columns: 2", s.table_typst(rows, 16))

    def test_an_archived_deck_keeps_the_library_cards_it_used(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261127")
        self.call(s.cmd_add, "20261127", "setup", "--section", "alpha", "--title", "配置", "--library",
                  "--figure", str(self.alpha / "analysis/scan/out/a.png"))
        library = self.hub / "slides/_library/alpha/setup"
        self.assertEqual(tomllib.loads((library / "card.toml").read_text(encoding="utf-8"))["kind"], "recap")
        self.assertIn("| `_library/alpha/setup` | おさらい | 配置 |", (self.hub / "slides/20261127/INDEX.md").read_text(encoding="utf-8"))
        with self.assertRaises(SystemExit):
            self.call(s.cmd_archive, "20261127")            # not built yet
        self.call(s.cmd_archive, "20261127", "--force")
        kept = self.hub / "slides/_archive/20261127"
        self.assertFalse((self.hub / "slides/20261127").exists())
        self.assertTrue((kept / "_library/alpha/setup/a.png").is_file())
        edited = (library / "card.toml").read_text(encoding="utf-8").replace('title = "配置"', 'title = "後で直した"')
        (library / "card.toml").write_text(edited, encoding="utf-8")
        self.assertEqual(s.load_card(kept, "_library/alpha/setup")["title"], "配置")

        self.call(s.cmd_new, "20261204")
        self.call(s.cmd_add, "20261204", "_library/alpha/setup")
        _, sections = s.read_index(self.hub / "slides/20261204")
        self.assertEqual(sections[0]["cards"], ["_library/alpha/setup"])

    def test_status_lists_answers_newer_than_the_last_presentation(self) -> None:
        s = self.slides
        self.call(s.cmd_new, "20261101")
        self.call(s.cmd_add, "20261101", "old", "--section", "alpha", "--title", "前回")
        self.call(s.cmd_archive, "20261101", "--force")
        _, out = self.call(s.cmd_status)
        self.assertIn("高さは効くか", out)                  # confirmed 11-06, after the deck of 11-01
        self.assertNotIn("幅は効くか", out)                 # confirmed 10-20, before it
        self.assertNotIn("接合なしでも同じか", out)         # no answer yet
        self.call(s.cmd_new, "20261127")
        self.call(s.cmd_add, "20261127", "height", "--section", "alpha", "--board", "高さは効くか")
        _, out = self.call(s.cmd_status)
        self.assertIn("20261127", out)
        self.assertNotIn("2026-11-06  高さは効くか", out)   # already on a card


if __name__ == "__main__":
    unittest.main()
