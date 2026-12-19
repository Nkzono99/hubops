# docs/

この hub に固有の事実と手順の置き場です。中身は hub ごとに、使う人が決めます。hubops は `init` でこの README を
置くだけで、ほかの file には触りません（`./hub templates` が雛形と比べるのも、この README だけです）。

- **環境と道具の事実は `environment.md` に書く。** 計算機と資源の数え方、道具の版と置き場、遅い場所・壊れやすい場所を、
  確かめた日と一緒に書く。変わっていたら直す。
- **この hub で決めた手順と、その詳しい説明は、話題ごとの file に書く**（例: `style.md` に報告と図の書き方、
  `papers.md` に論文との受け渡しの細目）。
- **`AGENTS.md` には、判断を左右する 1〜3 行と、読むときの表だけを置く。** file を足したら、`AGENTS.md` の冒頭の
  `| 読むとき | 場所 |` の表（無ければ作る）に 1 行足す。毎回の session で読まれるのは `AGENTS.md` だけなので、
  ここに置いた詳細は、その作業をするときに読まれる。
- **hubops の説明は写さない。** command は `./hub help` と
  [リファレンス](https://github.com/Nkzono99/hubops/blob/main/docs/reference.md)、研究モードは
  [研究モード](https://github.com/Nkzono99/hubops/blob/main/docs/research-mode.md)、置き場の使い方は各置き場の README にある。
  写すと、hubops が変わったときにずれる。ここには、この hub で変えたこと・足したことだけを書く。
- 決めたことの経緯は hub の `LOG.md` に、project・論文・code のことはそれぞれの `LOG.md` に書く。
