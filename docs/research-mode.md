# 研究モード

研究モードでは、エージェントが次の実験や解析を計画し、結果を記録します。
利用者は研究の目的と変更できない条件を `research/CHARTER.md`（charter）に書き、
期間と計算資源の上限を hub の `auto/config.toml` に設定します。

## 通常の自動運用（安全網）との違い

| 項目 | 安全網 | 研究モード |
|---|---|---|
| 対象 | runops | runops、obsops |
| 未記録の run | 完了・失敗から `quiet_hours` が経過したら解析 | 期間開始前に終了した run を除き、待ち時間なしで解析 |
| 次の計算 | 継続、小規模な派生、承認済みの分岐 | charter の範囲でエージェントが次の問いと計算を決める |
| 計算資源 | hub auto 全体の予算と各 project の設定 | 週と研究期間の予算を project ごとに設定し、自動投入できる割合を指定 |
| 利用者の判断 | 提案や質問に答える | 週報と結果を確認し、方針を伝える。最終報告を読んで延長か終了を決める |

定期処理の 1 回を tick と呼びます。起動条件や投入前の検査（gate）は
[コマンド・運用リファレンス](reference.md#研究モード) にあります。

## 始め方

以下のコマンドは hub の直下で実行します。`NAME` はグループ名を含まない project 名です。
ループが動いている場合は、charter や設定の編集前に `./hub auto pause --wait` で tick とエージェントの終了を待ちます。

1. **対象を選びます。** `./hub list` で登録済みの project を確認します。runops では、本計算の前に短い試験計算（smoke）で
   入力と出力を確認し、基準にする run の ID を控えます。obsops の手順の違いは次の節にあります。
2. **雛形を作ります。** `./hub auto research init NAME` は project に `research/CHARTER.md`、`PLAN.md`、
   `INBOX.md`、`weekly/` を作ります。既存のファイルは保持されます。project の `AGENTS.md` には研究モードの注記が入ります。
3. **目的と終了条件を書きます。** charter の「必須」の節には、対象を決める条件と人に判断を戻す事項を書きます。
   各問いの判定基準は進捗の目安です。例えば粒径の影響を調べる場合、終了条件には、どの粒径範囲で傾向を示すか、
   推定の幅や近似の影響をどう示すかまで書きます。
4. **設定ファイルを用意します。** `research init` は `auto/config.toml` を作りません。ファイルがなければ
   次の手順で[設定の雛形](../templates/auto_config.toml)をコピーします。既存の設定があればそのファイルを編集します。

   ```bash
   mkdir -p auto
   cp -n "$(dirname "$(readlink -f ./hub)")/templates/auto_config.toml" auto/config.toml
   ```

5. **研究モードを指定します。** `[projects.NAME]` に `mode = "research"` を書き、`[research.NAME]` に
   `start`、`end`（ともに YYYY-MM-DD）、`partitions`、`week_core_h`、`term_core_h`、`per_run_core_h` を設定します。
   `[budget]` と `[analysis]` のパーティション名や上限も、利用環境に合わせてください。
   runops の `base_run` には基準 run の ID を指定します。省略すると、新規の研究計算は smoke に限られます。
6. **設定を確認して開始します。** `./hub auto enable NAME` で有効にし、`./hub auto research status NAME` で研究期間の進み具合と予算を確認します。
   `enable` は `mode` を保持し、継続・派生などの設定を引数に従って書き直します。
   新しく起動するには `./hub auto start`、一時停止したループを再開するには `./hub auto resume` を使います。

runops の入力で固定する値は `[research.NAME.fixed]` に指定します。gate は指定されたキーを入力と照合します。
粒径や重力など、比較のために変える値はこの表から外します。固定値がなければ表ごと省略できます。

## obsops project（解析だけの研究）

obsops では `obso run ... --slurm` で投入する解析 job が研究予算の対象です。

- **資源の上限**は `[analysis]` のパーティション、コア数、時間で指定します。週と期間の予算に `autonomy` を掛けた上限も適用されます。
  終了した job は manifest の開始・終了時刻から実績を求め、待機中・実行中の job はコア数と制限時間の積で数えます。
  `[research.NAME]` の必須項目 `per_run_core_h` と `partitions` は解析の上限に合わせます。
  `base_run`、`smoke_core_h`、`[research.NAME.fixed]` は解析に使いません。
- **作成者の区別**には `why` を使います。`[research` で始まる run は自動投入として扱うため、人が追加した run にはこの接頭辞を付けません。
- **charter** には、データ取得や全期間の再処理など、人の判断が必要な作業と、投稿論文に関わる解析の扱いを明記します。
  人の判断が必要な計算はエージェントが `hub auto propose` で提案します。

## 論文と結び付ける

`[research.NAME]` に `paper = "<paperops project の絶対 path>"` を指定すると、執筆担当のエージェントが
project の記録から論文の `BRIEF.md` を更新します。研究担当は「これから要る計算」を読み、計画に反映します。

- 進捗用の論文を新規に作る場合は、例えば `pops init ../paper-example --track progress --source projects/example` を実行します。
  研究途中から既存の論文を指定することもできます。
- 主張や「載せないもの」を修正したいときは BRIEF に直接書きます。執筆担当は次回の更新時に著者の変更を優先します。
  主張を固定したいときは BRIEF の状態を `approved` にします。
- 研究担当は、結論と根拠を `research/RESULTS.md`（`findings = true` の project では `./hub findings` の記録）にまとめ、執筆担当が実験の経緯をたどれるようにします。
- 執筆担当が更新するのは論文の `BRIEF.md` と `LOG.md` です。本文と図は対話の session で作成します。

## 期間の終わり

期間の最後の `wrapup_days` 日間（既定 3 日）は、新しい問いを増やさずに結果をまとめます。
期間の満了、エージェントの終了申告、利用者の `./hub auto research finish NAME --why "理由"` のいずれかで自動投入が止まります。
エージェントは自分の run の終了と未記録の結果の整理を待ち、`research/REPORT.md` を作成します。
待つのは `final_wait_days` 日間（既定 2 日）までです。

`./hub auto status` に `decide: … extend | close` が出たら、最終報告と、論文があれば BRIEF を読みます。
`./hub auto pause --wait` の後、次のどちらかを実行し、`./hub auto resume` で再開します。

- 延長する場合は `./hub auto research extend NAME --end DATE [--term CORE_H] [--week CORE_H]` を使います。
- 終了する場合は `./hub auto research close NAME` を使います。runops は安全網に戻り、obsops は自動処理の対象から外れます。

## 計算資源の決め方

`autonomy` は、週と期間の予算のうち、エージェントが自分の判断で投入できる割合です。
例えば `autonomy = 0.3` なら両方の予算の 30% まで、`1.0` なら両方の上限まで自動投入できます。
提案は `./hub auto proposals` で確認し、`./hub auto approve N` または `./hub auto reject N` で判断します。

runops では、対象範囲で最も大きい本計算と、その条件を確認できる smoke のコア数と制限時間を見積もります。

- `per_run_core_h` は本計算 1 本の上限です。`per_tick_core_h` を指定すると、1 回の tick で投入できる合計も制限できます。
  この値が本計算 1 本分を下回ると、その計算は自動投入できません。`0` なら tick ごとの制限はありません。
- `smoke_core_h` は smoke 1 本の上限です。格子や粒子数を減らしても本計算の条件を検証できるか確認してください。
  この上限を超える研究計算には、合格を記録した smoke が必要です。
- 短い job の終了後すぐに次の判断を行いたい場合は、例えば `wake_min = 5` とします。5 分ごとにキューを確認し、
  自動投入した job がキューから抜けたら、その project だけを対象に tick を実行します。

charter や予算を変更するときは、`./hub auto pause --wait` の後で編集し、`./hub auto resume` で再開します。
エージェントの実行中にこの 2 つのファイルを変更すると、hub auto は変更を戻して一時停止します。

## 実験への参加と一時停止

- **BRIEF と週報を読む。** 論文を結び付けていれば、その `BRIEF.md` がいまの主張です。`research/weekly/` に週ごとの振り返り
  （問いごとの進展、使った計算、次の週の配分）、`research/RESULTS.md` にいまの答えの表が出ます
  （`findings = true` の project では `./hub findings NAME`）。
- **伝えたいことは INBOX に書く。** `./hub auto tell NAME "..."` で 1 行足すと、次の tick で agent が読み、LOG に対応を書きます。
- **実験や解析を追加する。** project で `runo` または `obso` を使い、hub の承認規則に従って投入します。
  人が投入した分は研究予算に含みません。run の `why` に問いを書き、結果は `LOG.md` に日付入りの見出しで記録します。
  見出しには `[research]` や `[auto]` を付けません。エージェントが新しい run と記録を読み、計画といまの答えに反映します。
  - 人の run も未記録なら解析の対象です。自分で解析する場合は `./hub auto claim NAME/RUN --why "理由"` で予約します。
    エージェントは人の run を継続・再投入・取り消ししません。
  - `research/PLAN.md` と `RESULTS.md` はエージェントが更新します。修正の依頼は INBOX に書きます。
- **止める。** `./hub auto hold NAME --why ...`（この project だけ）、`./hub auto pause`（ループ全体）。
  どちらも投入済みの job には影響しません。**`./hub auto cancel` は hub 全体が対象です。**
  hub auto が投入した待機中・実行中のシミュレーションを一覧し、確認後に一括で取り消します。

## 研究の点検

- **研究担当の点検**では、次の実験を決めるときに `research/PLAN.md` の「点検」を更新します。
  目的とした範囲を調べているか、条件をそろえて比較できるか、同じ確認を繰り返していないかを見直します。
- **別のエージェントによる点検**では、`review_hours` ごとに記録の更新を確認し、結論や次の実験に影響する問題を探します。
  指摘は `research/reviews/` に残ります。研究担当は各項目の採否と理由を記録します。
- **聞き役**は、`directions_hours` ごとに記録の更新を確認し、得られた結果から次に調べる問いを提案します。
  複数の読み手を指定すると、それぞれの提案を `research/directions/` で比較できます。

点検と聞き役のモデルは `[agents.NAME]`（前の名前は `[readers.NAME]`）に登録します。実験と書く役の agent は `[roles]` で選び、
予備を並べると、最初の agent がすぐに失敗したときに次の agent が受け持ちます。点検結果の採否は投入の条件に含まれません。
1 日にエージェントを動かせる時間は `agent_minutes_per_day`、失敗が続いたときに自動で一時停止する回数は
`pause_after_failures` で指定します。
