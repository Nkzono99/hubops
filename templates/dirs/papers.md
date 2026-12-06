# papers/

論文 1 本を書く repository（paperops project）への symlink を置く場所です。project の結果を論文へ運ぶ受け渡しを hub が受け持ちます。

- 加える: `ln -s <実体への相対 path> papers/<name>` の後、AGENTS.md の「論文」の表に行を足して `./hub relink`
- 手を離す: `./hub archive papers/<name>`（再開予定なら `./hub defer papers/<name>`）

論文の作業は `cd papers/<name>` して、その中の AGENTS.md に従います。
