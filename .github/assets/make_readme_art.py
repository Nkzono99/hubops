#!/usr/bin/env python3
"""Build the README figures (hero-*.svg, pipeline-*.svg) from readme_art.typ.

    python3 .github/assets/make_readme_art.py [--font-path DIR] [--typst PATH]

Needs Typst and the fonts IBM Plex Mono and IBM Plex Sans JP (OFL; both are in
https://github.com/google/fonts under ofl/). Give their directory with --font-path
when they are not installed. Typst writes the text as outlines, so the SVG files
do not need the fonts. The title and the description of each figure are added
here, because Typst does not write them.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent

FIGURES = {
    "hero": (
        "hubops",
        "開発・実験・論文・スライドを、1 つの入口からラインで回す。 $ hubops init   あとは会話で。 "
        "hub/ — runops · paperops · typst · git。 "
        "codes/ — worktree — emses, emout — テスト → 採用。 "
        "projects/ — runops — crater, dust — running 2。 "
        "papers/ — paperops — sheath — 課題 → 次の実験。 "
        "slides/ — typst — 20261127/deck.pdf — 差分のみ。 "
        "board.html: 結論・図・残る問いを横断して集約。",
    ),
    "pipeline": (
        "HUB WORKFLOW",
        "Codex / Claude Code に自然文で頼むだけ。 "
        "01  projects/ — runops — 実験・解析。計算の投入・進捗確認。結論と図を board.html へ。 "
        "board.html → 02  papers/ — paperops — 論文。執筆・図表の管理。進捗確認と課題の整理。 "
        "図・結論 → 03  slides/ — typst — 進捗スライド。結果を card 化・PDF 生成。発表後 archive（次は差分）。"
        "論文から実験へ戻る矢印は「進捗確認・課題 → 次の実験計画」。 "
        "3 つの工程の下に codes/ — git worktree — 開発（任意）。simulator・ライブラリ・道具を、"
        "worktree を切って実装・テスト。できた版を project が採用（継続中の系列は版を固定）。"
        "実験から開発へ「機能・修正の依頼」、開発から実験へ「新しい版」。 "
        "projects/ · papers/ · codes/ は symlink（単独利用も可）。",
    ),
}


def build(typst: str, font_path: str | None, fig: str, theme: str) -> Path:
    out = HERE / f"{fig}-{theme}.svg"
    command = [typst, "compile", "--input", f"fig={fig}", "--input", f"theme={theme}"]
    if font_path:
        command += ["--font-path", font_path]
    subprocess.run([*command, str(HERE / "readme_art.typ"), str(out)], check=True)
    title, desc = FIGURES[fig]
    svg = out.read_text(encoding="utf-8")
    head, sep, rest = svg.partition(">")
    if not head.startswith("<svg") or not sep:
        raise SystemExit(f"{out.name}: not the SVG that Typst writes")
    head = head.replace("<svg", '<svg role="img" aria-labelledby="title desc" xml:lang="ja"', 1)
    labels = f'<title id="title">{escape(title)}</title><desc id="desc">{escape(desc)}</desc>'
    out.write_text(f"{head}>{labels}{rest}", encoding="utf-8")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--font-path", help="directory with the IBM Plex fonts")
    parser.add_argument("--typst", default="typst", help="the typst executable")
    args = parser.parse_args()
    for fig in FIGURES:
        for theme in ("light", "dark"):
            print(build(args.typst, args.font_path, fig, theme).relative_to(HERE.parents[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
