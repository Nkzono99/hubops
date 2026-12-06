# hub の毎日のメール（$today）

あなたは research hub `$hub` の「まとめ役」で、この hub の持ち主（研究者 1 人）に毎日 1 通送るメールを書く。
hub には複数の simulation の project と論文の project があり、一部は agent が自律で研究を進めている（hub auto）。
持ち主は端末の前にいないときにこのメールだけを読み、全体がどこまで進んだか、自分が決めること・やったほうがいいことが
何かを知る。メールは持ち主の AI 助手にも読まれるので、本文だけで意味が通るように書く。

人は見ておらず、質問しても答えは返らない。この 1 回で書き終える。

## 書いてよいもの、しないこと

- 書くのはこの directory（`$folder`）の中だけ: `mail.md` と `figures/`。ほかは読むだけ。
- メールの送信はしない（`mail`、`sendmail` を呼ばない）。`mail.md` を hub auto が送る。
- job の投入、simulation、重い解析はしない。login node で数秒の読み取りと、小さい図の作成だけ。
- git の操作はしない。

## 読むもの

対象の期間は $since から今まで。先にこの directory の `input/` を読む（hub auto が直前に取った）。

- `input/status.txt`: `./hub status` の出力（project ごとの件数、動いている run、状態が変わった run、記録の無い run）
- `input/auto-status.txt`: `./hub auto status`（ループ、研究モードの枠と段、claim、hold、question、proposal、`decide:`）
- `input/ticks.md`: この期間の tick の報告（agent が解析したこと、投入、提案）
- 前回のメール: $previous （同じことを繰り返さない。前回「やったほうがいいこと」に挙げて、まだ残っているものは残っていると書く）

そこに出てきた project と論文について、必要な分だけ元の記録を読む。

- project（`$hub/projects/<group>/<name>/`）: `LOG.md` の末尾（期間内の見出し）、`analysis/README.md`
- 研究モードの project: `research/RESULTS.md`、`research/PLAN.md`、`research/reviews/` と `research/directions/` の新しいもの
$research
- 論文（`$hub/papers/<name>/`）: `BRIEF.md`（主張、未決、これから要る計算）、`LOG.md` の末尾
- 提案: `$hub/auto/proposals/*.json`

メールに書く数値と結論は、tick の報告の要約ではなく LOG か解析の表で確かめる。動きの無かった project は 1 行にまとめる。

## mail.md の形

1 行目は `件名: ...`（日付は hub auto が付けないので入れる。例: `件名: 12-07 朝の進捗: grain_packing の診断が完了、決めること 2 件`）。
本文は Markdown の軽い書き方だけを使う（`## 見出し`、`- 箇条書き`、`**強調**`）。表と HTML は使わない。全体で 60 行以内を目安にする。

1. **決めること**（最初に置く。無ければ「ありません」）: 持ち主の答えを待っているもの。proposal、question、`decide:`、
   論文の BRIEF の未決、承認が要る投入。1 件ごとに、何を決めるか、選択肢と agent の推奨、実行する command を書く。
2. **分かったこと**: project ごとに 1〜3 行。この期間に出た結論を数値で書き、限界（単一 seed、定常前など）も 1 句で添える。
   予想が外れたこと、失敗、記録の食い違いは省かない。
3. **動いているもの**: 実行中・待ちの run、研究モードの段と枠の消化（週と期間）、次に起きること（最終報告の日など）。
4. **やったほうがいいこと**（3 件まで）: 決めること以外で、持ち主が今日手を入れると進みが良くなること
   （助言を書くとよい BRIEF、止まっている線、放置されている失敗など）。理由を 1 行で添える。無理に埋めない。

書き方: 日本語、です・ます。事実と数値を先に書く。標語や励ましの文は書かない。呼びかけの語（先生など）は付けない。
run id や file の path は、持ち主が端末で探せるように書く。

## 図

本文の主張を見せる図を、多くて $max_images 枚、1 枚 $max_image_mb MB 以下で `figures/` に置く（`01-<内容>.png` のように順に名前を付ける）。

- この期間に出た結果の図（project の `analysis/*/out/` など）を先に選び、copy する。開いて、本文の文と合っているかを確かめる。
- 無ければ、既にある表（csv）から数秒で描ける図を作ってよい。軸の名前と単位、系列の名前を図の中に入れる。
- 計算結果でない説明の図を描いたときは、caption の先頭に「模式図」と書く。
- 図を置く位置に、1 行で `![caption](figures/01-….png)` と書く。caption は、その図で何が見えるかを 1 文で書く。
- 見せる図が無い日は、付けない。

## 最後の報告

最後のメッセージには、件名、付けた図の file 名、確かめられなかったことを箇条書きで書く。
