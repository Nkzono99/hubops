<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Nkzono99/hubops/main/.github/assets/hero-dark.svg">
  <img alt="hubops: 開発・実験・論文・スライドを 1 つの hub で管理する。hub/ の下に codes/（worktree）、projects/（runops）、papers/（paperops）、slides/（typst）が並んでいる。" src="https://raw.githubusercontent.com/Nkzono99/hubops/main/.github/assets/hero-light.svg" width="100%">
</picture>

<p>
  <a href="https://github.com/Nkzono99/hubops/blob/main/pyproject.toml"><img src="https://img.shields.io/badge/python-%E2%89%A53.11-3a6b8c" alt="Python"></a>
  <a href="https://github.com/Nkzono99/hubops/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-5b6670" alt="License"></a>
</p>

hubops は、複数の研究プロジェクトを 1 か所で扱うためのツールです。
`hubops init` で作った作業ディレクトリを **hub** と呼びます。hub で AI エージェントを開くと、
「進行中の計算をまとめて」「論文の図に足りない実験を調べて」といった依頼ができます。

## 実験から論文・スライドまで

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Nkzono99/hubops/main/.github/assets/pipeline-dark.svg">
  <img alt="研究の流れ。01 実験・解析（projects/・runops）→ 図・結論 → 02 論文（papers/・paperops）→ 03 進捗スライド（slides/・typst）の順に進み、論文から実験へ「進捗確認・課題 → 次の実験計画」のフィードバックが戻る。その下に開発の層（codes/・git worktree）があり、実験から開発へ「機能・修正の依頼」、開発から実験へ「新しい版」が行き来する。" src="https://raw.githubusercontent.com/Nkzono99/hubops/main/.github/assets/pipeline-light.svg" width="100%">
</picture>

- **実験・解析（`projects/`）** では、[runops](https://github.com/Nkzono99/runops) のシミュレーションと [obsops](https://github.com/Nkzono99/obsops) の衛星観測データ解析を一覧できます。結果や図は各プロジェクトに記録します。
- **論文（`papers/`）** では、[paperops](https://github.com/Nkzono99/paperops) で管理する原稿と実験結果を照らし合わせ、主張を裏付けるために必要な実験を計画します。
- **進捗スライド（`slides/`）** では、図や表に説明を添えたカードを発表ごとにまとめます。Typst で PDF と HTML を作り、HTML には動画や操作できる図も載せられます。
- **開発（`codes/`）** では、シミュレータやライブラリの変更ごとに Git の worktree を作ってテストします。どの版を計算に使うかは、プロジェクトごとに決めます。

## はじめる

```bash
uvx hubops init ~/work/hub
cd ~/work/hub
codex  # Claude Code なら claude
```

Linux で Git と [uv](https://docs.astral.sh/uv/getting-started/installation/) を用意し、使うエージェントをセットアップしておきます。
`init` のパスを省略すると、現在のディレクトリに hub を作ります。手順は `AGENTS.md` と、Claude Code 用の `CLAUDE.md` に入ります。
定期実行の agent（hub auto）で job を出すなら、計算機の場所を `--site NAME` で選べます（いまは `kudpc` と `grand`。`templates/sites/` にあります）。
runops や obsops のインストールは、プロジェクトを追加するときにエージェントに任せられます。

開発中の main を使う場合は、最初の行を `uvx --from git+https://github.com/Nkzono99/hubops hubops init ~/work/hub` に替えます。

## 頼めること

| やりたいこと | 頼み方の例 |
|---|---|
| 既存 project をつなぐ | `/data/project_crater` の計算を、この hub から扱えるようにして |
| 全体の様子を見る | いま動いている計算の進捗と、完了後に未整理の run をまとめて教えて |
| 論文から次の一手を考える | `papers/sheath` の進捗と課題を確認して、次に必要な実験計画を立てて |
| 結果をまとめて比較する | 平坦面とクレーターの結果を比べて、比較図と解析レポートにまとめて |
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
├── projects/              各 runops project・obsops project への symlink（例: projects/crater/）。
│                          増えたらグループに分けられる（例: projects/terrain/crater/、./hub move）
├── papers/                各 paperops 論文への symlink（例: papers/sheath/）
├── codes/                 hub から開発する repository の作業場。中の symlink の先が
│                          エージェントの作業 directory に入る（./hub relink）
├── archive/, deferred/    一覧から外した project・論文の symlink（./hub archive / defer）
├── slides/                進捗スライドの deck・card・archive
├── docs/                  その hub に固有の環境の事実と手順（中身は各自が決める。AGENTS.md の表から読む）
└── .hub/                  hubops のコード・Python path・状態
```

`hubops init` は作業用のディレクトリを作り、それぞれに使い方をまとめた `README.md` を置きます。

プロジェクトと論文は、`projects/` と `papers/` の中にシンボリックリンクで登録します。
実験データや原稿は元の場所に残り、各ディレクトリを直接開いて作業できます。
hubops のコードは `.hub/runtime/` に保存されるため、`uvx` のキャッシュを削除しても `./hub` は動きます。

## 変更と fork

作者の研究基盤として開発しているため、Pull Request は受け付けていません。変えたいところがあれば fork して、自由に直して使ってください（Apache-2.0）。不具合の報告は issue で受け付けます。

---

[コマンド・運用リファレンス](https://github.com/Nkzono99/hubops/blob/main/docs/reference.md) ·
[研究モード](https://github.com/Nkzono99/hubops/blob/main/docs/research-mode.md) ·
[進捗スライド skill](https://github.com/Nkzono99/hubops/blob/main/skills/hub-slides/SKILL.md) ·
[開発・テスト](https://github.com/Nkzono99/hubops/blob/main/docs/development.md) ·
[Apache-2.0](https://github.com/Nkzono99/hubops/blob/main/LICENSE)
