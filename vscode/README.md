# hubops（VS Code 拡張、試作）

hub の directory を VS Code で開いたときに、どの project が何をしているかと、hub auto の対象・設定を
サイドバーとエクスプローラーで見えるようにします。hub の file は読むだけで、拡張が自分で書き換えることはありません。
あなた待ちの提案と質問への返事だけは、確認の後に `./hub auto` を端末で実行して伝えます（下の「あなた待ちに答える」）。
その他の操作はエージェントに依頼するか、端末で `./hub` を実行します。

## 見えるもの

**エクスプローラーの印**（`projects/` の各 project）

| 印 | 意味 |
|---|---|
| `A`（青） | hub auto の対象 |
| `R`（紫） | hub auto の研究モード |
| `A●` / `R●`（緑） | いま hub auto の agent がこの project で動いている |
| `AH` / `RH`（黄） | project 全体に hold がかかっている（印に重ねると、投入だけの hold かどうかが出る） |
| `–`（色なし） | 対象外（`auto/config.toml` に `[projects.NAME]` が無い） |

印に重ねると `analyze · continue · derive · branch` のどれが有効かが出ます。

`papers/` の各論文には区分の印が付きます: `投`（橙）は投稿、`進`（青）は進捗。

**アクティビティバーの hubops → projects**

グループごとの project の一覧です。1 行に simulator、auto の対象か、いま agent が動いているか、hold、実行中・
待ちの run の数、あなた待ち（提案・質問）の数が出ます。project を開くと次が並び、選ぶと元の file のその行が開きます。

- 内容（hub の `AGENTS.md` の表）
- auto の設定（`auto/config.toml` の `[projects.NAME]`）と、研究モードなら `[research.NAME]` の全項目・固定値、
  最後の計画・週報・点検の時刻、今日使った agent の時間
- hold、提案、質問、claim
- 実行中・待ちの run（job、partition、コア数、auto が投入したか）と、状態ごとの本数
- 研究モードの `research/PLAN.md` の「問いの状態」の各行
- `LOG.md` の新しい見出し 3 つ
- `CHARTER`・`PLAN`・`INBOX`（未対応の件数）・`AGENTS.md`

`papers` は区分を色と語で出し（投稿は橙、進捗は青。投稿が先）、内容の先頭の「区分: …。」は省きます。区分は各論文の `paper.toml` の `[paper] track` から読み、無ければ
hub の `AGENTS.md` の表の「区分: …」から読みます。`papers`、後回し、archive は畳んで下に出ます。project の右クリックから、エクスプローラーで表示、project で端末を
開く、新しいウィンドウで開く、ができます。

**アクティビティバーの hubops → hub auto**

- ループの状態（どの node で、どの project の agent が動いているか、次の tick）、`control`（pause の予約など）、前回の tick
- あなた待ち: open の提案と、agent が人に残した質問（件数は view の印とステータスバーにも出ます）
- 対象の project と、それぞれ何を任せているか。後回しで skip されているもの、対象外のもの、hub に無い project の設定
- hold、claim
- `auto/config.toml` に書いてある値（`[auto]`、`[budget]`、`[analysis]`、`[continue]`、`[digest]`、reader）
- `show_my_time` の残り

**あなた待ちに答える**（提案・質問の行を右クリック。提案は行の右の ✓ / ✕ でも同じ）

| 行 | 操作 | 実行されるもの |
|---|---|---|
| 提案（open） | 承認する | `./hub auto approve N --yes`。run が付いた提案はその場で投入し、付いていない提案は次の tick で agent が作って投入する |
| 提案 | 却下する | `./hub auto reject N`（auto が作った未投入の run は削除される）。研究モードの project では理由を 1 行聞き、書けば `./hub auto tell` で `research/INBOX.md` に伝える |
| 質問 | 質問を閉じて auto に戻す | `./hub auto release PROJECT/RUN` |
| 質問（研究モード） | 質問に答えて auto に戻す | 答えを `./hub auto tell` で `research/INBOX.md` に書いてから release |

どれも先に確認の窓が出て、提案の題・理由・投入される run と core-h を示します。押すと hub の端末が開いてコマンドが走り、
結果はその端末に残ります。窓を閉じれば何も実行しません。

**ステータスバー**: `hub auto: grain_packing`（動いている project）、`次 02:38`（待機中）、`停止`。

## 出ないもの

- 使った core-h（週・期間の枠に対する実績）は ledger と各 run の実績から hub auto が計算するので、ここでは出しません。
  view の右上の端末の印で `./hub auto status` を実行します。
- 拡張は `auto/loop.lock` を検査しません。heartbeat が 120 秒より古いときは「停止中か応答なし」と表示します。
  ロックを含めた状態は `./hub auto status` で確認できます。
- obsops の project の run の状態は出ません（内容と `LOG.md` は出ます）。
- run の状態は各 project の新しい 300 本までを見ます。`runo sync` はしないので、最後の sync の時点の状態です。

## 入れ方

```bash
cd vscode
npm install
npm run package          # hubops-vscode-<version>.vsix を作る
code --install-extension hubops-vscode-*.vsix
```

Remote-SSH では、hub のある側（remote）の端末で `code --install-extension` を実行します。入れた後にウィンドウを
読み込み直し、hub の directory（`.hub/` と `projects/` のある directory）を folder として開きます。hub を
workspace の folder にしていないときは、設定 `hubops.hubPath` に hub の path を書きます。

## 設定

| key | 既定 | 内容 |
|---|---|---|
| `hubops.hubPath` | 空 | hub の directory。空なら workspace の folder から探す |
| `hubops.refreshSeconds` | 60 | hub auto の状態と設定を読み直す間隔。別の login node のループの変化は file の監視では届かないので時間で読む |
| `hubops.runsRefreshMinutes` | 5 | 各 project の run の状態を読み直す間隔（変わった manifest だけ読み直す） |
| `hubops.explorerBadges` | true | エクスプローラーの印 |

ウィンドウが前面にない間は読み直しません。

## 開発

```bash
npm run check    # 型の検査
npm test         # 単体テスト（一時 directory に小さい hub を作る。VS Code は要らない）
HUBOPS_SMOKE_HUB=/path/to/hub node --test test/smoke.test.cjs   # 実際の hub で、表示される内容を文字で出す
```

`src/model.ts` が hub の file を読み（VS Code の API を使わない）、`src/extension.ts` が view にします。
`auto/config.toml` の読み方（書いていない key の扱い、後回しの project を skip すること）は `lib/hubops/auto/config.py` の
`project_settings` に合わせてあります。hub auto の file の形を変えたら、ここも合わせます。
