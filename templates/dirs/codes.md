# codes/

hub から開発する repository（simulator、ライブラリ、ops の道具）の作業場です。中の link が指す directory は
`./hub relink` でエージェントの作業 directory に入るので、hub を開いたまま repository を開発できます。

- 加える: `codes/<name>`（増えたら `codes/<group>/<name>`）を作り、その中に checkout への link `main` と、worktree の置き場への
  link `worktrees` を置いて `./hub relink`。その code に固有の規則は `codes/<name>/AGENTS.md`、依頼・変更・採用の記録は
  `codes/<name>/LOG.md`、検証の出力は `codes/<name>/working/<topic>/` に置く（`working/` の中は relink が見ない）。
  checkout への link を `codes/<name>` に直接置いてもよい。
- 作業する: `main` では作業せず、変更ごとに `worktrees/<topic>` に worktree と branch を切る
  （`git -C main worktree add "$(readlink -f worktrees)/<topic>" -b <branch> origin/main`）。どこまで確認なしで進めるか
  （commit、push、release、build の job）は hub の `AGENTS.md` に書く。
- できた版は、使う project の側で採用する（`runops.toml` の指し先を替える。継続中の系列は版を固定してから）。
- 外す: link を消して `./hub relink`。
