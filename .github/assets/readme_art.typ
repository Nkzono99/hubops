// README の図（hero と pipeline）。make_readme_art.py が明・暗の 4 枚の SVG にする。
// 書体は IBM Plex Mono と IBM Plex Sans JP（SVG には輪郭で入る）。座標は pt。

#let theme = sys.inputs.at("theme", default: "light")
#let fig = sys.inputs.at("fig", default: "pipeline")

#let pal = if theme == "dark" {
  (
    bg: rgb("#12181c"), panel: rgb("#12181c"), line: rgb("#26313a"), note: rgb("#1b242b"),
    strong: rgb("#e8eef1"), muted: rgb("#9aa7b0"),
    teal: rgb("#3fc1b4"), teal-bg: rgb("#143330"),
    blue: rgb("#6aa6ff"), blue-bg: rgb("#142640"),
    green: rgb("#6cc77a"), green-bg: rgb("#15301b"),
    amber: rgb("#e3a548"), amber-bg: rgb("#33260f"),
    violet: rgb("#b7a2ff"), violet-bg: rgb("#251f42"),
  )
} else {
  (
    bg: rgb("#fbfcfc"), panel: rgb("#fbfcfc"), line: rgb("#dfe5e8"), note: rgb("#e8eef0"),
    strong: rgb("#151a1e"), muted: rgb("#4a565f"),
    teal: rgb("#0e6e68"), teal-bg: rgb("#e3f1ef"),
    blue: rgb("#1f63c6"), blue-bg: rgb("#e6eefb"),
    green: rgb("#2f7d3a"), green-bg: rgb("#e7f3e8"),
    amber: rgb("#a0620c"), amber-bg: rgb("#fbf0dc"),
    violet: rgb("#6a4bc4"), violet-bg: rgb("#eeeafb"),
  )
}

#let W = 633.6pt
#let H = if fig == "hero" { 244.8pt } else { 334.8pt }

#set page(width: W, height: H, margin: 0pt, fill: none)
#set text(lang: "ja", top-edge: "cap-height", bottom-edge: "baseline")

#let mono(size, body, fill: pal.muted, weight: "regular") = text(
  font: ("IBM Plex Mono", "IBM Plex Sans JP"), size: size, fill: fill, weight: weight, body,
)
#let sans(size, body, fill: pal.muted, weight: "regular") = text(
  font: "IBM Plex Sans JP", size: size, fill: fill, weight: weight, body,
)

// (x, y) は文字の baseline の左端・右端・中央。
#let put(x, y, body) = place(bottom + left, dx: x, dy: y - H, body)
#let putr(x, y, body) = place(bottom + right, dx: x - W, dy: y - H, body)
#let putc(x, y, body) = place(bottom + left, dx: x - 150pt, dy: y - H, box(width: 300pt, align(center, body)))
#let at(x, y, body) = place(top + left, dx: x, dy: y, body)

#let tag(label, fg, bg, size: 8pt, height: 13.3pt, width: auto) = box(
  width: width, height: height, radius: height / 2, fill: bg,
  inset: (left: 5.4pt, right: 6.4pt),
  align(left + horizon, grid(
    columns: 2, column-gutter: 4pt, align: horizon,
    circle(radius: 1.8pt, fill: fg), mono(size, label, fill: fg, weight: "medium"),
  )),
)

#let stroke-of(color, width) = (paint: color, thickness: width, cap: "round", join: "round")

// 先端が (x, y) の矢じり。dir は進む向き。
#let head(x, y, dir, color, width, size: 3.55pt, half: 2.75pt) = {
  let (a, b) = if dir == "right" {
    ((x - size, y - half), (x - size, y + half))
  } else if dir == "left" {
    ((x + size, y - half), (x + size, y + half))
  } else if dir == "up" {
    ((x - half, y + size), (x + half, y + size))
  } else {
    ((x - half, y - size), (x + half, y - size))
  }
  at(0pt, 0pt, curve(stroke: stroke-of(color, width), curve.move(a), curve.line((x, y)), curve.line(b)))
}
#let seg(x1, y1, x2, y2, color, width) = at(0pt, 0pt, line(
  start: (x1, y1), end: (x2, y2), stroke: stroke-of(color, width),
))

// 背景
#at(0pt, 0pt, rect(width: W, height: H, radius: 8.64pt, fill: pal.bg))

#if fig == "hero" {
  let top = 14.4pt // 3 行だったときからの下げ幅
  put(33pt, 82pt + top, mono(36pt, [hubops], fill: pal.strong, weight: "bold"))
  at(33pt, 93.7pt + top, rect(width: 29pt, height: 3.6pt, radius: 1.8pt, fill: pal.teal))
  put(32.4pt, 125.6pt + top, sans(14.3pt, [開発・実験・論文・スライドを、], fill: pal.strong, weight: "medium"))
  put(32.4pt, 147.2pt + top, sans(14.3pt, [1 つの入口からラインで回す。], fill: pal.strong, weight: "medium"))
  put(32.4pt, 183pt + top, mono(10pt, [\$ hubops init]))
  put(130pt, 183pt + top, sans(9.8pt, [あとは会話で]))

  // 右の panel
  let (px, py, pw, ph) = (268.3pt, 26.2pt, 339pt, 192.4pt)
  at(px, py, rect(width: pw, height: ph, radius: 6pt, fill: pal.panel, stroke: 1pt + pal.line))
  seg(px, py + 29.8pt, px + pw, py + 29.8pt, pal.line, 1pt)
  put(281pt, 45.6pt, mono(8.8pt, [hub/]))
  putr(594pt, 45.6pt, mono(8.8pt, [runops · paperops · typst · git]))

  let rows = (
    ([codes/], [worktree], pal.violet, pal.violet-bg, mono(8.8pt, [emses, emout], fill: pal.strong), mono(8.8pt, [テスト → 採用])),
    ([projects/], [runops], pal.blue, pal.blue-bg, mono(8.8pt, [crater, dust], fill: pal.strong), mono(8.8pt, [running 2])),
    ([papers/], [paperops], pal.green, pal.green-bg, mono(8.8pt, [sheath], fill: pal.strong), mono(8.8pt, [課題 → 次の実験])),
    ([slides/], [typst], pal.amber, pal.amber-bg, mono(8.8pt, [20261127/deck.pdf], fill: pal.strong), mono(8.8pt, [差分のみ])),
  )
  for (i, row) in rows.enumerate() {
    let y = 80pt + i * 27.8pt
    put(281pt, y, mono(8.8pt, row.at(0), fill: pal.strong))
    at(341.2pt, y - 9.9pt, tag(row.at(1), row.at(2), row.at(3), size: 8.8pt, height: 13.7pt, width: 64.7pt))
    put(417.6pt, y, row.at(4))
    putr(594pt, y, row.at(5))
  }
  at(381.8pt, 184.6pt, rect(width: 212.2pt, height: 18.4pt, radius: 3pt, fill: pal.note))
  put(390pt, 197pt, mono(8.4pt, [board.html:]))
  put(450pt, 197pt, sans(8.4pt, [結論・図・残る問いを横断して集約]))
} else {
  put(23.04pt, 28.8pt, mono(8.64pt, [HUB WORKFLOW], weight: "medium"))
  putr(610.56pt, 28.8pt, sans(9.5pt, [Codex / Claude Code に自然文で頼むだけ]))

  // 3 つの工程
  let by = 55.44pt
  let (bw, bh) = (163.2pt, 121.68pt)
  let boxes = (
    (23.04pt, [01], [projects/], [runops], pal.blue, pal.blue-bg, [実験・解析], [計算の投入・進捗確認], [結論と図を board.html へ]),
    (235.2pt, [02], [papers/], [paperops], pal.green, pal.green-bg, [論文], [執筆・図表の管理], [進捗確認と課題の整理]),
    (447.36pt, [03], [slides/], [typst], pal.amber, pal.amber-bg, [進捗スライド], [結果を card 化・PDF 生成], [発表後 archive（次は差分）]),
  )
  for b in boxes {
    let bx = b.at(0)
    at(bx, by, rect(width: bw, height: bh, radius: 5.98pt, fill: pal.panel, stroke: 1pt + pal.line))
    put(bx + 13pt, by + 22.2pt, mono(8.3pt, b.at(1)))
    put(bx + 33.8pt, by + 22.2pt, mono(8.3pt, b.at(2), fill: pal.strong, weight: "medium"))
    place(top + right, dx: bx + 150.4pt - W, dy: by + 12.9pt, tag(b.at(3), b.at(4), b.at(5)))
    put(bx + 13pt, by + 56.6pt, sans(17.4pt, b.at(6), fill: pal.strong, weight: "bold"))
    put(bx + 13pt, by + 82.6pt, sans(10.3pt, b.at(7)))
    put(bx + 13pt, by + 100.6pt, sans(10.3pt, b.at(8)))
  }
  for (x, label) in ((190.04pt, mono(6.9pt, [board.html])), (402.2pt, sans(6.9pt, [図・結論]))) {
    seg(x, 115.2pt, x + 41.36pt, 115.2pt, pal.muted, 0.82pt)
    head(x + 41.36pt, 115.2pt, "right", pal.muted, 0.82pt)
    putc(x + 20.7pt, 108.2pt, label)
  }

  // 論文から実験へ戻る
  let (fx1, fx2, fy) = (172pt, 364pt, 216pt)
  let bottom = by + bh
  at(0pt, 0pt, curve(
    stroke: stroke-of(pal.teal, 0.98pt),
    curve.move((fx2, bottom + 0.5pt)),
    curve.line((fx2, fy - 7.2pt)),
    curve.quad((fx2, fy), (fx2 - 7.2pt, fy)),
    curve.line((fx1 + 7.2pt, fy)),
    curve.quad((fx1, fy), (fx1, fy - 7.2pt)),
    curve.line((fx1, bottom + 1.2pt)),
  ))
  head(fx1, bottom + 1.2pt, "up", pal.teal, 0.98pt, size: 4.1pt, half: 3pt)
  at(188.5pt, fy - 10pt, box(
    width: 159pt, height: 20pt, radius: 10pt, fill: pal.teal-bg,
    align(center + horizon, sans(9.4pt, [進捗確認・課題 → 次の実験計画], fill: pal.teal, weight: "semibold")),
  ))

  // 開発の層（codes/）と、実験との行き来
  let (cy, ch) = (240pt, 56pt)
  at(23.04pt, cy, rect(width: W - 46.08pt, height: ch, radius: 5.98pt, fill: pal.panel, stroke: 1pt + pal.line))
  put(36.04pt, cy + 22.2pt, mono(8.3pt, [codes/], fill: pal.strong, weight: "medium"))
  at(72pt, cy + 12.9pt, tag([git worktree], pal.violet, pal.violet-bg))
  put(36.04pt, cy + 44.4pt, sans(15pt, [開発], fill: pal.strong, weight: "bold"))
  put(76pt, cy + 43.6pt, sans(8.6pt, [（任意）]))
  put(235.2pt, cy + 23.4pt, sans(10.3pt, [simulator・ライブラリ・道具を、worktree を切って実装・テスト]))
  put(235.2pt, cy + 41.4pt, sans(10.3pt, [できた版を project が採用（継続中の系列は版を固定）]))

  let (dx, ux) = (48pt, 126pt)
  seg(dx, bottom + 1.2pt, dx, cy - 1.6pt, pal.violet, 0.98pt)
  head(dx, cy - 1.6pt, "down", pal.violet, 0.98pt, size: 4.1pt, half: 3pt)
  put(dx + 6.5pt, 211.6pt, sans(7.4pt, [機能・修正の依頼], fill: pal.violet, weight: "medium"))
  seg(ux, cy - 1.2pt, ux, bottom + 1.6pt, pal.violet, 0.98pt)
  head(ux, bottom + 1.6pt, "up", pal.violet, 0.98pt, size: 4.1pt, half: 3pt)
  put(ux + 6.5pt, 211.6pt, sans(7.4pt, [新しい版], fill: pal.violet, weight: "medium"))

  putr(610.56pt, 316pt, {
    mono(8.4pt, [projects/ · papers/ · codes/])
    sans(8.4pt, [ は symlink（単独利用も可）])
  })
}
