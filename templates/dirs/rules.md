# .hub/rules/（ローカルルール）

hubops が配る skill（`.hub/runtime/skills/`）に、この hub が足す規則を 1 ルール 1 file で置く場所です。`uvx hubops init` が
入れ替えるのは `.hub/runtime/` だけなので、ここは残ります。hub の git に入れます（`.hub/skills/` の写しは作り直せるので外します）。

- 回避（`workaround`）: 公式の skill の足りない所を、直るまでこの hub で補う手順。公式が直ったら退役させる。
- 追加（`addition`）: 公式に入れてほしい規則。
- この hub だけの選択（`local`）: 公式には出さない。

hub 全体にかかる規則は今までどおり hub の `AGENTS.md` に書きます。ここに置くのは、その skill を使うときだけ要るものです。

## 届け方

`./hub relink` が、ルールのある skill の写し `.hub/skills/NAME/` を作り、`.claude/skills/NAME` と `.agents/skills/NAME` を
そこへ向けます。写しの `SKILL.md` は公式の本文の末尾に「この hub のローカルルール」の節を足したもので、frontmatter の直後に
件数と「同じ事柄では公式より優先する」の 1 行が入ります（description は公式のまま）。ルールが無くなると link は公式へ戻ります。
`init`、`./hub rules add`・`retire` も写しを作り直し、`./hub relink --check` と `./hub doctor` は古い写しを知らせます。

## 書式

```markdown
---
target: skill:hub-slides
section: 1 枚の作り方
kind: workaround
state: active
since: 2026-12-18
hubops: 0.19.0
base: 3f9a1c2e
source: 出どころ（記録の見出し、日付、言われたこと）
upstream:
---
# 何をするかを 1 行で

規則を 1〜3 行（何を、どの条件で）と、理由を 1 行。
```

- `target` は `skill:NAME`（hubops が配る skill）だけが届きます。ほかの値は `./hub rules` が「届かない」と示します。
- `section` は上乗せ先の公式の見出し、`base` はその節の hash、`hubops` は書いた・見直した時の版（`add` と `check --seen` が書く）。
- `state` は `active`、`proposed`（公式に出した。`upstream` に issue・PR の URL か入った版）、`retired`。

## 作る・見直す・退役させる

- 作る: `./hub rules add SLUG --target skill:NAME --section 見出し --title "何をするか" --source "出どころ"` で file を作り、
  見出しの下に本文を書いて `./hub relink`。本文の基準は「既定の振る舞いを変えるか、その環境でしか分からないか、実際の失敗から来たか」。
- 誰が作るか: 回避（`workaround`）は agent が作り、報告に 1 行書きます。聞くこと・枠・承認にかかるものは、ユーザーの言葉があるときだけ作ります。
- 見直す: hubops を入れ替えたら `./hub rules check`。上乗せ先の節が変わった・消えた、skill が無くなった、版が上がったルールを並べます。
  公式の新しい本文を読み、まだ要るなら `./hub rules check --seen SLUG`、要らなくなったら退役させます。
- 退役させる: `./hub rules retire SLUG --why "理由"`。file は `retired/` に移り、残ります（`./hub rules --all`）。
- 公式へ出す: 時期は人が決めます。言われたら、`workaround`・`addition` を target ごとにまとめて hubops の issue か PR の下書きにし、
  出したら `state: proposed` と `upstream:` を書きます。
