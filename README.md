<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Nkzono99/hubops/main/.github/assets/hero-dark.svg">
  <img alt="hubops: 開発・実験・論文・スライドを、1 つの入口からラインで回す。hub/ の下に codes/（worktree）、projects/（runops）、papers/（paperops）、slides/（typst）と board.html が並んでいる。" src="https://raw.githubusercontent.com/Nkzono99/hubops/main/.github/assets/hero-light.svg" width="100%">
</picture>

<p>
  <a href="https://github.com/Nkzono99/hubops/blob/main/pyproject.toml"><img src="https://img.shields.io/badge/python-%E2%89%A53.11-3a6b8c" alt="Python"></a>
  <a href="https://github.com/Nkzono99/hubops/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-5b6670" alt="License"></a>
</p>

hubops は、[runops](https://github.com/Nkzono99/runops) や [paperops](https://github.com/Nkzono99/paperops) を個別に直接操作せず、
1 つの directory から AI エージェントと一緒に研究全体を回すための入口です。人が打つコマンドは最初の
`hubops init` だけで、実験・論文・進捗スライドと、そこで使う simulator の開発を、工場のラインのようにつなげて進められます。
`hubops init` で作った directory を hub と呼びます（hubops は道具、hub はそれで作った作業場所）。

## 実験から論文・スライドまで

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Nkzono99/hubops/main/.github/assets/pipeline-dark.svg">
  <img alt="1 つの hub から自然文で、01 実験・解析（projects/・runops）→ board.html → 02 論文（papers/・paperops）→ 03 進捗スライド（slides/・typst）が流れ、論文から実験へ「進捗確認・課題 → 次の実験計画」のフィードバックが戻る。その下に開発の層（codes/・git worktree）があり、実験から開発へ「機能・修正の依頼」、開発から実験へ「新しい版」が行き来する。" src="https://raw.githubusercontent.com/Nkzono99/hubops/main/.github/assets/pipeline-light.svg" width="100%">
</picture>

- **実験・解析（`projects/`）**: 複数 project の計算と解析を横断して把握し、分かった結論・図・残っている問いを `board.html` に集約します。simulation の [runops](https://github.com/Nkzono99/runops) project と、衛星観測データ解析の [obsops](https://github.com/Nkzono99/obsops) project を並べて扱えます。
- **論文（`papers/`）**: 執筆や図表管理だけでなく、論文の構成と執筆状況から進捗・課題・不足している根拠を見つけて、次の実験計画へ戻します。
- **進捗スライド（`slides/`）**: `board.html` や論文の結果を 1 枚ずつの card にして Typst で PDF と、動画や触れる図を動かせる 1 file の HTML 版にします（PDF には同じ場所に静止画）。発表後は archive し、次回は差分だけで作れます。
- **開発（`codes/`）**: 実験に使う simulator・ライブラリ・道具の repository を、hub を開いたまま開発します。変更ごとに worktree を切って実装とテストを進め、できた版を project の側で採用します（継続中の系列は版を固定してから）。`./hub relink` が repository と worktree の置き場をエージェントの作業 directory に入れます。どこまで確認なしで進めるかなどの規則は、hub の `AGENTS.md` に書きます。

## はじめる

```bash
uvx hubops init ~/work/hub
cd ~/work/hub
codex  # Claude Code なら claude
```

PyPI の release ではなく main の最新を使うときは `uvx --from git+https://github.com/Nkzono99/hubops hubops init ~/work/hub`。

Linux 上で Git と [uv](https://docs.astral.sh/uv/getting-started/installation/) があれば動きます。
`init` の path を省略すると現在の directory に作ります。repository の clone や `runops` の事前
インストールは不要で、`AGENTS.md`（Claude Code 向けに `CLAUDE.md`）に手順が入り、必要な準備も
エージェントが行います。hubops の更新も「hub を最新版にして」と頼めば、規則や記録を残したまま
更新されます。

## 頼めること

| やりたいこと | 頼み方の例 |
|---|---|
| 既存 project をつなぐ | `/data/project_crater` の計算を、この hub から扱えるようにして |
| 全体の様子を見る | いま動いている計算の進捗と、完了後に未整理の run をまとめて教えて |
| 論文から次の一手を考える | `papers/sheath` の進捗と課題を確認して、次に必要な実験計画を立てて |
| 結果をまとめて比較する | 平坦面とクレーターの結果を比べて、図と `board.html` にまとめて |
| 進捗スライドを作る | クレーターの比較結果を次回の進捗スライドに追加して、PDF にして |
| 新しく計算を始める | 月面のダスト帯電を調べたい。既存 project で扱えるか見て、必要なら作って |
| simulator を hub から開発する | `~/src/mysim` を `codes/` に加えて。出力の間引きを足して、worktree でテストまで進めて |
| 更新する | hubops と各 project の runops を最新にして |
| 完了した計算の解析と追加計算を任せる | `projects/crater` を hub auto の対象にして（以後は `./hub auto start` で定期実行） |
| 研究を agent に進めさせる | `projects/small_body` を研究モードにして。charter の下書きと週の計算資源の枠も作って |
| 一覧から外す | 試しに作った `projects/trial_x` は後回しにして。投稿した `papers/sheath` は archive して |
| project をまとめる | ダスト系の project を `projects/dust/` にまとめて。観測の project は `obs` グループに入れて |

対象や目的が不足するときはエージェントが確認し、計算の投入は各 project の規則に従います。
裏で動く `./hub` コマンドの詳細は [コマンド・運用リファレンス](https://github.com/Nkzono99/hubops/blob/main/docs/reference.md) にあります。
hub auto の研究モード（指定した project で、人の書いた charter と計算資源の枠の中で agent が次の計算まで決める。人も同じ project で
run と解析を足せる）の始め方は [研究モード](https://github.com/Nkzono99/hubops/blob/main/docs/research-mode.md) にあります。

## hub の中身

```text
hub/
├── AGENTS.md, CLAUDE.md   エージェントの入口。project 一覧と作業の規則
├── hub                    エージェントが使う ./hub
├── board.html             全 project の「分かっていること / 残る問い」（sync で更新）
├── projects/              各 runops project・obsops project への symlink（例: projects/crater/）。
│                          増えたらグループに分けられる（例: projects/terrain/crater/、./hub move）
├── papers/                各 paperops 論文への symlink（例: papers/sheath/）
├── codes/                 hub から開発する repository の作業場。中の symlink の先が
│                          エージェントの作業 directory に入る（./hub relink）
├── archive/, deferred/    一覧から外した project・論文の symlink（./hub archive / defer）
├── slides/                進捗スライドの deck・card・archive
└── .hub/                  hubops のコード・Python path・状態
```

`hubops init` はこれらの directory を空のまま作り、それぞれに使い方を数行書いた `README.md` を置きます。

一覧・規則・`board.html`・`slides/` は hub に置き、run や解析・論文の実体は各 directory に
残します。`projects/` と `papers/` は symlink なので、それぞれを直接開いて単独で使うことも
そのままできます。hubops のコードは `.hub/runtime/` に保存するため、`uvx` のキャッシュを削除
しても `./hub` は動きます。

## 変更と fork

作者の研究基盤として開発しているため、Pull Request は受け付けていません。変えたいところがあれば fork して、自由に直して使ってください（Apache-2.0）。不具合の報告は issue で受け付けます。

---

[コマンド・運用リファレンス](https://github.com/Nkzono99/hubops/blob/main/docs/reference.md) ·
[研究モード](https://github.com/Nkzono99/hubops/blob/main/docs/research-mode.md) ·
[進捗スライド skill](https://github.com/Nkzono99/hubops/blob/main/skills/hub-slides/SKILL.md) ·
[開発・テスト](https://github.com/Nkzono99/hubops/blob/main/docs/development.md) ·
[Apache-2.0](https://github.com/Nkzono99/hubops/blob/main/LICENSE)
