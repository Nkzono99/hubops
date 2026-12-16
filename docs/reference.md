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
| `./hub codes add NAME [PATH] [--group G] [--worktrees DIR] [--clone URL] --desc TEXT` | checkout を `codes/NAME` に加える（link `main`・`worktrees`、`working/`、`AGENTS.md`・`LOG.md` を作って relink） |
| `./hub codes worktree NAME TOPIC [--branch B] [--base REF]` | 変更 1 つ分の worktree を `worktrees/TOPIC` に切り、`working/TOPIC/` を作る |
| `./hub codes remove NAME` | link だけを消して relink する（checkout、worktree、記録は残る） |
| `./hub new NAME SIM... [--group G] --desc TEXT` | `../project_NAME` に新しい project を作って加える（SIM が `obsops` なら `obso init`） |
| `./hub move NAME GROUP` | project の link をグループ `projects/GROUP/` へ移す（`.` で `projects/` の直下へ戻す） |
| `./hub detach NAME` | hub から外す（symlink と表の行だけを消す。実体は残る） |
| `./hub defer TARGET [--why TEXT] [--until DATE]` | project か論文を「後回し」として `deferred/` へ移す（下の「外す・戻す」） |
| `./hub archive TARGET [--why TEXT]` | 完了・停止した project か論文を `archive/` へ移す |
| `./hub restore TARGET` / `./hub shelf` | 外したものを戻す / 外したものを一覧する |
| `./hub help` | command の一覧を表示する（agent が使う一覧。hub の `AGENTS.md` には毎回使うものだけを書きます） |
| `./hub sync` / `list [--json]` / `context` / `doctor` / `update` | 全 project で同じ `runo`（obsops project では `obso`）を実行する（`update` は runops project だけ。`list`・`context` の最後に、論文ごとの区分・題目・source を `paper.toml` から表示。`doctor` の最後に、skill link と hub 節の検査、下の「毎回読み込まれる指示の量」、雛形の変更の 1 行） |
| `./hub status [--peek]` | 全 project の件数と active run、前回の確認以降に状態が変わった run、完了後に記録が無い run |
| `./hub slides [status\|new\|add\|build\|archive]` | 進捗スライドを `slides/` で管理し、Typst で PDF と 1 枚ごとの PNG、動画や触れる図を動かせる HTML 版にする |
| `./hub logs [DIR [--apply]]` | hub・各 project・論文のジョブログを場所別に数え、`--apply` で `logs/` に集める |
| `./hub relink [--check] [-v]` | hub 自身の skill の link と、project・論文の実体 directory に対する Claude Code 設定を揃え、各 project の `AGENTS.md` の hub 節を hub の写しから書き直す（下の「`./hub relink` と旧形式の互換」） |
| `./hub templates [--seen]` | hub が持つ写し（`AGENTS.md`、member section、各置き場の README、`auto/config.toml`、`.gitignore`）の元の雛形のうち、写しを作った・見直した後に変わったものを、見出しと規則の単位で示す（下の「雛形が変わったとき」） |
| `./hub sessions` | この node で各 project に開いている tmux・claude・codex |
| `./hub term NAME` | project の tmux session に入る |
| `./hub auto [status\|start\|pause\|resume\|stop\|tick\|enable\|...]` | 定期実行の agent（下の「定期実行の agent」）。`./hub auto help` で command 一覧 |

## 毎回読み込まれる指示の量（`./hub doctor`）

`./hub doctor` は最後に、hub・各 project・各論文で session が毎回読み込む指示の量を表にします（`lib/instructions.py`。
`--json` で同じ数値）。次は表示の例です。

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
  `[projects.NAME]`、hub auto の `PROJECT/RUN`、`./hub sessions` などはこれまでどおり名前（`dust_charging`）で指します。
  そのため名前は hub 全体で 1 つにします（`new`・`attach` は別のグループにある同じ名前も断り、`./hub relink`・`doctor` は重なりを警告します）。
- **入れる・移す**: `./hub new NAME SIM... --group dust --desc ...`、`./hub attach NAME PATH SIM... --group obs --desc ...`、
  既にある project は `./hub move NAME dust`（`./hub move NAME .` で直下へ戻す）。グループの directory は必要なときに作られ、
  最後の project が出ていくと消えます。グループの名前は lower_snake_case にし、project の link をグループにはできません。
- **一緒に変わるもの**: `move` は hub の `AGENTS.md` の表の行を `projects/dust/NAME/` に書き換え、同じグループの行の
  後ろへ動かします（グループの最初の 1 件は元の位置のまま）。`slides/` の card と表に link 経由で書かれた path
  （`projects/NAME/…`）は、外すときと同じく実体の絶対 path に書き換えます。`.claude/settings.json` の作業 directory は
  実体の path なので変わりません。
- **見え方**: `./hub list`・`sync` などの見出しと `./hub status` は `===== dust/dust_charging` のようにグループ付きで出し、
- **外す・戻す**: `./hub defer` と `archive` は、グループの中の project も `deferred/projects/NAME` のように平らに置き、
  グループを `.hub/shelf.toml` に残します。`restore` は元のグループへ戻します（外している間に `./hub move NAME G` で戻し先を変えられます）。
- hub の file から project の中を指すときは、これまでどおり実体の絶対 path で書きます。`projects/NAME/…` と書いた path は
  グループへ移すと届かなくなります（slides は上のとおり書き換えますが、`AGENTS.md` の本文や `docs/` は書き換えません）。

## 外す・戻す（`./hub defer` / `archive` / `restore` / `shelf`）

試しに作った project や一旦終えた論文を、消さずに一覧から外します。`defer` は「後回し」（また戻る）、`archive` は「完了・停止」です。TARGET は `NAME`・`projects/NAME`・`projects/GROUP/NAME`・`papers/NAME` で、project と論文に同じ名前があるときは前に付けて区別します。グループの中の project も平らに置き、`restore` で元のグループへ戻します。

```text
projects/NAME, projects/GROUP/NAME, papers/NAME   使っているもの
deferred/projects/NAME, deferred/papers/NAME   後回し（./hub defer）
archive/projects/NAME, archive/papers/NAME     完了・停止（./hub archive）
```

- 動くのは symlink だけで、実体の directory はそのままです。`projects/` と `papers/` には使っているものだけが残ります。実体は Claude Code の作業 directory にも残すため、hub から読み書きするときに確認は出ません。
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

投稿すると決めたら `submission` に替え、積んだ確認を著者に見せます。simulation の投入、push、release は、どちらの区分でも
事前に確認します。論文の中での規則は paperops（`track` を扱う版）の管理区間と `pops context` が示します。

## `./hub status` の 2 つの表示

- **前回の確認以降に状態が変わった run**: 状態は実行のたびに `.hub/status_seen.json` に残ります。`--peek` は残さないため、エージェントが作業の途中で状態を見ても、人への報告の差分が消えません。
- **完了後に記録が無い run**: 完了した日以降の `LOG.md` の項目、`notes/*.md`、解析 topic の `.md`・`.csv`・`.json`、`runo note` のどこにも run id が出てこない run を数えます。見出しに「進捗確認」を含む LOG の項目は記録に数えません。run id がファイルに載っているかだけを見る粗い目安で、結論が書かれたことまでは確かめません。

以前の board.html は生成されません。project の解析 README と既存のスライドは引き続き使えます。

## 進捗スライド（`./hub slides`）

`build` と `status` に出る `out/deck_YYYYMMDD_hhhhh.pdf` と `.html` をダウンロードに使います。
日付は発表日、末尾は静止画と動画を含む HTML の SHA-256 の先頭 5 桁で、両形式で共通です。
`out/` に残るのは最新版だけで（build し直すと前の版は消えます）、`deck.pdf` と `deck.html` はそれを指します。ファイル名は `check.json` の `files` からも読めます。
1 枚ごとの PNG は `out/png/`、確認用のスクリーンショットや作業用のファイルは `out/tmp/` に置きます。

結果 1 つを card（`card.toml` と図または CSV 表）にして project ごとの節に足し、Typst で PDF と 1 枚ごとの PNG にします。同じ枚は 1 file の HTML 版（`out/deck.html`）にもなり、`movie` を書いた図は動画が流れ、`interactive` を書いた図は触れる HTML になります（PDF には静止画）。HTML 版はホイールでも送れ、↓ か G で節ごとの一覧、S で左にスライドの一覧（サイドバー）を出せます。図は PNG・JPEG・SVG を使えます。BEACH の run の 3D の表面（`[figures.mesh3d]`）と、画像をスライダーで切り替える図（`[figures.frames]`）は、card にデータを書けば build が作ります。発表後は archive し、次の deck は前回からの差分だけで作ります。画像生成 AI による図には `ai_image` で印を付けられます。

2 枚目の「今回行ったこと」は節ごとの 1 行です（`INDEX.md` の節に `- 要点: …`。card のタイトルを並べる以前の形は deck の先頭に `- 今回行ったこと: card`）。図を頁いっぱいに見せる枚は card に `layout = "full"`（題も外すなら `"bleed"`）、測った場所の小さな図は `inset`（題の右。`inset_at` で図の隅）で、切り出し元の枚へのリンクになります。card に `stage = "全体像"` のように書くと、節の中の位置（設定 › 全体像 › 測る場所 › 指標）がページ番号の左に出ます（deck の先頭の `- 現在地: なし` で出さない）。slide 用の図を matplotlib で描くときの書式（枠に合う大きさ、本文と同じ大きさの文字、色）は `lib/slidestyle/slidefig.py` にまとめてあり、card の `make_fig.py` から `.hub/runtime/lib/slidestyle` を path に足して `import slidefig` します。

- 書式: [lib/slides.py](../lib/slides.py) の冒頭
- 作り方: [skills/hub-slides/SKILL.md](../skills/hub-slides/SKILL.md)

## 開発する repository（`./hub codes`）

`codes/NAME`（グループに分けるなら `codes/GROUP/NAME`）は hub の directory で、次のものを持ちます。`./hub codes add` がすべてを作り、
加えた code にもう一度 `add` すると欠けているものだけを作ります。

| 名前 | 中身 |
|---|---|
| `main` | checkout への link。checkout はその branch のまま置き、そこでは作業しない |
| `worktrees` | worktree の置き場への link（checkout の外）。`--worktrees` が無ければ、既に加えた code の置き場と同じ親の下の `NAME`（初めての code なら checkout の隣の `worktrees/NAME`） |
| `working/` | 検証と build の出力（topic ごとの directory）。relink は中を見ない |
| `AGENTS.md` | その code の規則（使う project、触ってはいけないもの、採用の仕方）。`add` は `--desc` と repository の `AGENTS.md` の有無から雛形を書き、agent が書き足す |
| `LOG.md` | 依頼・変更・採用の記録。`add`・`worktree`・`remove` が 1 項目ずつ足す |

- `--clone URL` は PATH（既定は hub の隣の `NAME`）に clone してから加えます。
- `./hub codes worktree NAME TOPIC` は origin を fetch し、`worktrees/TOPIC` に新しい branch（既定は TOPIC）を `--base`（既定は origin の
  既定 branch）から切ります。base を追跡しない branch にするので、push は同じ名前の branch へ行きます。同じ名前の branch が既にあれば、
  それを checkout します。`working/TOPIC/` も作ります。
- `./hub codes remove NAME` は link の `main` と `worktrees` だけを消します。`codes/NAME` の記録は残り、`./hub codes add NAME PATH` で
  戻せます。`codes/NAME` 自身が checkout への link のもの（relink が数える形）は一覧と `remove` だけが扱います。

## `./hub relink` と旧形式の互換

- `relink` が hub の `.claude/skills/`・`.agents/skills/` に張るのは hub 自身の skill（`skills/` の `hub-slides`）だけです。project と論文の skill はそれぞれの directory に置いたままにします（session は link した skill の説明を毎回すべて読み込み、project の skill は `cd` してから使うため）。以前の `relink` が張った member の skill への link は外します。member の `.runops/skills.lock` は見比べて、古い version の skill を持つ member を知らせます。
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
規則（`- **…**` で始まる項目）を示します。`init` と `./hub doctor` の最後にも 1 行で出ます。

agent は `diff -u .hub/templates-seen/FILE <hubops>/templates/FILE` を読み、hub の写しに無いものを取り込みます。hub で足した
規則と hub の選択（push の扱い、投入の枠など）は残します。取り込んだら `./hub templates --seen` で、今の雛形を見直したものとして
記録します。member section の写しを直したら、次の `./hub relink` で各 project に届きます。

## ジョブログの整理（`./hub logs`）

`./hub logs` は解析・図・論文の build や hub のレビューを走査し、番号付きの `.out`・`.err`・`.log` と、それ以外の `.log` を数えます。通常は番号付きログが作業ファイルに混在する場所を表示し、`--all-dirs` ですでに整理済みの場所と番号なしログの場所も表示します。run の中は解析ディレクトリと `work/` 直下を数え、シミュレーション出力の下位ディレクトリには入りません。

```bash
./hub logs
./hub logs projects/dust_charging/analysis/zenith-angle-dependence-20261104
./hub logs projects/dust_charging/analysis/zenith-angle-dependence-20261104 --apply
```

指定したディレクトリの直下で、Git 管理外かつ `sacct` で終了を確認できたファイルを、同じ名前で `logs/` へ移します（失敗したジョブも対象）。同名の別ファイル、runops の実行ログ、既存の `logs/` は保持します。外部の文書から直リンクしているファイルは移動するとパスが変わります。

新しいジョブでは投入前に出力先を作り、解析ならその解析の `logs/`、PDF なら論文の `build/logs/` に標準出力・エラーを指定します。hub を VS Code で開くと、ワークスペースの `files.exclude` が解析・図・run の作業場所などにあるジョブログをエクスプローラーから隠します（表示は `.vscode/settings.json` で切り替え可能。初期化時は既存の VS Code 設定を優先します）。

## 定期実行の agent（`./hub auto`）

完了した run のうち誰も記録していないものの解析と、明らかに必要な追加計算（継続・小さい派生）、人が承認した分岐の投入を、
決まった間隔で agent に任せます。対話の session が先に記録した run には手を出さない、取りこぼしを拾う役です。
安全網の対象は runops project だけです。obsops project（解析だけ）は研究モードでだけ有効にでき、研究モードの表が無いと
`./hub auto enable` は断ります（下の「研究モード」の obsops project）。

1 回分（tick）の流れ:

1. **前処理（script）**: 有効な project で `runo sync` し、`auto/ledger.jsonl` と manifest を突き合わせて、途中で
   止まった投入を片付け、同じ入力・同じ親の継続の重複を見つけたら auto の方を取り消します。続いて、完了・失敗から
   `quiet_hours` たっても LOG・note・解析の file に run id が出てこない run を集めます（`./hub status` と同じ判定）。
   無ければここで終わり、agent は起動しません。
2. **判断（agent）**: project ごとに run を予約（`auto/claims/`、期限付き）し、`codex exec` を project で起動します。
   sandbox は workspace-write で、書けるのは project と `auto/` だけです。指示は `templates/auto_tick.md`
   （`auto/ticks/ID/PROJECT.prompt.md` に実際の文面が残ります）。
3. **投入（gate）**: agent は `hub auto submit RUN --kind continue|derive|branch` で投入し、script が予算、継続の条件、重複、
   hold、claim、show_my_time の残りを調べてから `runo submit` します。継続の条件は、`runo new --from RUN --continue` で
   作られ（runops 2.13 以降。manifest の `origin.continued`）、adapter が継続用に挙げる key（終了時刻、checkpoint）の
   ほかに親から変えた入力が無く（`origin.continue_extra` が空）、MPI・thread の配置が親と同じで、`[continue].job_keys`
   のほかに job の設定を変えていないことです。入力どうしの食い違い（EMSES の `[meta.physical]` と換算済みの値など）は
   adapter の `check_inputs` が調べ、`runo submit` が投入を拒否します。`branch` は、人が run の note か why に
   `分岐（承認 YYYY-MM-DD、上限 N core-h）: …`（英語なら `branch (approved YYYY-MM-DD, cap N core-h): …`）と書いた分岐で、
   上限（cores × walltime の合計。同じ承認で auto が前に投入した分も数える）と週の枠の中なら通ります。人が作って
   created のまま置いた run も、その承認を持つか、承認のある run（`--branch-of`）が名指ししていれば投入できます。通らないものは `hub auto propose` で提案になり、
   人が `./hub auto approve N` で投入します。tick の間は `auto/bin/sbatch`・`tssrun` が PATH の先頭にあり、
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

人の側の予約と hold:

- `./hub auto claim PROJECT/RUN --why TEXT [--hours H]` は、この session で自分が記録する run だけに使います。
  予約は run が終わってから H 時間（既定 `claim_after_end_hours` = 12）で切れ、最長 `claim_max_days`（7 日）です。
  予約した session（claude・codex の process）がこの node で終わっていれば、run が終わった時点で切れます。
  予約と期限切れは台帳に残ります。auto に解析を誤られそうな run は、予約ではなく why か note に解析の手順を書きます。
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
  置き、agent がその directory の `mail.md` と `figures/` だけを書きます。`mail.md` の `![caption](figures/NAME.png)` の行が
  図の位置で、メールは本文（text）と、図を文中に並べた HTML の両方を持ちます。送るのは hub auto で、宛先は設定からだけ取ります
  （`sendmail` の command は `[digest] sendmail` で替えられます。既定は `/usr/sbin/sendmail -t -i`）。
- **試す**: `./hub auto digest --no-send` は `mail.md` と `mail.eml` を書くだけ、`./hub auto digest` はいま書いて送ります。
- **記録**: 書いた `mail.md` は tick と同じく hub に commit します（`input/`・`log/`・`figures/`・`mail.eml` は入れません）。
- 失敗した日は `retry_hours`（既定 2）時間おきにやり直します。pause の間は送りません。状態は `./hub auto status` の `digest:` の行。

### 研究モード

始め方と運用の注意は [研究モード](research-mode.md)。

`[projects.NAME]` に `mode = "research"` と書き、`[research.NAME]` を足した project では、agent が人の書いた charter
（`research/CHARTER.md`）の範囲で、次に何を計算するかまで決めて進めます。ほかの project は上の安全網のままです。

- charter で認めた境界条件・数値解法と project 内のシミュレータ改修は agent が選びます。パッチとビルド手順を保存し、
  project 専用の版を別の実行ファイルとして登録します。研究モードでは入力が同じでも、記録された実行ファイルの
  ハッシュが異なるものを比較できます。片方でもハッシュが不明なら従来どおり重複として扱います。
- **起きるとき**: 完了・失敗して記録の無い run（待ち時間なし。人の run も解析する。人が claim した run は除く）、早期点検（auto の run が
  起動から `early_check_min` 分たっても進捗が動かない。job ごとに 1 回）、計画（auto の run が待機・実行中でない、または
  `research/PLAN.md` の「## 次の実験」に項目がある。自律の枠に残りがあり、前の計画から `plan_min_hours` 以上）、週の振り返り
  （`weekly`）、人の書き込み（`research/INBOX.md` に「済 T…」の付いていない行があり、前回から変わった）、人が足した run と記録
  （`people`。期間中に hub-auto でない作成者が作った run と、期間中の日付で `[research]`・`[auto]` の付かない `LOG.md` の見出しのうち、
  前の prompt に出していないもの。最終報告の後は起こさない）、結び付けた論文の BRIEF の変更。
  期間の終わり方は下の「期間の段と終わり方」。1 日の agent の時間が `agent_minutes_per_day` に達したら、翌日まで起こしません。
  状態は `auto/research/NAME.json` にあります。指示は `templates/auto_research.md` です。
- **obsops project**（`obsops.toml`、観測データの解析）: 研究モードでだけ扱います。tick は `obso sync` と
  `obso list --brief --json` で run を見て、agent は `obso run ... --slurm` で解析 job を投入します（`[analysis]` の上限。
  `hub auto submit`・`propose --run`・`cancel-own` は断る）。`obso run` に作成者の記録が無いので、`why` が `[research` で始まる run を
  auto の run、ほかを人の run とみなします。解析 job は研究の週・期間の枠に数え（終わった job は run の manifest の開始と終了から、
  ほかは cores × walltime）、自律の枠・期間の終わり・投入の hold に当たると shim が拒否します。指示は `templates/auto_research.md` の
  `<!-- tool:obso -->` の区間が runops の区間の代わりに入ります。早期点検はしません（進捗の記録が無い）。
- **tick の間に起こす（`wake_min`）**: `[research.NAME]` に `wake_min = 5` と書くと、ループは tick を待つ間、その分数ごとに `squeue` を見て、
  auto が投入したその project の job が queue から抜けていたら、その project だけの tick をすぐに回します（`loop.log` に `wake: NAME: RUN (job N) left the queue`、
  台帳に `wake`）。全体の tick の予定は動かしません。同じ job で起こすのは 3 回までで、`squeue` が答えないときは起こさず、次の全体の tick に任せます。
  書かなければ（0）、完了した run は次の全体の tick（`interval_min`）で渡ります。
- **点検（`review_hours`、既定 24）**: 研究の agent は毎回の tick で直前の結果と次の 1 本に目が向くので、研究全体の向きのずれ
  （目的の範囲の一部しか計算していない、系列の中で設定が揃っていない、同じ点の確認が続く、高い計算が期間の終わりに残る など）を
  二つの仕組みで拾います。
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
- **聞き役（`directions_hours`、既定 72）**: 研究の agent は charter の判定を満たす方向に進み、変わった観察を「限界」として書いて
  先へ進みやすいので、「ここまでの結果を見て、この先どこへ進むと面白い成果になるか」を経緯を持たない読み手に聞きます
  （`templates/auto_directions.md`）。前に聞いてから `directions_hours` 時間たち、`LOG.md` が変わっていれば、研究の agent の前に、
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
    `./hub auto research close NAME` は `mode` を外して安全網に戻し、member の AGENTS.md の研究モードの注記を外します
    （`[research.NAME]` は期間の記録として残ります。最終報告の前に閉じるなら `--force`）。どちらも tick が動いていないときだけ実行できます。
- **論文との結び付け（`paper`、書く役）**: `[research.NAME]` に `paper = "<paperops project の絶対 path>"` と書くと、4 つ目の役
  「書く役」が加わります。`paper_hours`（既定 72）ごとに `LOG.md` が変わっていれば、研究の agent の後に、runner を論文の directory で
  起こします（書けるのは論文だけ。指示は `templates/auto_paper.md`）。書く役は project の記録を読み、論文の `BRIEF.md`
  （主張 1 文、主要な発見、載せないもの、図の割り当て、これから要る計算）と論文の `LOG.md` を書き、hub auto が論文の repository に
  commit します。BRIEF が変わると、研究の agent は次の tick で `brief` として読み、「これから要る計算」の各行に採る・採らないを
  LOG に答えて計画に並べます（`templates/auto_research.md` の 9 節）。BRIEF の状態が `approved` なら、書く役は主張を変えず
  「未決」に案を書きます。最終報告の後にもう 1 回、書く役が BRIEF を期間の終わりの状態にします。本文と図はこの版では書きません。
  研究の agent は毎回 `research/RESULTS.md`（いまの答えの表: 採用している値、系列の設定、使わなくなった値）も書き直します。
  時間は `agent_minutes_per_day` に数え、台帳に `paper` を残します。`paper_hours = 0` で止まります。
- **reader（読み取りだけの役のモデル）**: 研究モードの役は、実験（解析・計画・投入）と書く役が `[auto] runner`、点検と聞き役は reader が
  受け持ちます。reader は `auto/config.toml` の `[readers.NAME]` に書き、`review_readers`・`directions_readers` で名前を並べます
  （省略すると runner そのものである reader `codex` だけ）。
  - `kind = "codex"`: runner を `--sandbox read-only` で呼びます。`args` で別のモデルにできます。
  - `kind = "claude"`: `claude -p` を Read・Grep・Glob だけ許して呼びます（`args = ["--model", "opus"]` など）。
  - `kind = "agy"`: `agy -p`（Antigravity、Gemini）。読み取り専用にできないので、project の記録（最上位の文書、`research/`、`analysis/`、
    `notes/`。3 MB を超える file、`.h5` などの出力、`logs/` を除く）の写しを tick の directory に作ってその中で動かし、終わったら消します。
  - `command`（既定は `claude`、`agy`、runner）、`args`、`timeout_min`（既定は `[auto] reader_timeout_min`、45）を書けます。
  - command が PATH に無い reader は飛ばします。失敗した reader（未契約や未ログイン、利用上限、時間切れ、答えが決めた形でない）は
    `[auto] reader_retry_hours`（既定 6）の間飛ばし、その役は残りの reader で進めます（`auto/readers.json`、台帳に `reader`）。
    `./hub auto readers` で reader ごとの呼び方・状態・使う役を見られ、`./hub auto readers --check [NAME...]` は各 reader に 1 語だけ
    答えさせて、通れば飛ばす印を外します。`./hub auto status` には、飛ばしている reader があるときに `readers:` の行が出ます。
- **投入（gate）**: `hub auto submit RUN... --kind research|smoke [--smoke RUN]`（継続は `--kind continue`）。次を確かめます。
  - 研究モードの project で、hub-auto が作った run であること。
  - 入力が `[research.NAME.fixed]` の値と一致すること。ほかの key は agent が決めます（0.6 までの `free` と
    `[research.NAME.ranges]` は廃止しました。書いてあると、その project は消すまで飛ばされます）。
    `base_run` が空のあいだは smoke だけが通り、run の simulator は基準 run と同じものに限ります。
  - why に「Q<番号>」「予想」「判定」があること（smoke は「Q<番号>」と「確かめる」）。smoke は tag `smoke` を持ち、`smoke_core_h` 以下。
  - `smoke_core_h` を超える research・derive の run は、`--smoke RUN` で、完了し tag `smoke` を持ち、hub-auto の note
    「smoke 合格: …」がある run を名指しすること。
  - 1 本（`per_run_core_h`）、1 回の tick（`per_tick_core_h`）、partition（`partitions`）、この project の同時コア（`max_cores`）。
  - 自律の枠: auto 自身の投入（continue・derive・branch・research・smoke）は、直近 `window_days` 日で `autonomy × week_core_h`、
    期間で `autonomy × term_core_h` まで。超える分は `hub auto propose --run RUN` で提案になり、人が `./hub auto approve N` で投入します。
    承認した提案は自律の枠には数えず、project の `week_core_h`・`term_core_h` には数えます。
  - auto 全体の週の合計・partition・同時コア・show_my_time の下限も今どおりかかります。安全網の「auto の継続は `max_auto_chain` 回まで」は
    研究モードの project にはかけません（継続を重ねるのが普通で、週・期間・1 本の枠が量を抑えます）。
- **取り消し**: `hub auto cancel-own RUN... --why TEXT` は、hub-auto が作って待機・実行中の run だけを止めます（台帳に残る）。
- **charter と枠の保護**: 研究モードの agent の前後で `auto/config.toml` と charter を比べ、変わっていれば元に戻して hub auto を
  pause し、報告に出します（変わった方は `auto/ticks/ID/NAME.changed.*` に残る）。agent の実行中に変わると、その後の投入はすべて
  拒否されます。**人がこの 2 つを直すときは、先に `./hub auto pause --wait`（tick と agent が終わるまで待って戻る。`pause` だけでは動いている agent を待たない）、直したら `resume`。**
- **人の command**: `./hub auto research finish|extend|close NAME`（上の「期間の段と終わり方」）、`./hub auto research init NAME`（`research/CHARTER.md` の雛形、`PLAN.md`、`INBOX.md`、`weekly/` を作る。
  既にある file は上書きしない。member の AGENTS.md に研究モードの注記を足す）、`./hub auto research status NAME`、
  `./hub auto tell NAME "..."`（INBOX に日付付きの 1 行を足す）。`./hub auto status` と `usage` に研究モードの行が出ます。
- `./hub auto enable NAME` をやり直しても `mode` は残ります。研究モードをやめるには `mode` の行を消します。

| file（`auto/` の下） | 中身 |
|---|---|
| `config.toml` | 間隔、予算、解析 job の枠、継続で変えてよい job の key、対象の project（`enable`・`disable` が書き換える） |
| `control.json` | 人の指示（run・paused・stopped、`now`、`kick`）。ループは `POLL`（10 秒）ごとに読む |
| `heartbeat.json` | ループの host・pid・状態。`status` はこれと `loop.lock` の flock から生死を判断する |
| `ledger.jsonl` | 投入（planned → submit / submit-failed）、解析 job、提案、defer、release、取り消し、tick と agent の要約、人の claim・hold とその期限切れ |
| `claims/`、`holds.json`、`proposals/` | 予約（期限付き）、触らせない対象、提案 |
| `research/NAME.json` | 研究モードの project の状態（前の計画、週の振り返り、INBOX の hash、日ごとの agent の時間、早期点検した job、agent に見せた人の run と LOG の見出し） |
| `reports/`、`ticks/`、`loop.log` | tick ごとの報告、tick の作業 file（`keep_tick_days` 日で消える）、ループのログ |

止める・再開する command は `auto/control.json` を書くだけなので、どの ssh session・login node からでも効きます。
`./hub auto pause` は書いたらすぐ戻り、動いている agent はそのまま最後まで動きます。`./hub auto pause --wait` は、tick と agent が
終わり、ループが paused と答えるまで待ってから戻ります（何を待っているかを 1 行ずつ出す。Ctrl-C で待つのをやめても pause は残る）。
charter や `auto/config.toml` を直す前、`.hub/runtime/` を入れ替える前に使います。
`/LARGE0`・`/LARGE1` の flock は login node をまたぐため、別の node から `start` してもループは 2 つになりません。
ループの process が別の node で固まったとき（`status` が HUNG と出す）だけは、その node で `./hub auto stop --force` が要ります。

## hubops の更新

`./hub update` は各 project の runops の更新です。hubops の更新は次を使います。

```bash
uvx --refresh hubops init /path/to/hub                                              # PyPI の最新 release
uvx --refresh --from git+https://github.com/Nkzono99/hubops hubops init /path/to/hub   # main の最新
```

この再初期化は `uvx` 方式で作った hub が対象です。clone 方式は、その repository で `git pull` します。どちらの方式でも、既存の `AGENTS.md`・`CLAUDE.md`・member 用の規則・追加済み project・論文・記録は上書きしません。新しいテンプレートの規則が必要なときは、エージェントが利用者の規則と照合して反映します。
