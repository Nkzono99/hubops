# research hub

複数の project を 1 か所から見て、作業を振り分けるための入口。ここ自体は project ではなく、各 project は
`projects/<名前>/` か `projects/<グループ>/<名前>/` に symlink で並ぶ（グループは並べ方だけで、project は hub 全体で
1 つの名前で呼ぶ）。project は 2 種類ある。simulation を回す runops project（`runops.toml`、コマンドは `runo`）と、
衛星観測データを解析する obsops project（`obsops.toml`、コマンドは `obso`。下の表の simulator 列は `obsops`）。

| dir | simulator | 内容 |
|---|---|---|

表の「内容」は目的を 1 行で書く。経緯と現状は project の `LOG.md` に置く。project を加える・作る依頼
（project がまだ無いときを含む）は `projects/README.md` の手順で agent が行う。人が行う準備は hub の `init` と agent の起動までである。

## 作業の進め方

- **project を決めてから動く。** run を変える依頼で project が分からなければ、`./hub list` で状況を見せて対象を確かめる。
- **project の中で作業する。** `runo` は cwd から `runops.toml` を、`obso` は `obsops.toml` を探すので、`cd <dir>` してから使う。
  初めての project では `<dir>/AGENTS.md` と `runo context`（obsops project は `obso context`）を読み、その進め方に従う。
- **記録は project に置く。** run の観察、結論、知見はその project の `runo note`（`obso note`）・`LOG.md`・`notes/`、
  obsops project では topic の `analysis/<topic>/README.md` に書く。
  run id は project ごとの番号なので、別 project の run は path で参照する。
- **project と hub の記録は確認なしで commit する。** git repository の project と hub では、一区切りごとに自分が変えた
  file だけを commit する（他の agent が同時に作業している。hub auto の agent が書いたものと hub の `auto/` の記録は
  hub auto が commit する）。計算の出力と大きな file は `.gitignore` で外す。push は依頼されたときだけ（origin が private で
  確認なしの push を決めた hub は、この文と `auto/config.toml` の `push_after_commit` を替える）。
- **覚えておくことは file に書く。** ユーザーの指摘と決めたことは理由と日付を添えてその場所（hub・project・論文）の `LOG.md` に、
  毎回効く規則はこの file に、この hub に固有の環境の事実と手順は `docs/` に書く。agent の memory 機能は Codex と Claude で
  共有されないので使わない。
- **hubops の skill に足りない手順は、ローカルルール（`./hub rules add`、`.hub/rules/README.md`）に書く。** agent が作るのは
  回避（workaround）だけで、作ったら報告する。聞くこと・枠・承認にかかるものは、ユーザーの言葉があるときだけ作る。
- **外したもの（`archive/`・`deferred/`、`./hub shelf`）は名指しされたときだけ扱う。** 読むのはその場所のままでよい。
  run を投入・継続するなら先に `./hub restore` する（外したままだと sync・status・auto に出ない）。
- **hub の file から project・論文の中の file を指すときは、実体の絶対 path で書く。** `projects/<name>/…` の
  link は `./hub archive`・`defer`・`move` で動く。
- **戻せる判断は agent が決めて報告する。** 解析の方法と図、LOG・note・解析 README の結論、報告の書き方、
  agent が推奨を出せる選択は、推奨で進め、報告の最後に決めたことを 1 行ずつ示す。理由と採らなかった案は `LOG.md` に
  書く。聞くのは、確認が要る simulation の投入、push・release・削除、投稿の論文の主張に関わる変更、
  事前の分岐に無い結果、依頼と入力の値の食い違い（報告に書くだけでは読まれない）。
- **run は、それが答える論文の区分に従う。** 区分は下の「論文」の表にある。どの論文のための run かは `why` に書く。
  投稿の論文のための run は確認を省かない。進捗の論文のための run と、どの論文にも使わない run では、主張の柱に
  要らない定常・収束・seed の確認は計算せず、`LOG.md` に「投稿前」として残す。
- **事前に決めた分岐は、結果が出たら実行する。** 「こうなったらこうする」を、run を作るときは `why` に、投入の確認の
  ときは `runo note` に書く。結果が条件に当たったら、解析・LOG・進捗の論文の更新までは聞かずに進める。分岐に
  simulation が要るなら、親の run の投入確認で条件と core-h の上限も見せ、承認されたら
  `runo note RUN "分岐（承認 YYYY-MM-DD、上限 N core-h）: <条件と投入するもの>"` を残す。条件に当たり、見積もりが上限以内なら
  確認せずに投入して報告する（session が先に終われば、hub auto がこの note を読んで投入する）。当否がはっきりしないときと、
  上限を超えるときは聞く。
- **job や CI を待つ間は、結果に依らない作業を先に進める。** 確認を繰り返すだけにせず、結果がどう出ても要るもの
  （解析 script、記録の下書き、依頼の独立した部分）に着手する。走っている job が読む file と CI 中の branch は
  変えず、依頼に無い作業は足さない。進めるものが無ければ待つだけでよい。

全体の進捗は `./hub sync` → `./hub status` で答える（途中経過は `./hub status --peek` で確認する）。
一覧は `./hub list`、各 project の入口は `./hub context`、コマンドは `./hub help` と `./hub auto help` で確認する。

## 論文

`papers/` には paperops project（論文 1 本を書く repository）への symlink を置く。hub が受け持つのは、論文と、
その結果の出どころである project との間の受け渡しである。

| dir | source | 内容 |
|---|---|---|

表は手で更新し、「内容」は「区分: 投稿。」か「区分: 進捗。」で始まる 1 行にする。区分・題目・source の正本は論文の `paper.toml`。
論文を加える・外す手順は `papers/README.md`。

- **論文の作業は論文の中で行う。** `cd papers/<name>` し、その `AGENTS.md` と `pops context` に従う。主張・図・本文の
  決定は論文の `LOG.md` と `BRIEF.md` に書く。
- **論文には区分がある。** 論文の `paper.toml` の `[paper] track` が決める。
  - **投稿**（`submission`）: 投稿を目指して書く論文。主張・発見・載せないもの、それに関わる本文の変更は、推奨案を添えて
    著者に見せ、答えを待つ。結果が予想に答えたら、答え合わせを提案する。確認は省かない。
  - **進捗**（`progress`）: 進捗を、投稿を意識した論文の形でまとめておく論文。推奨案は agent が反映し、論文の `LOG.md` に
    変えたこと・理由・採らなかった案を残して報告する。答え合わせは原稿の更新まで進め、定常性や収束などの上乗せの
    確認は BRIEF の「これから要る計算」に「投稿前」として積む。
    BRIEF の状態が `approved` のときは、主張・発見・載せないものを変える案だけ、反映の前に著者に確認する
    （`approved` は著者が主張を固定した状態で、区分より優先する）。

  論文を加えるときに区分を決める（分からなければ聞く）。投稿すると決めたら `submission` に替え、積んだ確認を BRIEF に
  並べて見せる。どちらの区分でも、simulation の投入、push、release は事前に確認する。
- **論文が求める計算は、hub が source の project へ運ぶ。** `pops context` の「残っている予想」や図に足りない解析が出たら、
  source の project で計画を作り、論文のどの発見・図のためかを添えて投入を確認する。source の `LOG.md` には
  依頼元の論文を path で書く。source の結果が予想に答えたら、区分に従って答え合わせにつなぐ。
- **並列作業の単位は、図 1 枚（`figures/<name>/`）と節 1 つ（`manuscript/sections/` の file）。** `BRIEF.md`、
  `numbers.tex`、`refs.bib` を同時に書く agent は 1 つにする。

## 開発（codes）

`codes/` の repository は `./hub codes add` で加え、変更ごとに `./hub codes worktree` で切る worktree で開発する。commit は
確認なしで行い、push・PR・merge・release は依頼に含まれるときだけ行う。project が build する source は進む `main` でなく
`codes/` の固定の worktree を指す。merge したら `./hub codes tidy` で worktree を消し main を進める（`codes/README.md`）。

## 自動運用（hub auto）

hub auto は対象 project を定期的に同期し、未記録の run を解析する。通常は runops の継続・小規模な派生・
承認済みの分岐を週の予算内で投入する。

- **対象は人が決める。** `./hub auto enable NAME` / `disable NAME`。obsops は研究モード専用で、先に
  `mode = "research"` と `[research.NAME]` を設定する。人が作る obsops の run の `why` は `[research` で始めない。
- **auto の枠内の投入は承認済み。** 有効な project で `hub auto submit` の検査（`auto/config.toml` の予算、継続の条件、
  重複、承認済みの分岐の上限）を通った投入は、事前確認の規則の例外とする。枠を超えるものは提案に積まれ、
  `./hub auto approve N` で投入する。
- **作業 agent は auto の予約を避け、自分の予約は最小にする。** `./hub status` と `./hub auto status` に出る claim の run には
  触らない。急ぐなら `./hub auto release PROJECT/RUN`。run を作った直後にまとめて claim しない。auto に解析を誤られそうな
  run は、claim ではなく `why` か `runo note` に解析の手順（使う script・README・注意する列）を書く。claim は、この session で
  自分が記録する run だけに `--why` を付けて使う。
- **hold は理由を付けて、範囲を選ぶ。** 方針を変えた系列で古い入力からの投入だけを止めるなら
  `./hub auto hold TARGET --submits-only --why ...`（解析は続く）。auto に一切触らせないなら `--submits-only` なし。
- **研究モードの project は agent が進め、人も run と解析を足せる。** `auto/config.toml` で `mode = "research"` の
  project は、agent が `research/CHARTER.md`（人が書く）と `[research.NAME]` の枠の中で次の計算まで決め、研究の gate を通った
  投入は承認済みとする。人の session もほかの project と同じ規則で run を作って投入し、解析してよい（研究の枠には数えない）。
  run の `why` に答える問いを、結果は `LOG.md` に `[research]` を付けない日付入りの見出しで書くと、agent が次の tick で読んで計画と
  `research/RESULTS.md` に取り込む。`research/PLAN.md` と `RESULTS.md` への注文は `./hub auto tell NAME "..."`
  （`research/INBOX.md`）に書き、agent を止めたいときだけ `./hub auto hold NAME --why ...` する。charter と
  `auto/config.toml` を直すのは `./hub auto pause --wait` の後で、直したら `resume`（agent が動いている間の変更は戻される）。役の分担と設定は
  <https://github.com/Nkzono99/hubops/blob/main/docs/research-mode.md>。
- **止める・再開する**: `./hub auto pause [--now] [--wait]`、`resume`、`stop [--now]`。どの ssh session・login node からでも効く。

## Skills

hub の session に載る skill は hub 自身のもの（`hub-slides` など）だけで、project と論文の skill はそれぞれの
directory にある。project・論文に `cd` して作業するとき、session の一覧に無い skill は
`<dir>/.claude/skills/<名前>/SKILL.md` を読んで使う。
