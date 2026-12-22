# コマンドと運用のリファレンス

普段の依頼ではエージェントが `./hub` を実行するため、人がコマンドを覚える必要はありません。
run の作成・投入・中止など状態を変える `runo` コマンドは、対象 project に `cd` して実行します。
`projects/` には runops project（`runops.toml`、`runo`）と obsops project（衛星観測データ解析、`obsops.toml`、`obso`）を
並べられます。`./hub` は project ごとに `runo` か `obso` を選んで呼びます。
project が増えたら `projects/` の下をグループに分けられます（下の「グループ」）。

## `./hub` コマンド一覧

| command | 用途 |
|---|---|
| `./hub attach NAME PATH SIM... [--group G] --desc TEXT` | 既存の runops project か obsops project を `projects/`（`--group` なら `projects/G/`）に加える（obsops では SIM を省ける） |
| `./hub codes [list]` | hub から開発する repository（`codes/`）の checkout・branch・worktree を一覧する（下の「開発する repository」） |
| `./hub codes add NAME [PATH] [--group G] [--worktrees DIR] [--clone URL] [--fork [URL] [--follow R]] --desc TEXT` | checkout を `codes/NAME` に加える（link `main`・`worktrees`、`working/`、`AGENTS.md`・`LOG.md` を作って relink） |
| `./hub codes worktree NAME TOPIC [--branch B] [--base REF]` | 変更 1 つ分の worktree を `worktrees/TOPIC` に切り、`working/TOPIC/` を作る |
| `./hub codes fork NAME [--owner O] [--url URL] [--follow R] [--apply]` | checkout を fork の形にする（自分の写しの origin へ push し、元の upstream を追う。`--follow origin` なら写しを追う。下の「fork」）。`--apply` なしでは何をするかを示すだけ |
| `./hub codes follow NAME origin\|upstream` | fork が追う先を決める（checkout の git config の `hubops.follow`。すぐ設定して `LOG.md` に書く）。origin は写しで開発して元へ時々 PR で返す形、upstream は既定 |
| `./hub codes remove NAME` | link だけを消して relink する（checkout、worktree、記録は残る） |
| `./hub codes tidy [NAME [TOPIC]] [--apply [--elsewhere]] [--days N] [--no-fetch]` | 消してよい worktree（merge 済み、変更なし、何も使っていない、N 日（既定 14）触られていない）と、origin に遅れた `main` を示し、`--apply` で worktree と branch を消し、`main` を fast-forward して `LOG.md` に書く。TOPIC はその worktree だけを日数を見ずに扱う（merge した直後に消す） |
| `./hub codes hold NAME --why TEXT` / `unhold NAME` | tidy が `main` を進めないようにする（理由を `codes/NAME/main.hold` に置き、`LOG.md` に書く）/ 外す |
| `./hub new NAME SIM... [--group G] --desc TEXT` | `../project_NAME` に新しい project を作って加える（SIM が `obsops` なら `obso init`） |
| `./hub move NAME GROUP` | project の link をグループ `projects/GROUP/` へ移す（`.` で `projects/` の直下へ戻す） |
| `./hub detach NAME` | hub から外す（symlink と表の行だけを消す。実体は残る） |
| `./hub defer TARGET [--why TEXT] [--until DATE]` | project か論文を「後回し」として `deferred/` へ移す（下の「外す・戻す」） |
| `./hub archive TARGET [--why TEXT]` | 完了・停止した project か論文を `archive/` へ移す |
| `./hub restore TARGET` / `./hub shelf` | 外したものを戻す / 外したものを一覧する |
| `./hub help` | command の一覧を表示する（agent が使う一覧。hub の `AGENTS.md` には毎回使うものだけを書きます） |
| `./hub sync` / `list [--json]` / `context` / `doctor` / `update` | 全 project で同じ `runo`（obsops project では `obso`）を実行する（`update` は runops project だけ。`list`・`context` の最後に、論文ごとの区分・題目・source を `paper.toml` から表示。`doctor` の最後に、skill link と hub 節の検査、下の「毎回読み込まれる指示の量」、雛形の変更の 1 行） |
| `./hub status [--peek]` | 全 project の件数と active run、前回の確認以降に状態が変わった run、完了後に記録が無い run |
| `./hub findings [TARGET...] [--since DATE]` / `show` / `questions` / `add` / `confirm` / `withdraw` / `check` / `schema` | project と論文が得た答えを 1 件 1 行で引く・書く（下の「結果の記録」） |
| `./hub slides [status\|new\|add\|build\|archive]` | 進捗スライドを `slides/` で管理し、Typst で PDF と 1 枚ごとの PNG、動画や触れる図を動かせる HTML 版にする |
| `./hub logs [DIR [--apply]]` | hub・各 project・論文のジョブログを場所別に数え、`--apply` で `logs/` に集める |
| `./hub relink [--check] [-v]` | hub 自身の skill の link と、project・論文の実体 directory に対する Claude Code 設定を揃え、各 project の `AGENTS.md` の hub 節を hub の写しから書き直す（下の「`./hub relink` と旧形式の互換」） |
| `./hub templates [--seen]` | hub が持つ写し（`AGENTS.md`、member section、各置き場の README、`auto/config.toml`、`.gitignore`）の元の雛形のうち、写しを作った・見直した後に変わったものを、見出しと規則の単位で示す（下の「雛形が変わったとき」） |
| `./hub rules [list] [--all]` / `add` / `check [--seen]` / `retire` | hubops が配る skill への、その hub のローカルルール（`.hub/rules/`）を一覧する・作る・上乗せ先の変化と照合する・退役させる（下の「ローカルルール」） |
| `./hub sessions` | この node で各 project に開いている tmux・claude・codex |
| `./hub term NAME` | project の tmux session に入る |
| `./hub auto [status\|start\|pause\|resume\|stop\|tick\|enable\|...]` | 定期実行の agent（下の「定期実行の agent」）。`./hub auto help` で command 一覧 |

## 毎回読み込まれる指示の量（`./hub doctor`）

`./hub doctor` は最後に、hub・各 project・各論文の指示と skill の説明のサイズを表示します。
この集計だけを JSON で得るには、`uvx` で初期化した hub の直下で
`python3 .hub/runtime/lib/hubcmd.py instructions --json` を実行します（Python 3.11 以上）。次は表示の例です。

```text
place                          AGENTS kB  hub sect. kB  skills  descr. kB  every session kB
hub                                 11.0                      1        0.4              11.4
projects/dust/dust_charging          6.9           1.6      18        3.1              10.0
papers/dust_release                 12.5                      6        2.4              14.9
hub AGENTS.md by section: 作業の進め方 4.5, 自動運用（hub auto） 2.7, 論文 2.5, (top) 1.0
```

- `AGENTS kB` は指示の file（`CLAUDE.md` とその `@file` の取り込み先。無ければ `AGENTS.md`）、`descr. kB` は
  `.claude/skills`（無ければ `.agents/skills`）の skill の名前と説明の合計です。`SKILL.md` の本文は skill を使うときだけ
  読まれるので数えません。
- `hub sect. kB` は、project の `AGENTS.md` のうち `## runops hub` の節（`./hub relink` が hub の写しから書き、`./hub auto enable` が注記を足す部分）です。
- hub の session が project や論文の file を読むと、その directory の指示も読み込まれることがあり、そのときは行の和になります。

何を書いて何を書かないかの基準は [development.md](development.md) の「指示に何を書くか」にあります。

## グループ（`./hub move`、`--group`）

project が増えたら、`projects/` の下を分野や種類ごとのグループに分けられます。グループは `projects/` の下の
ふつうの directory で、中に project の symlink を置きます（`projects/dust/dust_charging`、`projects/obs/orbit_survey`）。
グループの中にグループを作ることもできます（`projects/obs/moon/NAME`、`--group obs/moon`）。

```text
projects/
├── dust/
│   ├── dust_charging -> ../../../project_dust_charging
│   └── grain_packing -> ../../../project_grain_packing
├── terrain/
│   └── crater -> ../../../project_crater
├── obs/
│   └── orbit_survey -> ../../../orbit_survey
└── trial_x -> ../../project_trial_x        グループに入れなくてもよい
```

- **project は名前だけで呼びます。** グループは link を並べ替えるだけで、`./hub term NAME`、`auto/config.toml` の
  `[projects.NAME]`、hub auto の `PROJECT/RUN`、`./hub sessions` などは名前（`dust_charging`）で指します。
  そのため名前は hub 全体で 1 つにします（`new`・`attach` は別のグループにある同じ名前も断り、`./hub relink`・`doctor` は重なりを警告します）。
- **入れる・移す**: `./hub new NAME SIM... --group dust --desc ...`、`./hub attach NAME PATH SIM... --group obs --desc ...`、
  既にある project は `./hub move NAME dust`（`./hub move NAME .` で直下へ戻す）。グループの directory は必要なときに作られ、
  最後の project が出ていくと消えます。グループの名前は lower_snake_case にし、project の link をグループにはできません。
- **一緒に変わるもの**: `move` は hub の `AGENTS.md` の表の行を `projects/dust/NAME/` に書き換え、同じグループの行の
  後ろへ動かします（グループの最初の 1 件は元の位置のまま）。`slides/` の card と表に link 経由で書かれた path
  （`projects/NAME/…`）は、外すときと同じく実体の絶対 path に書き換えます。`.claude/settings.json` の作業 directory は
  実体の path なので変わりません。
- `./hub list`・`./hub sync`・`./hub status` の見出しには `===== dust/dust_charging` のようにグループ名も表示されます。
- **外す・戻す**: `./hub defer` と `archive` は、グループの中の project も `deferred/projects/NAME` のように平らに置き、
  グループを `.hub/shelf.toml` に残します。`restore` は元のグループへ戻します（外している間に `./hub move NAME G` で戻し先を変えられます）。
- hub の file から project の中を指すときは、実体の絶対 path で書きます。`projects/NAME/…` と書いた path は
  グループへ移すと届かなくなります（slides は上のとおり書き換えますが、`AGENTS.md` の本文や `docs/` は書き換えません）。

## 外す・戻す（`./hub defer` / `archive` / `restore` / `shelf`）

試しに作った project や一旦終えた論文を、消さずに一覧から外します。`defer` は「後回し」（また戻る）、`archive` は「完了・停止」です。TARGET は `NAME`・`projects/NAME`・`projects/GROUP/NAME`・`papers/NAME` で、project と論文に同じ名前があるときは前に付けて区別します。グループの中の project も平らに置き、`restore` で元のグループへ戻します。

```text
projects/NAME, projects/GROUP/NAME, papers/NAME   使っているもの
deferred/projects/NAME, deferred/papers/NAME   後回し（./hub defer）
archive/projects/NAME, archive/papers/NAME     完了・停止（./hub archive）
```

- 動くのは symlink だけで、実体の directory はそのままです。`projects/` と `papers/` には使っているものだけが残ります。実体のパスは Claude Code の `permissions.additionalDirectories` にも残ります。
- 外したものは `./hub list`・`context`・`sync`・`doctor`・`update`・`status`・`sessions`・`logs` に出ず、skill の version の見比べにも数えません。hub auto もその project では tick も投入もしません（`auto/config.toml` は残すので、戻せば再開します）。
- hub の `AGENTS.md` の表の行は `.hub/shelf.toml` に移り、`restore` で表の末尾に戻ります。`./hub status` と `./hub list` の最後に `shelf: deferred 1 (trial_x until 12-01), archived 2 — ./hub shelf` のような 1 行が出ます。`--until` の日を過ぎた後回しには `due` が付きます。
- `slides/` の card と表に `projects/NAME/…` と link 経由で書かれた path は、外すときに実体の絶対 path へ書き換えます（`out/`・`logs/` は作り直されるので触りません）。`./hub slides add` が書く `from`・`read` は、はじめから実体の path です。hub の file から project・論文の中を指すときは、手で書くときも実体の path にします。
- 待ち・実行中の job がある project は、status から消えるので `--force` なしでは外せません。外した project を `./hub detach` すると symlink と shelf の記録が消えます。

## 論文の区分（投稿・進捗）

`papers/` の論文（paperops project）は、論文の `paper.toml` の `[paper] track` で 2 つに分けます。hub の `AGENTS.md` の
論文の表には、「内容」の先頭に「区分: 投稿。」のように写します（表の見出しは `./hub archive` などが探すので変えません）。

| 区分 | `track` | 主張・発見・本文の変更 | 結果が予想に答えたとき | 定常性・収束などの上乗せの確認 |
|---|---|---|---|---|
| 投稿 | `submission` | 推奨案を添えて著者に見せ、答えを待つ | 答え合わせを提案し、原稿は依頼を受けてから直す | 省かない |
| 進捗 | `progress` | 推奨案を反映し、論文の `LOG.md` に変えたこと・理由・採らなかった案を残して報告する | 判定から原稿の更新まで進める | BRIEF の「これから要る計算」に「投稿前」として積む |

進捗の論文でも、BRIEF が `approved` なら主張・発見・載せないものの変更には事前に著者の確認が必要です。
投稿すると決めたら `submission` に替え、積んだ確認を著者に見せます。simulation の投入、push、release は、どちらの区分でも
事前に確認します。論文の中での規則は paperops（`track` を扱う版）の管理区間と `pops context` が示します。

## `./hub status` の 2 つの表示

- **前回の確認以降に状態が変わった run**: 状態は実行のたびに `.hub/status_seen.json` に残ります。`--peek` は残さないため、エージェントが作業の途中で状態を見ても、人への報告の差分が消えません。
- **完了後に記録が無い run**: 完了した日以降の `LOG.md` の項目、`notes/*.md`、解析 topic の `.md`・`.csv`・`.json`、`runo note` のどこにも run id が出てこない run を数えます。見出しに「進捗確認」を含む LOG の項目は記録に数えません。run id がファイルに載っているかだけを見る粗い目安で、結論が書かれたことまでは確かめません。

## 結果の記録（`./hub findings`）

agent が、`LOG.md` や解析の README を読み直さずに「何が分かっているか」「ある日から何が変わったか」を引くための記録です。
人が直接読むことは想定していません。人が読むもの（報告、スライド、メール）は、agent がここから引いて作ります。

- **1 件は、問い 1 つへの答え 1 つ**です。`<project>/findings/YYYY-MM/<id>.json`（論文だけで出した結果は `papers/NAME` の中）に、
  1 行の JSON で入ります。答えが新しく出た・変わったときだけ書き、判断の理由、採らなかった案、失敗は `LOG.md` に残します。
- **書いた記録は直しません。** 新しい記録が古い記録を `supersedes` で名指しし、置き換えられても取り下げられてもいないものが「いまの答え」です。
  同じ問いに答えがあるときは、それぞれを `supersedes`（置き換える）か `keeps`（両立する）に入れるまで `add` が受け付けません。
- **`add` が確かめること**: run id と file が実在するか、問いが既にあるものか（新しい問いは `text` に 1 文で書く）、`claim`・`limits` があるか、
  「前回」「上記」のように記録の外を指す語が無いか。断るときは直し方を返し、何も書きません。書式は `./hub findings schema`。
  研究モードの `research/RESULTS.md`・`PLAN.md` は毎回書き直されるので、出典にできません。

| command | 出るもの |
|---|---|
| `./hub findings [TARGET...]` | いまの答えを 1 件 1 行で。TARGET は project の `NAME` か `papers/NAME`（無ければ全部） |
| `… --since 2026-12-16` | その日から答えが変わった問いと、その前（`was`）と後（`now`） |
| `… --question Q`・`--paper P`・`--find 語...` | 絞り込み。`--find` は全部の欄を見る（run id でもよい） |
| `… --all`・`--json` | 置き換えられたものも・記録の全文を 1 行 1 件で（量の上限なし） |
| `./hub findings show ID...` | 記録の全文、置き換えた記録、古いかもしれない理由 |
| `./hub findings confirm ID --note TEXT` / `withdraw ID --note TEXT` | 後の run や出典の変化を見て答えは変わらない / もう成り立たず、代わりも無い |
| `./hub findings check [TARGET...]` | 壊れた記録（あれば終了 code 1）、見直しの要る答え、どの記録にも出てこない完了 run |

一覧は 6,000 バイト（`--max-bytes`）で止まり、出さなかった件数を project ごとに示します。project どうしは順番に 1 件ずつ出るので、
答えの多い project がほかを押し出しません。

答えの後ろの印は、書いた後か最後に `confirm` した後に起きたことです。どれも「見直す」という合図で、誤りという判定ではありません。

| 印 | 意味 |
|---|---|
| `!newer-run:N` | 引いた run と同じ組（同じ directory）の run が N 本、後から完了し、後の記録のどれにも出てこない |
| `!source-changed` | 出典の file の中身が変わった（LOG や解析 README などの `.md` は、末尾への追記だけなら付かない） |
| `!source-missing` | 出典の file が無い |

## 進捗スライド（`./hub slides`）

`build` と `status` に出る `out/deck_YYYYMMDD_hhhhh.pdf` と `.html` をダウンロードに使います。
日付は発表日、末尾は静止画と動画を含む HTML の SHA-256 の先頭 5 桁で、両形式で共通です。
`out/` に残るのは最新版だけで（build し直すと前の版は消えます）、`deck.pdf` と `deck.html` はそれを指します。ファイル名は `check.json` の `files` からも読めます。
1 枚ごとの PNG は `out/png/`、確認用のスクリーンショットや作業用のファイルは `out/tmp/` に置きます。

結果ごとに `card.toml` と図または CSV 表をまとめた card を作り、`INDEX.md` の該当する節に追加します。
`./hub slides build DECK` は Typst を使い、同じ内容を PDF・PNG・単一の HTML ファイルに出力します。

- PNG・JPEG・SVG の図を使えます。HTML では `movie` で動画を、`interactive` で操作できる図を表示できます。
  PDF と PNG には `file` で指定した静止画が入ります。画像生成 AI で作った図には `ai_image` で印を付けられます。
- BEACH の表面を回転できる 3D 図（`[figures.mesh3d]`）と、画像をスライダーで切り替える図（`[figures.frames]`）は、
  データの場所を指定すると build が生成します。動画や操作できる図の指定は 1 枚につき 1 種類です。
- HTML 版ではホイールでページを送り、↓ または G で節ごとの一覧、S でサイドバーを開けます。
- 2 枚目の「今回行ったこと」には新しい card がある節の `- 要点: …` を 1 行ずつ表示します。
  card の題を並べる場合は `INDEX.md` の先頭に `- 今回行ったこと: card` と書きます。
- 図を大きく見せるには `layout = "full"`、題も省くには `"bleed"` を指定します。`inset` で測定箇所を示す小さな図を置き、
  `inset_at` で位置を指定できます。`stage = "全体像"` などを指定すると節の中の位置がページ番号の左に出ます。
  デッキ全体で隠すには `INDEX.md` の先頭に `- 現在地: なし` と書きます。
- matplotlib で作図するときは [slidefig.py](../lib/slidestyle/slidefig.py) を使うと図の大きさ、文字、色をそろえられます。
- 発表後は `./hub slides archive DECK` で保存し、次の発表分は新しいデッキにまとめます。

- 書式: [lib/hubops/slides.py](../lib/hubops/slides.py) の冒頭
- 作り方: [skills/hub-slides/SKILL.md](../skills/hub-slides/SKILL.md)

## 開発する repository（`./hub codes`）

`codes/NAME`（グループに分けるなら `codes/GROUP/NAME`）は hub の directory で、次のものを持ちます。`./hub codes add` がすべてを作り、
加えた code にもう一度 `add` すると欠けているものだけを作ります。

| 名前 | 中身 |
|---|---|
| `main` | checkout への link。checkout は追う先（origin。fork では upstream か、`follow` で決めた origin）の既定 branch を追い（`./hub codes tidy --apply` が fast-forward する）、そこでは作業せず、project からも指さない |
| `worktrees` | worktree の置き場への link（checkout の外）。`--worktrees` が無ければ、既に加えた code の置き場と同じ親の下の `NAME`（初めての code なら checkout の隣の `worktrees/NAME`） |
| `working/` | 検証と build の出力（topic ごとの directory）。relink は中を見ない |
| `AGENTS.md` | その code の規則（使う project、触ってはいけないもの、採用の仕方）。`add` は `--desc` と repository の `AGENTS.md` の有無から雛形を書き、agent が書き足す |
| `LOG.md` | 依頼・変更・採用の記録。`add`・`worktree`・`remove` が 1 項目ずつ足す |

- `--clone URL` は PATH（既定は hub の隣の `NAME`）に clone してから加えます。
- `./hub codes worktree NAME TOPIC` は origin を fetch し、`worktrees/TOPIC` に新しい branch（既定は TOPIC）を `--base`（既定は追う先の
  既定 branch）から切ります。新しい branch に upstream は設定しません。同じ名前の branch が既にあれば、
  それを checkout します。`working/TOPIC/` も作ります。
- project が build する simulator の source は、その code の worktree を指します。release の版は動かさない固定の worktree
  （`./hub codes worktree NAME v1.2.0 --branch pin/v1.2.0 --base v1.2.0`）、改造と実験は topic の worktree です。`main` は進むので、
  指すと系列の次の build と継続が黙って新しい版になります。
- fork: 他人の repository（研究室で共有する simulator など）は、fork にして使えます。checkout に `upstream` という remote があれば
  fork とみなします。origin が自分の写し、upstream が元です。
  - `./hub codes fork NAME --apply` が fork の形にします。
    - origin を GitHub で fork します（`gh repo fork`。既定の branch だけを写す。private の repository の fork は private）。
    - origin を upstream に改名し、写しを origin として足します。
    - `remote.pushDefault = origin` にします。どの worktree からも `git push` は写しへ行きます（origin を追っていた branch も同じ）。
    - gh の既定の repository を写しにします。`gh pr create` は写しに出ます。
  - 引数:
    - `--url` は既にある写し（GitHub の外でもよい）を使い、何も作りません。
    - `--owner` は写しを作る account か organization です（既定は gh の user）。
    - `add --fork [URL]` は、加えた後に同じことをします。
  - fork での動き（既定は upstream を追う）:
    - `worktree` は upstream の既定 branch から切ります。
    - `tidy` は両方を fetch し、どちらかの既定 branch に入った branch を merge 済みとみなし、`main` は upstream に追わせます。
    - `./hub codes` の一覧と `worktree` は、push の先と追う先を示します。
  - 元への PR は依頼されたときだけ出します: `gh pr create --repo OWNER/REPO --head ME:BRANCH`（`worktree` がこの形を示します）。
  - 写しを追う（写しで開発し、元へは時々返す）: `./hub codes follow NAME origin`（作るときは `fork --follow origin`、
    `add --fork --follow origin`）が checkout の git config に `hubops.follow = origin` を置きます。戻すのは `follow NAME upstream`。
    - `worktree` は origin の既定 branch から切り、作業はそこへ merge します（PR は写しに出す。gh の既定の repository は写し）。
      `tidy` は `main` を origin の既定 branch へ進め、merge 済みの判定は両方の既定 branch のままです。
    - 元への PR（変更を返す）は依頼されたときだけ: `gh pr create --repo OWNER/REPO --head ME:main`（写しの main ごと）か、
      1 つの変更だけなら `--base upstream/main` で切った branch から。`worktree` は、切った branch が元に無い commit を含むときそう示します。
  - `./hub codes` の一覧は、fork では最後の fetch での origin の既定 branch と upstream の既定 branch の差を示します。遅れているだけなら
    追いつく command（`git -C CHECKOUT push origin upstream/main:main`、GitHub なら `gh repo sync ME/REPO`）を、先に進んでいれば
    元へ返していない変更があることを示します。同期はしません。
- `./hub codes tidy` は各 checkout で origin を同時に fetch し（1 つ 60 秒まで。`--no-fetch` で省く）、worktree ごとに remove・decide・keep・prune を示します。remove は、commit が origin の既定
  branch に入っていて、変更（追跡していない file を含む。ignore されたものは除く）が無く、何も使っておらず、`--days`（既定 14）日の
  あいだ commit も index の変更も無いものです。使っているとみなすのは、member の `runops.toml`・`obsops.toml`・case の file が名指しする
  （値でも注釈でも）、member・論文・hub の script（下の「script と Python 環境」）が書く、使われている Python 環境に editable で入って
  いる、のどれかです。decide は origin の branch にあるが merge されていないもの、keep は使われている・project の中にある・変更が残る・
  commit がここにしか無い・新しい・lock されたもの、prune は directory が消えたものです。`--apply` は、置き場（`worktrees`）にある remove を
  `git worktree remove`（force しない）で消して branch も消し、空の `working/TOPIC/` を消し、prune を行い、`LOG.md` に書きます。
  置き場の外の worktree は `--elsewhere` を付けたときだけ消します。`./hub codes tidy NAME TOPIC --apply` は `worktrees/TOPIC` だけを、
  日数を見ずに（`--days` を付けなければ）扱います。merge した agent が自分の worktree をすぐ消すためのものです。
  `./hub codes worktree` は、作った後に、同じ置き場で remove に当たる worktree があれば名前を挙げます（消しはしません）。
- `./hub codes tidy` は checkout（`main`）も判定します。advance は、追う先の既定 branch にいて、それより遅れていて先には進んでおらず、
  追跡している file の変更が無く、`codes/NAME/main.hold` が無く、進めると中身が変わるものを何も使っていないもの、current は遅れていないもの、
  hold はそれ以外です（理由を示します）。使っているとみなすのは次の 3 つです（どれも、中に切った worktree は数えない。HEAD が別なので）。
  - member の設定の値（`source_repo`・`package`・`executable`）が、checkout か、その中の git が ignore しない path を名指しする（注釈は数えない）。
  - member・論文・hub の script が、checkout の中にある path を書く（git が ignore しないもので、文書（`*.md` など）でないもの。checkout
    そのものは数えない。directory の一覧に載るだけのことが多いため）。
  - 使われている Python 環境に、checkout（かその中の directory）が editable で入っている。
  build の出力や cache のように ignore された path を名指しするだけでは数えません。build し直すまで変わらないためです。
  `--apply` は advance を `git merge --ff-only` で進め（追跡していない file がぶつかれば止まる）、`LOG.md` に書きます。TOPIC を付けても
  判定します。project は `main` から build しないので、進めても run は変わりません。`codes/NAME/main` を読む agent が新しい版を読めるように
  するためです。判定が見ない使い方（別の計算機、人が手で打つ command）があるときは `./hub codes hold NAME --why TEXT` で止めます。
- script と Python 環境: script は member・論文・hub が git で追跡する `*.py`・`*.sh`・Makefile・notebook・job script など（512 KiB
  まで）で、`runs/`・`results/`・`_archive/`・`_retired/`・`.hub/` の下は記録なので読みません。設定の file（`card.toml`、論文の source の
  一覧）は出どころの記録なので読みません。使われている Python 環境は、member と論文の `.venv`（`uv run` が使う）、設定か script が
  `…/bin/python`（`activate`・`pip`）を書く環境、user site（`PYTHONUSERBASE`、既定 `~/.local`。どの python からも見える）、uv の tool
  （`UV_TOOL_DIR`）です。editable は `direct_url.json`（pip、uv）と古い `*.egg-link` から読みます。
  `./hub codes` の一覧は、最後に fetch した追う先からの遅れ（`12 behind origin/main`）を添えます（一覧は fetch しません）。
  `./hub codes worktree` は、fetch の後に main が advance なら、そう示します。
- `./hub codes remove NAME` は link の `main` と `worktrees` だけを消します。`codes/NAME` の記録は残り、`./hub codes add NAME PATH` で
  戻せます。`codes/NAME` 自身が checkout への link のもの（relink が数える形）は一覧と `remove` だけが扱います。

## `./hub relink` と旧形式の互換

- `relink` が hub の `.claude/skills/`・`.agents/skills/` に張るのは hub 自身の skill（`skills/` の `hub-slides`）だけです。project と論文の skill はそれぞれの directory に置いたままにします（session は link した skill の説明を毎回すべて読み込み、project の skill は `cd` してから使うため）。ローカルルールのある skill は、公式でなく `.hub/skills/NAME/` の写しへ張ります（下の「ローカルルール」）。以前の `relink` が張った member の skill への link は外します。member の `.runops/skills.lock` は見比べて、古い version の skill を持つ member を知らせます。
- member と `papers/*` の実体 directory、`codes/` の下の link が指す directory（`codes/NAME` 自身が link ならその先、directory ならその中の link の先。`codes/GROUP/NAME` のようにグループに分けてもよい。開発する repository と worktree の置き場で、`working/` の中は見ない）、hub のコードの場所は `.claude/settings.json` の `permissions.additionalDirectories` に加えます。他の設定と手で足した directory は残し、外れた member の分だけ消します。管理する一覧は `.hub/permission_dirs.json` に保存します。
- 各 project（外したものを除く）の `AGENTS.md` の hub 節（`## runops hub`）を、hub の写し（runops project は `.hub/member_section.md`、
  obsops project は `.hub/member_section_obsops.md`。無ければ雛形から作る）と hub auto の注記の今の文から書き直します。節は
  `<!-- hub:begin … -->` と `<!-- hub:end -->` の間で、注記はいま節にあるものだけを残します（足すのは `./hub auto enable`・
  `research init`、外すのは `research close`）。印の外の行は project のもので、変えません。hub 節の無い project には足します
  （`new`・`attach` もこれで節を書きます）。写しを直すと、次の relink で全 project に届きます。書き直した project の
  `AGENTS.md` は、その project で commit します。
- 印の無い hub 節（以前の hubops が書いたもの）は変えずに名前を知らせます。写しと見比べ、`## runops hub` の前に
  `<!-- hub:begin -->`、hub の行の後に `<!-- hub:end -->` を置き（写しに無い project の行は印の後へ）、もう一度 relink します。
- 旧形式の hub 直下にある project も検出します。同名のリンクが両方にある場合は `projects/` 側を使います。

## 雛形が変わったとき（`./hub templates`）

`init` は、hub が直して使う写し（`AGENTS.md`、`.hub/member_section*.md`、`projects/` などの `README.md`、`auto/config.toml`、
`.gitignore`、`.vscode/settings.json`）を、無いときに雛形から作るだけで、上書きしません。そのため hubops が雛形を直しても、
写しには届かず、気づく機会もありません。`init` は写しの元になった雛形を `.hub/templates-seen/` に残します（既にある hub では、
入れ替える前の hubops の雛形）。`./hub templates` はそれと今の雛形を比べ、file ごとに、足された・変わった・消えた見出しと
規則（`- **…**` で始まる項目）を示します。規則は字下げした続きの行までで、その後の字下げの無い段落や普通の箇条は
見出しの側に数えます。書き出しの太字だけを言い換えた規則は「changed: 見出し / 新しい太字 (was: 前の太字)」と出ます。見出しをまたいで移っただけの規則（節を分けた・並べ替えた）は「moved: 太字 (前の見出し → 新しい見出し)」とまとめて出ます。移ったうえで中身も変わった規則は「changed: 新しい見出し / 太字 (moved from 前の見出し)」と出ます。
`init` と `./hub doctor` の最後にも 1 行で出ます。

agent は `diff -u .hub/templates-seen/FILE <hubops>/templates/FILE` を読み、hub の写しに無いものを取り込みます。hub で足した
規則と hub の選択（push の扱い、投入の枠など）は残します。取り込んだら `./hub templates --seen` で、今の雛形を見直したものとして
記録します。member section の写しを直したら、次の `./hub relink` で各 project に届きます。

## ローカルルール（`./hub rules`）

hubops が配る skill（`.hub/runtime/skills/`）は `uvx hubops init` のたびに入れ替わるので、hub はその本文を直せません。
ローカルルールは、その skill にその hub が足す規則を 1 ルール 1 file で `.hub/rules/<slug>.md` に置くものです。公式の足りない所を
直るまで補う回避（`workaround`）、公式に入れてほしい規則（`addition`）、その hub だけの選択（`local`）があります。
`.hub/rules/` は `.hub/runtime/` の外なので `init` で消えず、hub の git に入ります。hub 全体にかかる規則は今までどおり hub の
`AGENTS.md` に書きます。

- **書式**: 先頭を `---` で囲んだ `key: value` の行（`target`、`section`、`kind`、`state`、`since`、`hubops`、`base`、`source`、
  `upstream`）と、見出し 1 行・規則 1〜3 行・理由 1 行の本文。`target` は `skill:NAME` だけが届きます（command や hub auto の
  指示への上乗せは、この版では届かず、`./hub rules` と `relink` が「届かない」と示します）。`section` は上乗せ先の公式の見出し、
  `base` はその節の本文の hash、`hubops` は書いた・見直した時の版です。`state` は `active`、`proposed`（公式に出した。
  `upstream` に issue・PR か入った版）、`retired`。雛形は `.hub/rules/README.md`（`init` が置く）。
- **届け方**: `./hub relink` が、ルールのある skill の写し `.hub/skills/NAME/` を作り、`.claude/skills/NAME`・`.agents/skills/NAME` を
  そこへ向けます。写しの `SKILL.md` は、公式の frontmatter（description は変えない）、ルールの件数と「同じ事柄では公式の本文より
  優先する」の 1 行、公式の本文、末尾の「この hub のローカルルール」の節（ルールごとに見出し、本文、上乗せ先の節の名前）で、
  ほかの file は公式への link です。ルールが無くなると link は公式へ戻り、写しは消えます。`init`（runtime を入れ替えた後）と
  `rules add`・`retire` も写しを作り直します。`relink --check` と `./hub doctor` は、ルールか公式の skill より古い写しを知らせます。
  `.hub/skills/` は作り直せるので `.gitignore` に入れます（雛形の `hub-gitignore` に入っています）。
- **作る**: `./hub rules add SLUG --target skill:NAME [--section 見出し] [--kind workaround|addition|local] --title TEXT [--source TEXT]`
  が file を作り（`since`・`hubops`・`base` を書く）、写しを作り直します。本文は agent が見出しの下に書き、`./hub relink` します。
- **照合する**: `./hub rules check` は、`active`・`proposed` のルールのうち、上乗せ先の節の hash が `base` と違うもの、見出しが消えたもの、
  skill が配られなくなったもの、hubops の版が上がったものを並べます。agent は公式の新しい本文を読み、まだ要るなら
  `./hub rules check --seen SLUG`（`base` と `hubops` を今のものにする。SLUG を省くと全部）、要らなくなったら
  `./hub rules retire SLUG --why TEXT`（`retired/` へ移し、`retired`・`retired_why` を足す。`./hub rules --all` で見られる）。
  `init` と `./hub doctor` の最後に `rules: N active (…)` の 1 行が出ます。
- **公式へ出す**: 時期は利用者が決めます。hubops への issue か PR にし、出したら `state: proposed` と `upstream` を書きます。

## ジョブログの整理（`./hub logs`）

`./hub logs` は解析・図・論文の build や hub のレビューを走査し、番号付きの `.out`・`.err`・`.log` と、それ以外の `.log` を数えます。通常は番号付きログが作業ファイルに混在する場所を表示し、`--all-dirs` ですでに整理済みの場所と番号なしログの場所も表示します。run の中は解析ディレクトリと `work/` 直下を数え、シミュレーション出力の下位ディレクトリには入りません。

```bash
./hub logs
./hub logs projects/dust_charging/analysis/angles
./hub logs projects/dust_charging/analysis/angles --apply
```

指定したディレクトリの直下で、Git 管理外かつ `sacct` で終了を確認できたファイルを、同じ名前で `logs/` へ移します（失敗したジョブも対象）。同名の別ファイル、runops の実行ログ、既存の `logs/` は保持します。外部の文書から直リンクしているファイルは移動するとパスが変わります。

新しいジョブでは投入前に出力先を作り、解析ならその解析の `logs/`、PDF なら論文の `build/logs/` に標準出力・エラーを指定します。hub を VS Code で開くと、ワークスペースの `files.exclude` が解析・図・run の作業場所などにあるジョブログをエクスプローラーから隠します（表示は `.vscode/settings.json` で切り替え可能。初期化時は既存の VS Code 設定を優先します）。

## 定期実行の agent（`./hub auto`）

通常の自動運用（安全網）は runops project が対象です。エージェントは未記録の run を解析し、
必要な継続・小規模な派生・承認済みの分岐を予算内で投入します。obsops project は[研究モード](#研究モード)で扱います。

`./hub auto enable NAME` は対象の project を登録し、`auto/config.toml` がなければ[雛形](../templates/auto_config.toml)から作成します。
ループが稼働中なら、登録前に `./hub auto pause --wait` で一時停止します。
自動投入を始める前に、計算機の場所（下の「site」）と、`[budget]`、`[budget.partition]`、`[analysis]` の上限とパーティション名を書いてください。
雛形は partition を名指ししないので、書くまで auto は投入せず、agent の解析 job も拒否します（`./hub doctor` が知らせます）。

- **site（`[site]`）**: job の scheduler、job がコアを求める書き方、agent の PATH で見張る投入の command、group の割当を出す command、
  メールを送る command を書きます。`hubops init --site NAME` は `templates/sites/NAME.toml` の表を `auto/config.toml` に入れます
  （新しい config なら雛形から作り、`[site]` の無い config には足し、`[site]` のある config はそのままにします）。
  - `scheduler`: `slurm`、`pbs`（PBS Professional）、または `none`（job を出さない hub。見張る command も無くなります）。
  - `resource_style`: Slurm で、`standard`（`-n`・`--ntasks` × `-c`・`--cpus-per-task` でコアを数える）か `rsc`（`--rsc p=:t=:c=` の p × c）。
  - `submit_tools`: tick の間 `auto/bin/` に wrapper を置く command（例: `["sbatch"]`。KUDPC は `tssrun` も、PBS は `["qsub"]`）。
  - `allocation`: group の割当と残りを `Allocated time : N`・`Remaining time : N` の形で出す command（KUDPC は `show_my_time`）。
    空なら `floor_partitions` への投入は止まります（残りが分からないので）。
  - `mailer`: 毎朝のメールを送る command。空なら `[digest] sendmail`（既定 `/usr/sbin/sendmail -t -i`）。
  - `cores_per_socket`（PBS では必須）: CPU 1 ソケットの物理コア数。PBS の CPU job は `select=N:nsockets=S` でソケット単位に
    割り当てられるので、run の job は nodes × sockets × この数のコア（mpiprocs × ompthreads の方が多ければそちら）として数えます。
  - `groups`（PBS）: job が `-W group_list` に書いてよい group。空のあいだ auto は PBS の job を出さず、agent の qsub も拒否します
    （`./hub doctor` が知らせます）。
  - `relay_submits`: agent の投入（`hub auto submit`・`cancel-own`・解析 job の qsub）を、ループが agent の sandbox の外で代わりに行います。
    PBS の qsub・qdel は setuid の認証を使うので、codex の sandbox の中からは通りません。agent はその command を tick の
    directory に依頼として書いて待ち、ループは同じ `./hub auto` command を agent の project で、agent の tick と project だけを
    渡して実行し、出力と終了コードを返します（`lib/hubops/auto/relay.py`）。
  - PBS の job script は、hub auto が数えられる形だけを読みます: `#PBS -q QUEUE`、`-W group_list=GROUP`、CPU の chunk 1 つ
    `-l select=N:nsockets=S[:mpiprocs=M][:ompthreads=T]`、`-l walltime=H:MM:SS`、それに `-N`・`-j`・`-o`・`-e`。
    agent の解析 job は `qsub SCRIPT`（option なし）で、hub auto はこれらを qsub の引数に書き、script の行は読ませずに
    （`qsub -C ""`）投入するので、数えたものがそのまま走ります。run の投入では、`submit/job.sh` の `#PBS` の行が manifest
    （queue、group、walltime、nodes・sockets・mpiprocs・ompthreads）と食い違えば gate が拒否します。GPU の job（`ngpus`）は数えないので、
    人が投入します。待ち・実行中の job は `qstat -w -u USER`、終わった job は `qstat -x -f` で調べます。
  - profile は `kudpc`（京都大学のスパコン: Slurm、`--rsc`、sbatch と tssrun、show_my_time）と `grand`（GRAND/HUCC: PBS、qsub、
    1 ソケット 32 コア、relay_submits）。partition（PBS の queue）と group は利用者ごとに違うので、profile はそれを書きません。
    `[site]` の無い config は、この表ができる前と同じ（kudpc と同じ値）として読みます。
`./hub auto start` でループを起動し、`./hub auto status` で状態を確認します。

安全網では 1 回の定期処理（tick）を次の順に進めます。

1. **前処理（script）**: 有効な project で `runo sync` し、`auto/ledger.jsonl` と manifest を突き合わせて、途中で
   止まった投入を片付け、同じ入力・同じ親の継続の重複を見つけたら auto の方を取り消します。続いて、完了・失敗から
   `quiet_hours` たっても LOG・note・解析の file に run id が出てこない run を集めます（`./hub status` と同じ判定）。
   無ければここで終わり、agent は起動しません。
2. **判断（agent）**: project ごとに run を予約（`auto/claims/`、期限付き）し、`[roles] experiment` の agent（既定は `codex exec`）を
   project で起動します。codex の sandbox は workspace-write で、書けるのは project と `auto/` だけです（ほかの agent は下の「agent と役」）。
   指示は `templates/auto_tick.md`、code が場合に応じて埋める短い文は `templates/words.toml`
   （`auto/ticks/ID/PROJECT.prompt.md` に実際の文面が残ります）。
3. **投入（gate）**: agent は `hub auto submit RUN --kind continue|derive|branch` で投入し、script が予算、継続の条件、重複、
   hold、claim、`[site] allocation`（KUDPC は show_my_time）の残りを調べてから `runo submit` します。継続の条件は、`runo new --from RUN --continue` で
   作られ（runops 2.13 以降。manifest の `origin.continued`）、adapter が継続用に挙げる key（終了時刻、checkpoint）の
   ほかに親から変えた入力が無く（`origin.continue_extra` が空）、MPI・thread の配置が親と同じで、`[continue].job_keys`
   のほかに job の設定を変えていないことです。入力どうしの食い違い（EMSES の `[meta.physical]` と換算済みの値など）は
   adapter の `check_inputs` が調べ、`runo submit` が投入を拒否します。`branch` は、人が run の note か why に
   `分岐（承認 YYYY-MM-DD、上限 N core-h）: …`（英語なら `branch (approved YYYY-MM-DD, cap N core-h): …`）と書いた分岐で、
   上限（cores × walltime の合計。同じ承認で auto が前に投入した分も数える）と週の枠の中なら通ります。人が作って
   created のまま置いた run も、その承認を持つか、承認のある run（`--branch-of`）が名指ししていれば投入できます。通らないものは `hub auto propose` で提案になり、
   人が `./hub auto approve N` で投入します。tick の間は `[site] submit_tools` の wrapper（`auto/bin/sbatch` など）が PATH の先頭にあり、
   解析 job の枠（`[analysis]`）を超える直接の投入を拒否します。
4. **後処理（script）**: 予約を外し、agent の最後のメッセージと台帳の出来事を `auto/reports/YYYY-MM.md` に追記します。
   tick の要約（同期できた project、hold、agent に渡した run、見送った run の理由別の数）は台帳と `loop.log` の終了行に残ります。
   agent が project に書いたもの（LOG・note・解析の file と run の状態）は、その project に `[auto] T… の記録` として commit します。
5. **hub の記録の commit（script）**: hub の directory がそれ自体で git repository なら、`auto/` のうち hub auto の記録
   （`ledger.jsonl`、`holds.json`、`readers.json`、`reports/`、`proposals/`、毎日のメールの `mail.md`）を `[auto] T… の台帳` として
   hub に commit します。`.gitignore` で外したものと、状態の file（`control.json`、`claims/`、`ticks/` など）は入れません。
   `auto/config.toml` は人が `pause --wait` の後に直して、自分の変更と一緒に commit するので入れません。どちらの commit も、
   `[auto] push_after_commit = true` なら upstream のある branch へ push します（雛形では `false`。origin が private で確認なしの
   push を決めた hub は `true` にし、hub の `AGENTS.md` の push の文も合わせます）。

### 提案

枠を超える投入と人の判断が要る計算は、agent が `hub auto propose` で提案（`auto/proposals/N.json`）にします。状態は `open`
（人の判断待ち）、`accepted`（承認したが run が無い。次の tick の agent が作って `--kind approved --proposal N` で投入）、
`approved`（投入した）、`rejected`（人が却下した）、`superseded`（もう誰も待っていない）です。`./hub auto status` と
`./hub auto proposals` は、`open`・`accepted` の提案に、添えた run の今の状態（`runo list` の created・submitted・running・
completed など。一覧に無い run は gone）を並べます。

- **提案の外で進んだもの**: 研究の gate や人の `runo submit` で、添えた run が提案を通らずに投入・削除されることがあります。
  tick は同期の後、添えた run が 1 本も created でなくなった `open` の提案を `superseded` にし、理由と各 run の状態を提案の json
  （`closed_why`・`run_states`）と台帳（`supersede`）に残します。`hub auto submit` も、投入した run を持つ提案をその場で閉じます。
  一部の run だけが進んだ提案は閉じず、一覧にその旨を出します（`approve` は created でない run があると何も投入しないので、
  `./hub auto reject N --keep-runs` で閉じ、残りは必要なら手で投入します）。
- **差し替え**: 新しい提案や投入が前の提案に代わるとき、agent は `propose`・`submit` に `--supersedes N` を付けます。N は同じ
  project の `open` の提案に限り、`superseded`（`superseded_by` に新しい番号）になります。N に添えた run は消さずに残します。

### 予約と hold

- `./hub auto claim PROJECT/RUN --why TEXT [--hours H]` は、この session で自分が記録する run だけに使います。
  予約は run が終わってから H 時間（既定 `claim_after_end_hours` = 12）で切れ、最長 `claim_max_days`（7 日）です。
  予約した session（claude・codex の process）がこの node で終わっていれば、run が終わった時点で切れます。
  予約と期限切れは台帳に残ります。解析に注意が必要な run には、why か note に手順を書きます。
- `./hub auto hold TARGET --why TEXT --submits-only` は投入だけを止めます（解析と記録は続く）。`--submits-only` が無ければ
  auto はその project・run に触りません。
- `./hub auto usage [--days N]` は、tick・agent・投入・質問・予約の数と、その間に終わった run を誰が記録したか
  （auto、対話の session、まだ誰も）を project ごとに出します。

### 毎日のメール（`[digest]`）

`auto/config.toml` に `[digest]` の `to` を書くと、ループが 1 日 1 回、`at`（既定 `"06:00"`、その node の時計）を過ぎた
最初の機会に、全体の進みをまとめたメールを送ります。本文は agent が書きます（`templates/auto_digest.md`）。

```toml
[digest]
to = "you@example.org"
at = "06:00"
```

- **中身**: 判断が要ること（proposal、question、`decide:`、論文の未決）、研究の進み（動きのあった project ごとに、
  ねらい・得られたことの意味・次を 1 段落で）、動いているもの。run id や設定値などの細部は書かせません。図は `max_images`（既定 6）枚、1 枚 `max_image_mb`（既定 3）MB まで付きます。
- **仕組み**: hub auto が `./hub status --peek`・`./hub auto status`・前回からの tick の報告を `auto/digest/DATE/input/` に
  置き、agent は `auto/digest/DATE/` 直下の `mail.md` と `figures/` だけを書きます。`mail.md` の `![caption](figures/NAME.png)` の行が
  図の位置で、メールは本文（text）と、図を文中に並べた HTML の両方を持ちます。送るのは hub auto で、宛先は設定から読みます（手動実行では `--to ADDRESS` で指定可能）
  （送る command は `[site] mailer`、それが空なら `[digest] sendmail` です。既定は `/usr/sbin/sendmail -t -i`）。
- **試す**: `./hub auto digest --no-send` は `mail.md` と `mail.eml` を書くだけ、`./hub auto digest` はいま書いて送ります。
- **記録**: 書いた `mail.md` は tick と同じく hub に commit します（`input/`・`log/`・`figures/`・`mail.eml` は入れません）。
- 失敗した日は `retry_hours`（既定 2）時間おきにやり直します。pause の間は送りません。状態は `./hub auto status` の `digest:` の行。

### 研究モード

初期設定と運用の手順は [研究モードのガイド](research-mode.md) にあります。

`[projects.NAME]` に `mode = "research"` と書き、`[research.NAME]` を足した project では、agent が人の書いた charter
（`research/CHARTER.md`）の範囲で、次に何を計算するかまで決めて進めます。研究モードを使わない runops project には安全網が適用されます。

- charter で認めた境界条件・数値解法と project 内のシミュレータ改修は agent が選びます。パッチとビルド手順を保存し、
  project 専用の版を別の実行ファイルとして登録します。研究モードでは入力が同じでも、記録された実行ファイルの
  ハッシュが異なるものを比較できます。片方でもハッシュが不明なら重複として扱います。
- **エージェントの起動条件**には次のものがあります。
  - 記録のない完了・失敗 run がある。人の run も待ち時間なしで扱い、期間開始前に終了した run と人が claim した run は除きます。
  - auto の run が起動から `early_check_min` 分たっても進んでいない（早期点検、job ごとに 1 回）。
  - 計画を立てられる。auto の run が待機・実行中でないか、`research/PLAN.md` の「## 次の実験」に項目があり、
    自律の枠に残りがあって、前の計画から `plan_min_hours` 以上たっていることが条件です。
  - 週の振り返り（`weekly`）の時刻が来た、`research/INBOX.md` の未対応の行が変わった、または関連する論文の BRIEF が変わった。
  - 人が期間中に run や記録を追加した（`people`）。人が作った run と、期間中の日付で `[research]`・`[auto]` の付かない
    `LOG.md` の見出しのうち、まだ渡していないものを対象とします。最終報告後はこの条件では起動しません。

  期間の終わり方は下の「期間の段と終わり方」を参照してください。1 日の agent の時間が `agent_minutes_per_day` に達したら、翌日まで起こしません。
  状態は `auto/research/NAME.json` にあります。指示は `templates/auto_research.md` です。
- **obsops project**（`obsops.toml`、観測データの解析）: 研究モードでだけ扱います。tick は `obso sync` と
  `obso list --brief --json` で run を見て、agent は `obso run ... --slurm` で解析 job を投入します（`[analysis]` の上限。
  `hub auto submit`・`propose --run`・`cancel-own` は使えません）。`obso run` に作成者の記録が無いので、`why` が `[research` で始まる run を
  auto の run、ほかを人の run とみなします。解析 job は研究の週・期間の枠に数え（終わった job は run の manifest の開始と終了から、
  ほかは cores × walltime）、自律の枠・期間の終わり・投入の hold に当たると shim が拒否します。指示は `templates/auto_research.md` の
  `<!-- tool:obso -->` の区間が runops の区間の代わりに入ります。早期点検はしません（進捗の記録が無い）。
- **tick の間に起こす（`wake_min`）**: `[research.NAME]` に `wake_min = 5` と書くと、ループは tick を待つ間、その分数ごとに `squeue` を見て、
  auto が投入したその project の job が queue から抜けていたら、その project だけの tick をすぐに回します（`loop.log` に `wake: NAME: RUN (job N) left the queue`、
  台帳に `wake`）。全体の tick の予定は動かしません。同じ job で起こすのは 3 回までで、`squeue` が答えないときは起こさず、次の全体の tick に任せます。
  書かなければ（0）、完了した run は次の全体の tick（`interval_min`）で渡ります。
- **点検（`review_hours`、既定 24）** では、調査範囲の偏り、比較条件の不一致、同じ確認の繰り返し、
  期間内に終わらない計算計画などを調べます。
  - 自分の点検: 次の一手を決める tick では、agent が PLAN の「## 点検」を決まった観点（目的までの距離、比べられるか、確認の深さ、
    答えていない量、残りの計算と枠、予想の外れ方）で書き直し、出た点を「次の実験」の順位に反映します（`templates/auto_research.md` の 3 節）。
  - 別の agent の点検: 前の点検から `review_hours` 時間たち、`LOG.md` が変わっていれば、その tick では研究の agent の前に、経緯を持たない
    別の agent を読み取りだけの sandbox で起こします（`templates/auto_review.md`）。charter・PLAN・週報・LOG・run の一覧を外から読み、
    「結論か次の一手を変えうる点」（最大 5、`[R1]`…）と「進め方の案」（最大 3、`[I1]`…）を挙げ、hub がそれを
    `research/reviews/YYYY-MM-DD-TICK.md` に保存します。続けて起こす研究の agent には `answer` として渡し、agent は各項目に
    採る（PLAN のどこに入れたか）・採らない（理由）を答え、LOG に「点検への対応」を書き、項目の末尾に「→ 済 T…」を足します。
    点検は合否ではなく、従うかは研究の agent が決めます。答える項目が無ければ研究の agent は起こしません。点検の時間も
    `agent_minutes_per_day` に数え、台帳に `review` を残します。`review_hours = 0` で止まります。
    `review_readers` に複数の reader（下）を書くと、毎回その中から使えるものを 1 つランダムに選び、失敗したら次の reader に回します。
    点検の file の先頭と台帳に、どの reader が点検したかが残ります。
- **聞き役（`directions_hours`、既定 72）** は、研究計画に入っていない観察や、次に検証する価値のある問いを
  提案します（`templates/auto_directions.md`）。前に聞いてから `directions_hours` 時間たち、`LOG.md` が変わっていれば、研究の agent の前に、
  `directions_readers` のうち使える reader 全部に同じ問いを別々に聞き、答えを `research/directions/YYYY-MM-DD-TICK-READER.md` に
  保存します（項目は `[D1]`…、最大 3）。研究の agent は同じ回の file を全部読み、各項目に採る・採らないを答え、採った方向を
  PLAN の「面白くなりそうな線」に入れて Q5 以降の問いとして進めます（`templates/auto_research.md` の 3 節と 6 節）。
  指示ではなく、従うかは研究の agent が決めます。どの reader も答えなければ `reader_retry_hours` の後にもう一度聞きます。
  時間は `agent_minutes_per_day` に数え、台帳に `directions` を残します。`directions_hours = 0` で止まります。
- **期間の段と終わり方**: 期間は 進行 → 収束 → 終わり → 最終報告の後 と進みます（`./hub auto status` の research の行に出ます）。
  - 収束（期間の最後の `wrapup_days` 日、既定 3）: agent に「新しい問いと線を開かない」と伝え、gate は walltime が期間の終わりを
    越える run を通しません。聞き役は起こしません。
  - 終わり: 期間が終わったとき、agent が `hub auto finish --why TEXT` で申告したとき（charter の終わり方に当たる: 目的に答える絵が
    描けた、総額を使い切った）、人が `./hub auto research finish NAME --why TEXT` で切り上げたとき。以後は投入をすべて拒みます。
    最終報告（`research/REPORT.md`、形は `templates/auto_research.md` の 8 節）は、auto の run が待機・実行中でなく、記録の無い
    完了 run も無くなってから書かせます。待つのは `final_wait_days`（既定 2）日までで、過ぎたら残る run を止めるか「未完」として書かせます。
  - 最終報告の後: 遅れて終わった run の解析と INBOX への応答だけをし、status の行に `decide: … extend | close` と出ます。人が決めます。
    `./hub auto research extend NAME --end DATE [--term CORE_H] [--week CORE_H]` は `[research.NAME]` の `end` と枠を書き換え、
    REPORT.md を `research/reports/<前の end>.md` に移して進行に戻します（申告した finish の取り消しにも使えます）。
    `./hub auto research close NAME` は `mode` と project の `AGENTS.md` の研究モードの注記を外します。
    runops は安全網に戻り、obsops は以後の tick で処理されません
    （`[research.NAME]` は期間の記録として残ります。最終報告の前に閉じるなら `--force`）。どちらも tick が動いていないときだけ実行できます。
- **論文との結び付け（`paper`、書く役）**: `[research.NAME]` に `paper = "<paperops project の絶対 path>"` と書くと、4 つ目の役
  「書く役」が加わります。`paper_hours`（既定 72）ごとに `LOG.md` が変わっていれば、研究の agent の後に、`[roles] writer` の agent を
  論文の directory で起こします（書けるのは論文だけ。指示は `templates/auto_paper.md`）。書く役は project の記録を読み、論文の `BRIEF.md`
  （主張 1 文、主要な発見、載せないもの、図の割り当て、これから要る計算）と論文の `LOG.md` を書き、hub auto が論文の repository に
  commit します。BRIEF が変わると、研究の agent は次の tick で `brief` として読み、「これから要る計算」の各行に採る・採らないを
  LOG に答えて計画に並べます（`templates/auto_research.md` の 9 節）。BRIEF の状態が `approved` なら、書く役は主張を変えず
  「未決」に案を書きます。最終報告の後にもう 1 回、書く役が BRIEF を期間の終わりの状態にします。本文と図は対話の session で作成します。
  研究の agent は、答えが変わるたびに `research/RESULTS.md`（いまの答えの表: 採用している値、系列の設定、使わなくなった値）も書き直します。
  `[research.NAME]` に `findings = true` と書いた project では、表の代わりに `./hub findings add` で答えを 1 件ずつ記録し、
  系列の設定だけを `research/SERIES.md` に置きます。いまの答えの一覧は、研究の agent・点検・聞き役・書く役の指示に埋め込まれます
  （条件・数値・出典は必要なものだけ `show` で開く）。RESULTS.md が大きくなって読む量が増えた project で使います。
  時間は `agent_minutes_per_day` に数え、台帳に `paper` を残します。`paper_hours = 0` で止まります。
- **agent と役**: 役を受け持つ CLI とモデルを agent と呼び、`auto/config.toml` の `[agents.NAME]` に書きます（前の名前の
  `[readers.NAME]` も同じに読みます）。agent `codex`（`[auto] runner` と `runner_args`）は書かなくても常にあります。
  書く役（tick の実験、研究モードの書く役、毎朝のメール）は `[roles]` の `experiment`・`writer`・`digest` に名前を並べ（省略すると
  `["codex"]`）、読み取りだけの役（点検と聞き役）は `[research.NAME]` の `review_readers`・`directions_readers` に並べます。
  - `kind = "codex"`: 書く役は `--sandbox workspace-write`（OS の sandbox。書けるのは作業の directory と `--add-dir` だけ）、
    読む役は `--sandbox read-only` で呼びます。`args` で別のモデルにできます。
  - `kind = "claude"`: 読む役は `claude -p` を Read・Grep・Glob だけ許して呼びます（`args = ["--model", "opus"]` など）。書く役は
    `claude -p --permission-mode acceptEdits --allowedTools Bash --add-dir ...` で呼びます。file の編集は作業の directory と
    `--add-dir` に限られますが、OS の sandbox は無く、shell の command は project の外にも書けます。そのため書く役に入れるには
    `[agents.NAME]` に `allow_unconfined_write = true` が要り、無ければ `[roles]` の検査が拒みます（tick は失敗として残り、
    `./hub auto status` に `roles: !!` の行が出ます）。投入の command の wrapper、`hub auto submit` の gate、保護する file の
    書き戻し、変わった file の commit は、どの agent でも同じに効きます。
  - `kind = "agy"`: `agy -p`（Antigravity、Gemini）。読む役だけです。読み取り専用にできないので、project の記録（最上位の文書、`research/`、
    `analysis/`、`notes/`。3 MB を超える file、`.h5` などの出力、`logs/` を除く）の写しを tick の directory に作ってその中で動かし、
    終わったら消します。
  - `command`（既定は `claude`、`agy`、runner）、`args`、`timeout_min`（読む役の時間上限。既定は `[auto] reader_timeout_min`、45）を
    書けます。
  - command が PATH に無い agent は飛ばします。失敗した agent（未契約や未ログイン、利用上限、時間切れ、答えが決めた形でない）は
    `[auto] reader_retry_hours`（既定 6）の間、どの役でも飛ばし、その役は残りの agent で進めます（`auto/readers.json`、台帳に `reader`）。
  - 書く役に 2 つ以上並べると、使える最初の agent が受け持ちます。その agent がすぐに失敗し（終了コードが 0 でなく、停止の依頼や
    時間切れではない）、project（メールは `mail.md`、書く役は論文）にも台帳にも何も残していなければ、その agent を飛ばす印を付けて、
    次の agent が同じ指示で受け持ちます。何か残していれば、続きを別の agent に渡さずに失敗として残します。並べた agent が
    1 つなら、失敗は失敗として数えます（`pause_after_failures` 回続くとループが止まります）。
  - `./hub auto readers` で agent ごとの呼び方・状態・使う役を見られ、`./hub auto readers --check [NAME...]` は各 agent に 1 語だけ
    答えさせて、通れば飛ばす印を外します。`./hub auto status` には、飛ばしている agent か使えない `[roles]` があるときに
    `readers:`・`roles:` の行が出ます。
- **runops の投入前の検査（gate）** では、エージェントが `hub auto submit RUN... --kind research|smoke --basis TEXT [--smoke RUN]`
  を実行したときに次の項目を確認します。継続には `--kind continue` を使います。
  - 研究モードの project で、hub-auto が作った run であること。
  - 入力が `[research.NAME.fixed]` の値と一致すること。ほかのキーは agent が決めます。
    未対応の `free` や `[research.NAME.ranges]` が設定にあると、その project は処理されません。
  - `base_run` が空なら smoke だけを許可します。指定した場合は、基準 run と同じ simulator adapter が必要です。
  - why に「Q<番号>」「予想」「判定」があること（smoke は「Q<番号>」と「確かめる」）。smoke は tag `smoke` を持ち、`smoke_core_h` 以下。
  - `smoke_core_h` を超える research・derive の run は、`--smoke RUN` で、完了し tag `smoke` を持ち、hub-auto の note
    「smoke 合格: …」がある run を名指しすること。
  - 1 本（`per_run_core_h`）、1 回の tick（`per_tick_core_h`）、partition（`partitions`）、この project の同時コア（`max_cores`）。
  - 自律の枠: auto 自身の投入（continue・derive・branch・research・smoke）は、直近 `window_days` 日で `autonomy × week_core_h`、
    期間で `autonomy × term_core_h` まで。超える分は `hub auto propose --run RUN` で提案になり、人が `./hub auto approve N` で投入します。
    承認した提案は自律の枠には数えず、project の `week_core_h`・`term_core_h` には数えます。
  - auto 全体の週の合計・partition・同時コア・割当の残り（`[site] allocation`）の下限も適用されます。安全網の「auto の継続は `max_auto_chain` 回まで」は
    研究モードの project にはかけません（継続を重ねるのが普通で、週・期間・1 本の枠が量を抑えます）。
- **取り消し**: `hub auto cancel-own RUN... --why TEXT` は、hub-auto が作って待機・実行中の run だけを止めます（台帳に残る）。
- **charter と枠の保護**: 研究モードの agent の前後で `auto/config.toml` と charter を比べ、変わっていれば元に戻して hub auto を
  pause し、報告に出します（変わった方は `auto/ticks/ID/NAME.changed.*` に残る）。agent の実行中に変わると、その後の投入はすべて
  拒否されます。**人がこの 2 つを直すときは、先に `./hub auto pause --wait`（tick と agent が終わるまで待って戻る。`pause` だけでは動いている agent を待たない）、直したら `resume`。**
- **人の command**: `./hub auto research finish|extend|close NAME`（上の「期間の段と終わり方」）、`./hub auto research init NAME`（`research/CHARTER.md` の雛形、`PLAN.md`、`INBOX.md`、`weekly/` を作る。雛形は `templates/research/`。
  既にある file は上書きしない。member の AGENTS.md に研究モードの注記を足す）、`./hub auto research status NAME`、
  `./hub auto tell NAME "..."`（INBOX に日付付きの 1 行を足す）。`./hub auto status` と `usage` に研究モードの行が出ます。
- `./hub auto enable NAME` をやり直しても `mode` は残ります。研究モードを終えるときは `./hub auto research close NAME` を使います。

### 設定と記録

| file（`auto/` の下） | 中身 |
|---|---|
| `config.toml` | 間隔、agent と役、site、予算、解析 job の枠、継続で変えてよい job の key、対象の project（`enable`・`disable` が書き換える） |
| `control.json` | 人の指示（run・paused・stopped、`now`、`kick`）。ループは `POLL`（10 秒）ごとに読む |
| `heartbeat.json` | ループの host・pid・状態。`status` はこれと `loop.lock` の flock から生死を判断する |
| `ledger.jsonl` | 投入（planned → submit / submit-failed）、解析 job、提案、defer、release、取り消し、tick と agent の要約、人の claim・hold とその期限切れ |
| `claims/`、`holds.json`、`proposals/` | 予約（期限付き）、触らせない対象、提案 |
| `research/NAME.json` | 研究モードの project の状態（前の計画、週の振り返り、INBOX の hash、日ごとの agent の時間、早期点検した job、agent に見せた人の run と LOG の見出し） |
| `reports/`、`ticks/`、`loop.log` | tick ごとの報告、tick の作業 file（`keep_tick_days` 日で消える）、ループのログ |

### ループの停止と再開

`./hub auto pause` は一時停止を要求してすぐに戻ります。実行中のエージェントは処理を続けます。
charter や `auto/config.toml` を編集する場合は、`./hub auto pause --wait` で tick とエージェントの終了を待ちます。
Ctrl-C で待機を中断しても一時停止の要求は残ります。`./hub auto resume` は停止中のループも起動します。

複数のノードから操作する場合は、全ノードで同じ `auto/` を参照し、ノード間で `flock` が機能するファイルシステムを使います。
ループは `auto/control.json` から指示を読み、`auto/loop.lock` で多重起動を防ぎます。
`./hub auto status` に `HUNG?` と表示されたら、表示されたノードでプロセスの状態を確認します。
応答がなく強制停止が必要な場合は、そのノードで `./hub auto stop --force` を実行します。

## hubops の更新

`./hub update` は各 project の runops の更新です。hubops 自体は以下のコマンドのどちらかで更新します。
hub auto が稼働中なら、更新前に `./hub auto pause --wait`、`./hub auto stop` の順に実行し、停止を確認します。
更新後は `./hub auto start` で新しいコードを読み込みます。

```bash
uvx --refresh hubops init /path/to/hub                                              # PyPI の最新 release
uvx --refresh --from git+https://github.com/Nkzono99/hubops hubops init /path/to/hub   # main の最新
```

入れ替えた後は `./hub templates` で雛形の変化を、`./hub rules check` でローカルルールの上乗せ先の変化を見ます。

この再初期化は `uvx` 方式で作った hub が対象です。clone 方式は、その repository で `git pull` します。どちらの方式でも、既存の `AGENTS.md`・`CLAUDE.md`・member 用の規則・追加済み project・論文・記録は上書きしません。新しいテンプレートの規則が必要なときは、エージェントが利用者の規則と照合して反映します。
