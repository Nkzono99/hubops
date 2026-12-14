---
name: hub-slides
description: Add a result to the hub's progress slides, or build and archive a deck (slides/ in the hub, ./hub slides). Use when the user says 「進捗スライドに追加しておいて」, asks for slides for a meeting or a progress report, wants a slide fixed, or has presented a deck. 進捗スライドへの結果の追加、作成、発表後の archive。
---

# 進捗スライド

hub の `slides/` に、結果 1 つを card 1 つとして溜めていき、発表ごとの deck にまとめる。
deck は PDF（と 1 枚ごとの PNG）になる。同じ枚を 1 file の HTML 版にも書き出し、
動画と触れる図はそこで動く。PDF には同じ場所に静止画が出る（下の「動画と触れる図」）。発表したら archive し、次の deck は前回からの差分だけで作る。

```
slides/
├── <発表日>/INDEX.md          索引 = 並び順。project ごとの節に card を並べた表
├── <発表日>/cards/<slug>/     card.toml、図の写し、描いた図の script と data
├── <発表日>/out/              deck_YYYYMMDD_hhhhh.pdf と .html、png/NN.png、check.json
├── <発表日>/out/tmp/          確認用のスクリーンショット、一覧画像、検査用スクリプトと一時ファイル
├── _library/<project>/<slug>/ 使い回す card（設定、模式図、モデルの説明）
└── _archive/<発表日>/         発表済みの deck
```

`./hub slides` は hub directory で実行する。build を login node で走らせてよいか、Typst の場所などは
その hub の `AGENTS.md` に従う。

## 結果を追加する

1. **deck を決める。** `./hub slides status` で作業中の deck を見る。無ければ
   `./hub slides new YYYYMMDD --title "題"`（名前は発表予定日）。
2. **載せる結論を確かめる。** 図を開いて確かめ、LOG か解析の README に記録された結論を載せる。
   記録前の面白い結果も載せてよいが、`limits` に暫定であることと理由（単一 seed、定常前など）を書く。
3. **card を作る。** board にある結果なら問いの文で指す。図と出どころが写され、答えは下書きとして
   comment に入る。
   ```bash
   ./hub slides add 20261127 offset-uv --section conductor_with_terrain --board "離れた地表を照らしても"
   ./hub slides add 20261127 packing --section grain_packing --title "…" --figure projects/grain_packing/analysis/x/out/fig2.png
   ```
   card は追加日に関係なく、その project の節の末尾に入る。節の中の順番は INDEX.md の行を入れ替えて直す。
   各節の前には表紙が 1 枚入る（節の `表示名` と `説明`。説明は hub の AGENTS.md の表から写され、INDEX.md で直せる）。
   deck の先頭の `- 節の表紙: なし` で入れなくできる。
4. **`card.toml` を書く。** 下の「節の組み立て」と「1 枚の作り方」に従う。その節に場の全体像の枚が無ければ、指標の枚より先に作る。
   新規の結果を足したら、INDEX.md のその節の `- 要点:` を、今回その節で言えることの 1 行に書く・直す（下の「今回行ったこと」）。
5. **build して、足した枚の PNG を開く。** `./hub slides build 20261127`。直したら build し直す。
   目視確認用に作った画像やブラウザの検査記録は、その deck の `out/tmp/` に置く。
6. **報告する。** PDF と HTML は `build` や `status` に出る発表日とハッシュ付きの名前でリンクする。
   `hhhhh` は動画や静止画を含む HTML の SHA-256 の先頭 5 桁。`out/` には最新版だけが残り、`deck.pdf` と `deck.html` はそれへのリンク。
   足した card、何枚目か、開いて確かめた枚、job を使ったなら id と資源を伝える。

## 今回行ったこと（2 枚目）

2 枚目は、新規の card がある節を 1 行ずつ並べる。節の表示名の下に、INDEX.md のその節の `- 要点:` が小さく出る。

```markdown
## small_body_charging

- 表示名: 小天体の帯電
- 説明: …（節の表紙に出る）
- 要点: 平面との差が **10%** になる境は半径 7.5–10 m
```

- 要点は、今回その節で分かったことを 1 行（30 字ほど）で書く。card のタイトルを並べない。`**…**` は色が付く。
- 1 列に収まれば 1 列、収まらなければ 2 列にし、それでも収まらなければ文字を小さくする。card を足しても行は増えない。
- 要点の無い節は、build が名前を挙げる（表示名だけの行になる）。
- 以前の、新規の card のタイトルを節ごとに並べる形に戻すなら、deck の先頭に `- 今回行ったこと: card` と書く。

## 節の組み立て：大枠から指標へ

聞き手がまず知りたいのは、計算の中で何が起きているかという大枠で、指標はその中の 1 つの特徴を数にしたものである。
指標の比較プロットと模式図だけで節を作ると、指標が何を測っているのか、どこが面白いのかが伝わらない。
各節（project）は次の順に組む。

1. **設定。** 何をどこに置き、何を当てたか。計算の実際の形（run の入力・mesh・粒子の配置から描いたもの）を基本にし、
   模式図は補う程度にする。
2. **全体像。** 計算の中で起きていることを場で見せる。電位・密度・電場・電流（流線）、粒子の配置と電荷などの 2D 断面か 3D。
   時間で変わるなら動画かコマのスライダー（下の「動画と触れる図」）。比べる条件があれば同じ色の尺度で並べ、対照との差の場も置く。
   主張に直接効かない図でも、計算の姿をつかむのに要るなら置く。おさらいの節でも 1 枚は入れる（前回の図の再掲でよい）。
3. **指標の位置づけ。** 指標をどこで・どう測ったかを、全体像の図の上に印（点・線・領域と名前）で示す。
   指標が全体像のどの特徴を数にしたものかを文で言う。
4. **指標。** 比較のプロット。全体像の図と同じ名前と色を使い、測った場所の小さな図を `inset` に置いて全体像へ戻れるようにする。
   inset は題の右に高さ 72 pt で出るので、全体像の図を縮めて使わず、測った場所のまわりだけを横長に切り、字を大きくした専用の図を描く。
   72 pt では読めない図は、`inset_at = "top-right"`（`bottom-right`・`top-left`・`bottom-left`）で図の隅の空いた所に置く。
   高さは 110 pt（`inset_h` で変えられる。図の高さの 45%、幅の 40% まで）で、題は幅いっぱいを使える。隅は曲線や label の無い所を選ぶ。
   inset は切り出し元の枚へのリンクになる（PDF でも HTML 版でも、押すとその枚へ飛ぶ。HTML 版は B で戻る）。行き先は、同じ file を
   図に出している枚。専用に描いた inset は `inset_to = "card 名"`（その card の何枚目かは `"card 名#2"`）で指す。

card（か `[[figures]]`）に `stage = "全体像"` のように上の段を書くと、その枚のページ番号の左に「設定 › **全体像** › 測る場所 › 指標」が
小さく出て、聞き手が節のどこにいるかを追える。節の枚にはそろえて書く（`stage` の無い枚には出ない）。段の名前が上の 4 つと違う節は、
INDEX.md の節に `- 段階: つなぎ方, 距離置換, …` と書く。deck 全体で出さないなら、deck の先頭に `- 現在地: なし`。

全体像の図が解析の出力に無ければ、run の出力から描く。描画は解析として project で行い、記録してから載せる
（agent が自律で進める project など、project に書かない方がよい場合は、card の `make_fig.py` が run の出力を読むだけにする）。

節ごとに別の agent が作るときは、担当の節だけの確認用 deck で build する（`./hub slides build` は deck 全体の
`out/` を書くので、同じ deck を並べて build すると衝突する）。`slides/_preview-<名前>/` に、本番の `INDEX.md` の頭と
担当の節だけを写した `INDEX.md` と、`cards -> ../<発表日>/cards` の symlink を置き、`./hub slides build slides/_preview-<名前>`
で build して PNG を開く。節の並びは確認用の `INDEX.md` で直してもらい、最後に本番の `INDEX.md` へ写して、確認用 deck は消す。

## 1 枚の作り方

図に語らせる。文で説明すると、聞き手は文と図を往復して読み解くことになる。

- **図が主役。** 解析の図をそのまま、タイトルの下いっぱいに置く。配置は build が決める（横長の図は文が下、
  正方形や縦長は文が右）。多パネルの図は分割しない。
- **図を見せるための枚は `layout = "full"`。** 場の全体像、3D、動画のように図そのものを見てもらう枚は、`[[figures]]`（か card）に
  `layout = "full"` と書く。図が頁の幅いっぱい（左右の余白 20 pt）、題のすぐ下から置かれ、普通の配置より 2〜3 割大きくなる。
  文は図の下の 1 行（`found` だけ）にする。1 行を超えると build が `※` で知らせる。`layout = "bleed"` は題も出さず、頁全体を図にする
  （題に当たることは図の中か、前の枚で言う）。図は `full` なら 9.2 : 4.48、文 1 行を残すなら 9.2 : 4.06 ほどの横長に描くと枠を使い切る。
  指標のプロットや、文で見方を補う枚は普通の配置のままにする。
- **文は主張だけ。** `found` に分かったことを 1 文、必要なら `open` に疑問か次の一手を 1 文。
  `look` には図に書けない見方だけを書く。合わせて 80 字、数値は 2 個までが目安。
- **どれが何かは図の上に書く。** 段、曲線、基準線の名前を文で「上から順に…」と説明しない。
  `marks` の label で図に重ねる。
- **数値は図に載せる。** 主張の根拠になる差は、図の上の矢印と label（「+15 V」）で示す。文に細かい数値を並べない。
- **主張を直接示す図が無ければ、描く。** 分布図から差を読み取らせない。比べたい量だけのプロットを card の中に
  描き（下の「スライド用の図」）、元の図も残す。順番は、元の図 → 主張を示すプロット を基本にする（上の「節の組み立て」）。
- **用語やモデルの説明が要るなら、前に 1 枚置く。** 聞き手が知らないモデル名や条件が図の凡例に出てくるなら、
  その説明の card を結果の前に入れる。使い回せるので `--library` で作る。
- **タイトルは 1 行の短い語句。** 結果が言えるなら結果の形にする（「計算速度に影響なし」）。
  経験や運用の話の枚では、何をしたか・何の表かをそのまま書く（「…させてみた」「付いた指摘の種類」）。標語や対句
  （「A。それでも B」「A ではなく B」）にせず、枚ごとに教訓で締めない。文は起きたことを、発表者の言葉づかいで平らに書く。
- **画像生成 AI で作った絵には印を付ける。** 図の全部でも一部でも、画像生成のモデルが描いたものなら、その `[[figures]]` に
  `ai_image = "道具の名前"` を書く。build が図の右下に「生成AI画像」の印を出す。結果の可視化と見分けが付かなくなるのを防ぐ。
  script で描いた図（計算結果の可視化、手で配置した模式図）には付けない。計算結果でない模式図は、図の中に「模式図」と書く。
- **スライドに出さないもの。** 出どころの path、run id、確認日は `[source]` に書く。build はそれを表示しない。
  project・論文の中の file は、`projects/<name>/…` の link 経由ではなく実体の絶対 path で書く
  （`./hub archive`・`defer`・`move` で link が動くため。`add` が写す `from`・`read` も絶対 path になる）。

描き直す範囲: 主張がある新規の結果は、主張を示す図を描く。おさらいや分布図は、解析の図に label を重ねるのを
基本にする。ただし、英語や細かい文字のままで読みにくいなど、描き直した方がだいぶ良くなるなら描き直してよい。

## card.toml

```toml
section = "dust_charging"        # INDEX.md の節（project 名）
kind = "new"                     # new（新規）| recap（おさらい。「今回行ったこと」に出ない）
title = "45°と60°で必要な付着力が基準を超える"
added = "2026-11-20"

[text]
look = "図の見方のうち、図に書けないことだけ"
found = "分かったこと。**鍵になる語句** は色が付く"
open = "疑問（？で終える）、または次にやること"
limits = "単一 seed など、結果の限界（小さく出る）"

[[figures]]                      # 複数並べると、枚数分のスライドになる
file = "fig.png"                 # PNG・JPEG・SVG
from = "/LARGE1/…/project_dust_charging/analysis/…/fig.png"   # 元の図の実体の path。変わると build が知らせる
sha256 = "…"
label = "電位"                   # タイトルの後ろに付く。title = "…" なら、その枚だけ別のタイトル
layout = "full"                  # 図を頁いっぱいに見せる枚（文は 1 行）。"bleed" は題も出さない。card の先頭に書けば全部の枚に効く
stage = "全体像"                  # 節の中の位置（設定・全体像・測る場所・指標）。ページ番号の左に小さく出る（card の先頭にも書ける）
inset = "_library/conductor_with_terrain/geometry/fig.png"   # 題の右の小さな図（高さ 72 pt）。切り出し元の枚へのリンクになる
inset_at = "top-right"           # inset を図の隅に置く（top-right・bottom-right・top-left・bottom-left）。高さ 110 pt
inset_h = 150                    # inset の高さ（pt）
inset_to = "terrain-overview"    # inset を押したときの行き先（card 名か「card 名#2」）。無ければ同じ file を出している枚
ai_image = "道具の名前"           # 画像生成 AI で作った絵のときだけ。図の右下に「生成AI画像」の印が出る
movie = "growth.webp"            # HTML 版で図の場所に流す動画（webp・gif・mp4・webm）。PDF と PNG には file が出る
loop = false                     # mp4・webm を最後のコマで止める（既定は繰り返し。webp・gif は file 自体の設定）
interactive = "viewer.html"      # movie の代わりに、HTML 版で図の場所に置く触れる図（1 つの HTML）
preload = true                   # 重い触れる図を、前の枚を見ている間に裏で読み込んでおく

[[figures]]                      # build が BEACH の run から作る 3D の図（下の「build が作る図」）
[figures.mesh3d]
runs = ["/LARGE1/…/R20261111-0002--…", "/LARGE1/…/R20261111-0003--…"]
labels = ["天頂角 45°", "天頂角 60°"]

[[figures]]                      # build がコマの画像から作るスライダーの図
[figures.frames]
files = "frames/*.png"

[figures.text]                   # その枚だけの文。無ければ [text] が最初の 1 枚に出る
found = "…"

[[figures.marks]]                # 図への書き込み。位置は図の左上が 0、右下が 1
type = "label"                   # label: x, y, text（size, color, bg = false も可）
x = 0.40                         # rect, ellipse: x, y, w, h    arrow: x1, y1 → x2, y2（先が矢）
y = 0.13
text = "電位"

[[figures]]                      # 図の代わりに表を 1 枚に出す
table = "values.csv"             # 1 行目が見出し。数値の列は右寄せ、1 列目が繰り返すと群の間に罫線が入る
title = "放出分布ごとのシースの値"   # ** で囲んだ cell は色が付く。収まる最大の文字（20〜12 pt）で組まれる

[source]                         # 出どころ。スライドには出ない
board = "board の問い"
read = "/LARGE1/…/project_dust_charging/analysis/…/README.md"
runs = "R20261111-0002 R20261111-0003"
asof = "2026-11-14"
```

表は、条件の一覧や、図の元になった値を見せたいときに使う。解析の README の表から必要な行と列を CSV に写し、
先頭の comment に元の場所を書く。主張そのものは図で示し、表は確かめるための枚として図の後ろに置く。

使い回す card を deck に入れるときは `./hub slides add DECK _library/<project>/<slug>`。
`_library` の card を直すと、作業中の deck すべてに反映される（archive 済みの deck は写しを持つので変わらない）。

## スライド用の図

card の directory に `make_fig.py` と `data.csv` を置き、PNG を同じ場所に出す。

- **data は解析の出力から写す。** 新しい解析はしない。`data.csv` の先頭の comment に、どの file のどの行かを書く。
  解析が要るなら、その project で解析として行い、結果を記録してから載せる。
- **書式は `slidefig` に任せる。** フォント、大きさ、色、軸と格子の濃さを card ごとに書かない。`make_fig.py` の頭は次の形にする
  （matplotlib と numpy だけで動く。見本は `python .hub/runtime/lib/slidestyle/slidefig.py out.png`）。
  ```python
  import sys
  from pathlib import Path
  HERE = Path(__file__).resolve().parent
  hub = next(p for p in HERE.parents if (p / ".hub" / "runtime").is_dir())
  sys.path.insert(0, str(hub / ".hub/runtime/lib/slidestyle"))
  import slidefig as sf

  fig, ax = sf.figure("below")                       # 置かれる枠の形。"beside"・"full"・"bleed"・"inset"・"corner"
  ax.plot(t, y, color=sf.BLUE)
  sf.end_label(ax, t, y, "接合あり")                  # 線の終点に名前（凡例の代わり）。終点が近い線は dy でずらし mark=色 を付ける
  sf.reference(ax, 0.0, "対照")                       # 対照・しきい値・ゼロ：灰色の破線と名前
  sf.label(ax, x0, y0, sf.num(v), dy=8, ha="center")  # 点のそばの数値（符号つき、マイナスは軸と同じ字）
  sf.delta(ax, x, y0, y1, "+2.8 V", color=sf.ACCENT)  # 主張の根拠になる差：矢印と数値
  sf.save(fig, HERE / "fig.png")
  ```
- **大きさ。** `sf.figure(kind)` は、図の 1 inch をスライドの 100 pt として、build が置く枠の形で作る（`below` は 8.8 × 3.5、
  `beside` は 4.2 × 4.2、`full` は 9.2 × 4.48、`bleed` は 9.2 × 5.02。`full`・`bleed` で文を 1 行残すなら `text=1`）。
  文字は軸の名前と値が 20 pt 相当、目盛りが 17 pt 相当で、スライドの本文と同じ大きさになる。別の大きさは `fontsize=sf.pt(15)`。
- **色。** 系列は `sf.BLUE, RED, AMBER, TEAL, PURPLE, GREEN` をこの順に使う（`sf.SERIES`。色覚の違いで隣どうしが紛れない順に選んである）。
  7 本目からは灰色にまとめるか図を分ける。同じ系列には節の中で同じ色を使う。`sf.GRAY` は対照、`sf.ACCENT`（文の `**…**` と同じ橙）は
  その枚で言いたい 1 点だけに使い、系列には使わない。
- **場の図。** 正負のある量は `ax.pcolormesh(x, y, phi, **sf.signed(limit))`（青・淡い灰・赤茶、0 が中立。桁をまたぐなら `linear=`）、
  片側だけの量は `cmap=sf.WARM`（上昇・正）か `sf.COOL`（低下・負）。`sf.field(ax)` で格子を消し、`sf.colorbar(fig, mesh, ax, "V")`、
  パネルの名前は `sf.panel(ax, "電位")`、物体は `sf.BODY` で塗る。計算結果でない図には `sf.schematic(fig)`（「模式図」の字が入る）。
- **見せるのは 1 つの比較。** 軸は 1 つ（二軸にしない）。系列は必要なものだけ。対照は灰色の破線にして直接名前を付ける。
- **直接 label。** 凡例の代わりに、線や点のそばに名前を書く。主張の根拠の点にだけ、差を矢印と数値で書く。
  すべての点に数値を付けない。
- **文字と数値は黒か灰色。** 色は系列の識別だけに使う。格子と軸は薄くする（どちらも `slidefig` の既定）。
- **色の向きを量の意味に合わせる。** 上昇・正の値は暖色（淡い橙から濃い赤茶）、低下・負の値は青で塗る。
  正負の両方があれば発散の尺度にする（上の `sf.signed`）。
- 以前の card の `make_fig.py`（rcParams を頭に並べた形）は動くのでそのままでよい。描き直すときに `slidefig` に替える。
- 実行は、図の library がある Python で、site の規則に従う。描いた図の `[[figures]]` には `from` を書かず、
  `[source]` の `data` に元の file を書く（`from` は写した図が元と同じかを確かめるためのもの）。

## 動画と触れる図（HTML 版）

時間の変化や堆積の進み方のように、コマを並べるより動きで見せた方が伝わる結果は、動画の枚にする。
回したり、時刻や条件を手で動かしたりして見せたいものは、触れる図にする。どちらも PDF には静止画が出る。

- **PDF には静止画、HTML 版には動画。** `[[figures]]` に `file`（静止画）と `movie` を書く。静止画は動画の
  コマの 1 枚（最後のコマなど）にして、縦横比をそろえる（違うと build が `※` で知らせ、HTML では動画の周りに余白が出る）。
  コマを並べた図があれば、それを前の枚に残す。PDF だけ見る人にも変化が伝わる。
- **形式はアニメーション WebP を基本にする。** Pillow だけで作れて、GIF のように 256 色に落ちない。mp4（H.264）と
  webm は ffmpeg が要る。1 本 30 MB を超えると build が知らせる（deck.html は一度に読み込まれる）。
  ```python
  # make_movie.py: 1 コマずつ描いて、WebP と PDF 用の静止画を出す
  frames = []
  for k in range(n):
      fig = draw(k)                                  # matplotlib の Figure。figsize と dpi は全コマ同じ
      buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150); plt.close(fig)
      frames.append(Image.open(buf).convert("RGB"))
  frames[0].save("growth.webp", save_all=True, append_images=frames[1:], duration=500, loop=0, lossless=True)
  frames[-1].save("growth-last.png")
  ```
- **触れる図は 1 つの HTML にする。** `interactive = "x.html"`。script、style、画像は data URI などで中に入れる
  （別の file を読むと build が `※` で知らせる。CDN から読む library は、発表の場でネットにつながっているときだけ動く）。
  HTML 版はこの file を図の枠の大きさで置くので、中身は枠いっぱい（`width: 100%`、`height: 100%`）に描く。
  ページ送りのキーとホイールは、図が使わなければ（`preventDefault` しない、入力欄に focus が無い）deck に戻る。
  Esc か、マウスを図の外に出すと deck の操作に戻る。その枚が表示されるたびに `{deck: "shown"}` の message が届くので、
  3D などはそれで描き直す。書き方の見本を置いている hub では、その場所が hub の `slides/README.md` にある。
- **図への書き込みは動画の上に重なる。** `marks` はどのコマでも正しい場所と名前だけにする。時刻や、動くものの名前は
  動画のコマの中に描く。
- **PNG では静止画しか見えない。** 動画は最初・途中・最後のコマを開いて、文や label と食い違わないか確かめる。
  HTML 版での見え方は、site で使える headless browser があれば撮って確かめる（場所は hub の `slides/README.md`）。
- **発表。** `out/deck.html` をブラウザで開き、F で全画面、→ ← かホイールで送る（数字のあと Enter でその枚へ、
  ↓ か G で節ごとの一覧を開き ↑ か Esc で取り消す、S で左にスライドの一覧（サイドバー）、? で操作の一覧）。
  inset を押すと切り出し元の枚へ飛び、B（か左下に出る「← N 枚目に戻る」）で元の枚に戻る。
  サイドバーの開閉は次に開いたときも残り、URL の `?side=1` / `?side=0` で指定できる。動画はその枚に入ると頭から流れ、K か動画のクリックで止まる（mp4・webm）。
  図と動画は file に埋め込まれるので、deck.html 1 つを持っていけばよい。頁と触れる図は file の中で圧縮してあり、
  表示するときにブラウザが展開する（Chrome・Edge 80、Firefox 113、Safari 16.4 以降）。

## build が作る図

よく使う形は、card にデータを書けば build が HTML 版の図と PDF 用の静止画を作る。HTML を書かずに済む。

- **`[figures.mesh3d]`：BEACH の表面を 3D で回す。** `runs`（run の directory。`work/latest` の
  `mesh_triangles.csv` と `mesh_potential.csv`、`input/beach.toml` を読む）、`labels`、`quantity`
  （`potential` か `charge_density`）、`limit`・`linear`（対称対数の尺度の端と線形の幅。既定は値から決める）、`note`。
  run を並べると、どれを回しても全部が同じ向きに回り、色の尺度も共通になる。周期境界で切れた粒子はつなぎ直し、
  光と太陽風の向きの矢印を入れる。PDF には同じ向きの静止画（build が描く SVG）が出る。読んだ値は card の
  `mesh3d-<n>.json` に残り、run がその後に進むと build が知らせる（読み直すならその file を消す）。前の枚を見ている間に
  裏で読み込まれる（`preload = false` で止める）。
- **`[figures.frames]`：画像をスライダーで切り替える。** 時間のコマなら `files = "frames/*.png"`（自然順）と `labels`、
  `name`（スライダーの名前）、`fps`。パラメータの走査なら `index = "frames.csv"`（`file` の列と、パラメータの列を 1〜2 個）で、
  パラメータごとにスライダーが付く。コマは matplotlib で 1 枚ずつ描けばよい。PDF には `still`（無ければ最初のコマ）が出る。
- これに当てはまらない触れる図だけ、`interactive` に自分で HTML を書く。

HTML 版では、動画や触れる図の枚はまず PDF と同じ静止画を出し、読み込めたら差し替える。一度開いた触れる図は
（8 個まで）読み込んだまま残り、戻ってきたときに描き直さない。

## build の検査と、PNG で見ること

`./hub slides build DECK` は最後に 1 枚ごとの配置、図の面積、文の字数を出す。

- `!!` は直すまで終了 status が 1 になる: 文がどの配置でも収まらない（削るか card を分ける。文字は縮めない）、
  タイトルが空か 1 行に収まらない、card や図が無い、動画・動く図かその静止画が無い、
  「今回行ったこと」が文字を 78% にしても 2 列に収まらない、`layout`・`stage`・`inset_at`・`inset_to`・`現在地` の値が合わない。
- 「今回行ったこと」は、1 列に収まらなければ 2 列にし、それでも収まらなければ文字を 92・85・78% と小さくして、小さくした割合を出す。
  要点の無い節も挙げる。2 枚目も開いて、最後の行まで頁の中にあるかを見る。
- `※` は目安を外れたときの注意: 文が 80 字超、文中の数値が 3 個以上、文のせいで図が小さい、
  `layout = "full"` の文が 1 行を超える、表の字が 12 pt まで小さくなった（行か列を減らすか分ける。表そのものは使ってよい）、
  元の図が写しの後に更新された（図を写し直すか、古い図のまま出す理由を `limits` に書く）、
  動画と静止画の縦横比が違う、動画が大きい。

検査は見た目を見ない。足した枚・直した枚は PNG を開いて、次を 1 つずつ確かめる。

- label や矢印が、曲線・凡例・軸の文字・隣のパネルに重なっていないか。指している場所は合っているか。
- 文と label が、図と食い違っていないか（色、向き、段の順、単位、符号）。図を見ながら 1 語ずつ照合する。
  作った本人には、書いたつもりのものが見えてしまう。
- 図の中の文字が潰れていないか。隅の小さな図は目印として読めるか。図の隅に置いた inset が曲線や label を隠していないか。
- `layout = "full"` の枚で、図の下の文が頁の下端やページ番号に当たっていないか。
- 余白が片側に偏っていないか。

位置合わせは 2〜3 回の往復になる。開いていない枚は、開いていないと報告する。
正式な発表の前に依頼があれば、元の資料を見ていない別の agent に PNG だけを渡して講評を受ける。
講評は「通すのに必要」と「改善案」の 2 つに分けて返してもらう。

## 発表のあと

`./hub slides archive DECK` で `_archive/` へ移す。使っていた `_library` の card は写しが入り、当時の deck を
再現できる。次の deck は `./hub slides new` で空から始め、おさらいは `_library` から足す。
発表した card のうち、次も使う説明（設定、模式図、モデルの説明）は `_library/<project>/` へ移すことを提案する。

`./hub slides status` は、前回の発表以降に確認日が進んだ board の答えのうち、まだ card になっていないものを
project ごとに出す。次の deck の候補として使う。

## この作り方の由来

- 図の大きさ、文の量、図への書き込みは、利用者の過去の進捗スライドと、試作への指摘（2026-11-20）に合わせた。
  一般的なスライドの規則（1 枚に図 1 パネル、枚数の上限、タイトルは必ず文）は採っていない。枚数に上限は無く、
  発表者が飛ばして重みを調整する。
- 2026-12-14 に書式を見直した（12/16 の deck、111 枚で調べた）。「今回行ったこと」は card を足すたびにあふれ、収めるために card を
  まとめていたので、節ごとの 1 行にした。図は頁の 59% が上限だったので、図を見せる枚の `layout` を足した。72 pt の inset は読めない
  ものが多く、隅に置く形とリンクを足した。節の中の位置は左下（節の名前つき）と右下を試し、右下にした（2026-12-15）。`make_fig.py` が毎回同じ書式の設定を写していたので `slidefig` にまとめ、色は色覚の検査を
  通した順に決めた。表は使ってよいものとし、12 pt まで小さくなったときだけ知らせる。
- 既存の slide 作成 skill の調査から採ったもの: 描画した画像を見て直す（作者は期待したものを見てしまう）、
  あふれたら文字を縮めず分ける、見た目の講評には欠陥の名前を渡す、機械的に検査できることは検査に任せる。
