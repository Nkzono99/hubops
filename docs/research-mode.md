# 研究モード

hub auto の研究モードでは、指定した project で、auto の agent が「次に何を計算するか」まで決めて研究を進めます。
人が書いた charter（`research/CHARTER.md`）と、`auto/config.toml` の計算資源の枠の中で動きます。

2026-11-28 から試験運用し（2026-12-05 からは 2 つの project）、2026-12-13 に正式な機能にしました。
研究モードにしない project は、これまでどおり hub auto の安全網（取りこぼした run の解析と、小さい継続・派生）のままです。
仕組みと設定の値の一覧は [コマンド・運用リファレンス](reference.md) の「研究モード」にあります。この文書は始め方と運用の注意です。

## 安全網の auto との違い

| | 安全網の auto | 研究モード |
|---|---|---|
| 研究を主に進めるもの | 人の対話 session | auto の agent |
| agent が起きるとき | 完了から `quiet_hours` たっても記録の無い run があるとき | run の完了（自分の run も人の run もすぐ）、計画の空き、週の振り返り、人の書き込み、人が足した run と記録、点検 |
| 次の run | 継続、小さい派生、承認済みの分岐。新しい問いは提案に回す | charter の範囲で agent が設計して投入する |
| 予算 | auto 全体の週の枠 | project ごとの週の枠と期間の総額（auto 全体の枠の内訳に入る） |
| 人がすること | run ごとの記録と判断 | charter を書く。論文の BRIEF と週報を読み、必要なら INBOX で伝える。自分でも run と解析を足せる。期間の後に延長か終了を決める |

同じループ、gate、台帳、`pause`・`stop`・`hold` の上に載せてあるので、止め方と予算の数え方は安全網と同じです。

## 始め方

1. **project を決める。** 研究は agent が進めるので、問いと予算を agent に任せられる project を選びます
   （新しく作るなら `./hub new`）。人も同じ project で run と解析を足せます（下の「人がすること」）。
   基準になる run を 1 本、対話の session で smoke として通しておきます。
2. **雛形を作る。** `./hub auto research init NAME` が `research/CHARTER.md`・`PLAN.md`・`INBOX.md`・`weekly/` を作ります
   （既にある file は上書きしません）。
3. **charter を書く。** 「必須」の節（問いを決める固定値、agent が決めないこと）だけを gate と人が守り、ほかは目安として、
   agent が根拠を LOG に書けば直してよい形にします。固定する条件を細かく縛るほど、agent は格子や箱を決められず、
   自律にする意味が薄れます。条件を変えた比較が研究の中身の project（重力・粒径・硬さを変える DEM など）では、固定値を
   置かず（`[research.NAME.fixed]` を書かない）、必須の節には「何を対象にし、結論をどの値に直して書くか」だけを書けます。
   そのとき gate が照らすのは予算と記録（why、smoke の合格）です。
   終わり方は「問いの判定を満たしたら終える」にしないでください（下の「試行で分かったこと」）。
4. **枠を書く。** `auto/config.toml` に `[projects.NAME]` の `mode = "research"` と `[research.NAME]` を足します（雛形の
   `templates/auto_config.toml` のコメント）。固定値は `[research.NAME.fixed]` に置き、gate が run の入力と照合します。
   ほかの key は agent が決めます。
5. **有効にする。** `./hub auto enable NAME` の後、ループが動いていなければ `./hub auto start`。

## obsops project（解析だけの研究）

観測データの解析（obsops、`obso`）の project も研究モードにできます（研究モードでだけ。安全網の auto は runops 向けです）。
シミュレーションの run は無く、agent は `obso run ... --slurm` で解析 job を投入し、hub auto はそれを研究の枠に数えます。

- **枠**: `[analysis]` の 1 本の上限（partition、コア、時間）に加え、研究の週・期間の枠と `autonomy` が解析 job に効きます。
  終わった job は run の manifest の開始と終了から、走っている job は cores × walltime で数えます。`per_run_core_h` と
  `partitions` は必須の key なので、解析の上限に合わせて書きます。`smoke_core_h` と `[research.NAME.fixed]` は使いません。
- **auto の run と人の run**: `obso run` には作成者の記録が無いので、`why` が `[research` で始まる run を auto の run とみなします。
  人が足す run の `why` はそう始めないでください。
- **charter**: 必須の節に、新しいデータ製品を作る処理（全期間の fit など）とデータの取得を agent が決めないこと、
  投稿の論文に関わる解析の扱いを書きます。人に回す計算は `hub auto propose --core-h` で提案に積まれます。

## 論文と結び付ける

研究には、試行錯誤と、結果を論文にまとめる過程があります。研究の agent が書く LOG・PLAN・週報は試行の記録で、
「何を主張するか」「何を載せないか」「主張に要る計算はどれか」を書く場所がありません。`[research.NAME]` に
`paper = "<paperops project の絶対 path>"` と書くと、別の agent（書く役）が project の記録から論文の `BRIEF.md` を書き、
研究の agent は BRIEF の「これから要る計算」を読んで計画に並べます。

- 論文は `pops init --track progress --source <project>` で作っておきます。最初から付けても、結果が出てから付けても構いません。
  書く役は、手元の結果で言える主張を選びます。
- 人が進み具合を見る入口は BRIEF です。主張 1 文と「載せないもの」を読めば向きが分かり、直したいところは BRIEF に直接書けます
  （書く役は次の回に、人の変更を著者の判断として読みます）。主張を固定したいときは BRIEF の状態を `approved` にします。
- 書く役は実験の経緯を持ちません。経緯を持たない読み手が読めるように、研究の agent は `research/RESULTS.md`（いまの答えの表）を
  保ちます。
- 書く役が書くのは BRIEF までです。本文と図は、対話の session で paper-* の skill を使って書きます。

## 期間の終わり

期間の最後の 3 日は収束（新しい線を開かない）で、期間が終わるか、agent が終わりを申告する（`hub auto finish`）か、
人が切り上げる（`./hub auto research finish NAME --why ...`）と、投入が止まり、自分の run が片付いてから最終報告
（`research/REPORT.md`）が出ます。その後は `./hub auto status` に `decide: … extend | close` と出るので、報告と論文の BRIEF を読んで
決めます。延長は `./hub auto research extend NAME --end DATE [--term CORE_H]`、終えるなら `./hub auto research close NAME`
（安全網に戻ります）。どちらも先に `./hub auto pause --wait` します。

## 自律の割合を段階で上げる

`autonomy` は、週と期間の枠のうち agent が自分の判断で投入できる割合です。超える計画は提案に積まれ、人が
`./hub auto approve N` か `reject N` で決めます。

- 最初の 1 週は `autonomy = 0.3`（簡易自律）にして、投入の判断の当たり外れを週報と提案で見ます。
  提案だけの段階を置かず、実際に使える枠を少なめに渡すのは、投入の判断そのものの実績を見るためです。
- 問題が無ければ 2 週目から 1.0 に上げます（間に 0.6 などを挟んでもよい）。
- `autonomy`・枠の値・charter を変えるときは、先に `./hub auto pause --wait` を実行します。`pause` だけでは動いている agent の
  終了を待たずに戻るので、`--wait` で tick と agent が終わるまで待ってから編集し、`./hub auto resume` します。
  agent が動いている間に変わると、hub は元に戻して pause します。

## 人がすること

- **BRIEF と週報を読む。** 論文を結び付けていれば、その `BRIEF.md` がいまの主張です。`research/weekly/` に週ごとの振り返り
  （問いごとの進展、使った計算、次の週の配分）、`research/RESULTS.md` にいまの答えの表が出ます。
- **伝えたいことは INBOX に書く。** `./hub auto tell NAME "..."` で 1 行足すと、次の tick で agent が読み、LOG に対応を書きます。
- **自分でも実験と解析を足せる。** 研究モードの project でも、対話の session でほかの project と同じように `runo` で run を作って
  投入し、解析できます（投入の確認は hub の規則どおり。研究の枠には数えません）。agent に伝わるように、run の `why` に答える問いを、
  結果は `LOG.md` に `[research]` を付けない日付入りの見出しで書きます。agent は次の tick で人の新しい run と見出しを読み
  （起きる理由 `people`）、PLAN（同じ計算を積まない）、`research/RESULTS.md`、board に取り込み、LOG に対応を書きます。
  - 人の run も、完了して記録が無ければ agent が自分の run と同じように解析します。要る追加の解析は人が後から足します。
    自分で最初から書くなら `./hub auto claim NAME/RUN --why ...`。agent は人の run を継続・再投入・取り消ししません。
  - `research/PLAN.md` と `RESULTS.md` は agent が毎回書き直すので、直したいことは INBOX に書きます。board の行は足してよく、
    agent は人の行を消しません。
  - agent を止めたいときだけ hold します（下の「止める」）。
- **止める。** `./hub auto hold NAME --why ...`（この project だけ）、`./hub auto pause`（ループ全体）。
  投入済みの job は止まりません。止めるなら `./hub auto cancel`。

## 守り

- **gate**: 固定値との照合、run の why の「Q」「予想」「判定」、smoke の合格の記録、1 本・1 回の tick・週・期間・同時コアの上限。
  gate の判定は値と記録の有無だけで、別の agent の査読の合否は投入の条件にしていません（agent の査読は合否の判定に使えるほど
  安定していなかったため）。
- **charter と枠の改変の検出**: tick の前後で charter と `auto/config.toml` を比べ、変わっていれば戻して pause します。
- **向きのずれ**: 次の一手を決める tick で、agent が PLAN の「## 点検」を決まった観点で書き直します。加えて `review_hours`
  ごとに、経緯を持たない別の agent が読み取りだけで研究を点検し、研究の agent が各項目に採る・採らないを答えます。
- **面白い方向**: `directions_hours` ごとに、経緯を持たない聞き役（複数のモデル）に「この先どこへ進むと面白い成果になるか」を
  同じ問いで別々に聞き、研究の agent が各項目に答えて PLAN の「面白くなりそうな線」に入れます。点検と聞き役に使うモデルは
  `[readers.NAME]` で選び、使えないモデルは飛ばします（実験は runner のまま）。
- **費用**: `agent_minutes_per_day`（agent の 1 日の時間）、`pause_after_failures`（失敗が続いたら自分で pause）。

## 試行で分かったこと（2026-11-28〜）

- **smoke の上限は実際の smoke の大きさに合わせる。** `smoke_core_h` が小さすぎると、agent は上限に合わせて粒子数や格子を
  落とした smoke を作り、本計算もその設定のまま走りがちでした（20 → 60 core-h に上げた）。
- **渡した枠はほぼ使われる。** 簡易自律の 1 週で、自律の枠（週 1,500 core-h）のほぼ全部が使われました。`per_tick_core_h` で
  1 回の判断で使える量を抑えておくと、週の初めに使い切りません。
- **外から指示しなくても向きを直せるようにする。** 3 日目には、目的の範囲の一部しか計算していない、系列の中で設定が揃って
  いない、同じ点の確認が続く、といったずれが出ました。INBOX で指示する代わりに、上の「点検」をループの中に入れています。
- **queue を見て起こす（`wake_min`）。** 自分の job が終わるたびに tick を待つと、1 日の試行回数が減ります。`wake_min = 5` で、
  job が queue から抜けたらその project だけの tick をすぐ回します。
- **1 本と smoke の上限が小さいと、大きい計算に進めない（2026-12-04）。** 目的の範囲の大きい側（大きい物体、3D）は 1 本と smoke の
  見積もりが上限を超え、7 日目でも小さい側だけを測っていました。提案に積まれることもなく、上限に収まる確認が続きます。
  目的の範囲でいちばん大きい計算とその smoke の見積もりを先に出し、`per_run_core_h`・`smoke_core_h` をそれに合わせます
  （800 → 2,000、60 → 250 core-h に上げた）。`per_tick_core_h` が 1 本の上限より小さいと、1 本の上限は効きません。
- **終わり方を「判定を満たしたら終える」にしない（2026-12-04）。** charter の終わり方が「すべての問いに判定どおりの答えが出たら
  終える」だと、agent は判定を満たす確認に寄ります。「目的に答える絵（曲線と幅、機構、近似に頼る範囲）が描けたら終える。
  判定は進み具合の目安」に替えました。`research init` の雛形もこの形です。
- **面白い方向は、聞けば出る（2026-12-04）。** 7 日目の研究は charter の判定に沿って確認を重ねていて、PLAN に新しい方向が
  ほとんどありませんでした。同じ project を経緯を持たない 3 つのモデル（実験と同じモデルを含む）に読ませ、「この先どこへ進むと
  面白い成果になるか」とだけ聞くと、どれも PLAN に無い方向を根拠の数値つきで挙げ、うち数件は 3 つとも一致しました。
  足りなかったのはモデルの力より聞く場面だったので、上の「聞き役」をループに入れ、点検と聞き役のモデルを選べるようにしています。
