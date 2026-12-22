結果 1 件 = 問い 1 つへの答え 1 つ。答えが新しく出た・変わったときだけ書く。動作確認、途中経過、採らなかった案、失敗は LOG.md に書く。

./hub findings add NAME <<'JSON'
{"question": "outlet-loss",
 "text": "出口の幅で損失はどう変わるか",
 "claim": "solver 2.1、流入 3 m/s の二次元流路では、出口の幅を 10 mm から 20 mm にすると圧力損失が半分になる",
 "limits": "格子 1 種類、定常に達した後の 5 s の平均",
 "numbers": [{"name": "圧力損失", "value": 42.0, "unit": "Pa", "at": "幅 10 mm"},
             {"name": "圧力損失", "value": 21.5, "unit": "Pa", "at": "幅 20 mm", "ci": [20.7, 22.3]}],
 "runs": ["R20260105-0001〜0004"],
 "sources": ["runs/outlet/_analysis/loss/README.md"],
 "figures": [], "papers": ["channel"], "supersedes": [], "keeps": []}
JSON

- question: 既にある問いの名前（./hub findings questions NAME）。新しい問いのときだけ text に問いを 1 文で書く。答えの無い問いは question と text だけ。
- claim: 答えの 1 文（300 字まで）。これだけを読む agent に通じるように、対象・条件・版をその文に書く。「前回」「今回」「上記」は受け付けない。
  その project だけの記号・略語（係数 a、方式 B など）は言葉で書く。知らないと読み違える条件（同じ標本の再解析、対照との差が無いなど）は limits でなく claim に入れる。
- limits: 成り立つと確かめた範囲（seed、定常前、時刻、比較の相手）。
- numbers: 比べる値。value は数（条件を変えた系列なら数の並び）、at は条件、err は誤差、ci は区間 [下, 上]。区間や分母を value に混ぜない。
- runs: この project の run id。範囲（0001〜0005）でもよい。別の project の結果は sources に path で書く。
- sources: 答えを確かめられる file（必須。解析の README、表、LOG.md）。project からの相対か絶対の path。毎回書き直される research/RESULTS.md・PLAN.md は受け付けない。
- 同じ問いのいまの答えは、置き換えるものを supersedes、両立するものを keeps に、1 件残らずどちらかに書く。
- 後の run や出典の変化を見て答えが変わらなければ ./hub findings confirm ID --note "…"、成り立たなくなり代わりも無ければ withdraw ID --note "…"。
- 書いた file は、同じ作業の LOG.md や解析と一緒に path を指定して commit する。書いた後の file は直さない。
