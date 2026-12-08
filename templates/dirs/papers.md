# papers/

論文 1 本を書く repository（paperops project）への symlink を置く場所です。project の結果を論文へ運ぶ受け渡しを hub が受け持ちます。

- 加える: `ln -s <実体への相対 path> papers/<name>` の後、AGENTS.md の「論文」の表に「区分: 進捗。」か「区分: 投稿。」で
  始まる 1 行を足して `./hub relink`。区分は論文の `paper.toml` の `[paper] track` と同じにします。
  source に obsops project があれば、その `obsops.toml` の `[clean] extra_paths` に論文の実体への相対 path を足します
  （`obso clean` が、論文の `numbers.tex` などに run ID が書かれた run を残します）。
- 手を離す: `./hub archive papers/<name>`（再開予定なら `./hub defer papers/<name>`）

論文の作業は `cd papers/<name>` して、その中の AGENTS.md に従います。区分・題目・source は `./hub list` の最後に出ます。
