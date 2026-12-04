# 研究モード（実験的機能）

hub auto の研究モードでは、指定した 1 つの project で、auto の agent が「次に何を計算するか」まで決めて研究を進めます。
人が書いた charter（`research/CHARTER.md`）と、`auto/config.toml` の計算資源の枠の中で動きます。

**実験的な機能です。** 2026-11-28 から 1 つの project で試していて、設定の名前や既定値、prompt は今後も変わります。
研究モードにしない project は、これまでどおり hub auto の安全網（取りこぼした run の解析と、小さい継続・派生）のままです。
仕組みと設定の値の一覧は [コマンド・運用リファレンス](reference.md) の「研究モード」にあります。この文書は始め方と運用の注意です。

## 安全網の auto との違い

| | 安全網の auto | 研究モード |
|---|---|---|
| 研究を主に進めるもの | 人の対話 session | auto の agent |
| agent が起きるとき | 完了から `quiet_hours` たっても記録の無い run があるとき | 自分の run の完了、計画の空き、週の振り返り、人の書き込み、点検 |
| 次の run | 継続、小さい派生、承認済みの分岐。新しい問いは提案に回す | charter の範囲で agent が設計して投入する |
| 予算 | auto 全体の週の枠 | project ごとの週の枠と期間の総額（auto 全体の枠の内訳に入る） |
| 人がすること | run ごとの記録と判断 | charter を書く。週報を読み、必要なら INBOX で伝える |

同じループ、gate、台帳、`pause`・`stop`・`hold` の上に載せてあるので、止め方と予算の数え方は安全網と同じです。

## 始め方

1. **project を決める。** 研究モードの project では人が run を直接作らないので、対話で進めている project とは分けます
   （新しく作るなら `./hub new`）。基準になる run を 1 本、対話の session で smoke として通しておきます。
2. **雛形を作る。** `./hub auto research init NAME` が `research/CHARTER.md`・`PLAN.md`・`INBOX.md`・`weekly/` を作ります
   （既にある file は上書きしません）。
3. **charter を書く。** 「必須」の節（問いを決める固定値、agent が決めないこと）だけを gate と人が守り、ほかは目安として、
   agent が根拠を LOG に書けば直してよい形にします。固定する条件を細かく縛るほど、agent は格子や箱を決められず、
   自律にする意味が薄れます。
4. **枠を書く。** `auto/config.toml` に `[projects.NAME]` の `mode = "research"` と `[research.NAME]` を足します（雛形の
   `templates/auto_config.toml` のコメント）。固定値は `[research.NAME.fixed]` に置き、gate が run の入力と照合します。
   ほかの key を自由にするなら `free = ["*"]`。
5. **有効にする。** `./hub auto enable NAME` の後、ループが動いていなければ `./hub auto start`。

## 自律の割合を段階で上げる

`autonomy` は、週と期間の枠のうち agent が自分の判断で投入できる割合です。超える計画は提案に積まれ、人が
`./hub auto approve N` か `reject N` で決めます。

- 最初の 1 週は `autonomy = 0.3`（簡易自律）にして、投入の判断の当たり外れを週報と提案で見ます。
  提案だけの段階を置かず、実際に使える枠を少なめに渡すのは、投入の判断そのものの実績を見るためです。
- 問題が無ければ 2 週目から 1.0 に上げます（間に 0.6 などを挟んでもよい）。
- `autonomy` と charter を変えるのは、研究モードの agent が動いていないとき（`./hub auto status` で確かめる）か pause してから。
  動いている間に変わると、hub は元に戻して pause します。

## 人がすること

- **週報を読む。** `research/weekly/` に週ごとの振り返り（問いごとの進展、使った計算、次の週の配分）が出ます。
- **伝えたいことは INBOX に書く。** `./hub auto tell NAME "..."` で 1 行足すと、次の tick で agent が読み、LOG に対応を書きます。
- **その project で run を直接作らない。** 作るなら先に `./hub auto hold NAME --why ...` します。
- **止める。** `./hub auto hold NAME --why ...`（この project だけ）、`./hub auto pause`（ループ全体）。
  投入済みの job は止まりません。止めるなら `./hub auto cancel`。

## 守り

- **gate**: 固定値との照合、run の why の「Q」「予想」「判定」、smoke の合格の記録、1 本・1 回の tick・週・期間・同時コアの上限。
  gate の判定は値と記録の有無だけで、別の agent の査読の合否は投入の条件にしていません（agent の査読は合否の判定に使えるほど
  安定していなかったため）。
- **charter と枠の改変の検出**: tick の前後で charter と `auto/config.toml` を比べ、変わっていれば戻して pause します。
- **向きのずれ**: 次の一手を決める tick で、agent が PLAN の「## 点検」を決まった観点で書き直します。加えて `review_hours`
  ごとに、経緯を持たない別の agent が読み取りだけで研究を点検し、研究の agent が各項目に採る・採らないを答えます。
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
