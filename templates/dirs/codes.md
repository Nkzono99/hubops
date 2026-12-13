# codes/

hub から開発する repository（simulator、ライブラリ、ops の道具）の作業場です。中の link が指す directory は
`./hub relink` でエージェントの作業 directory に入るので、hub を開いたまま repository を開発できます。

- 加える: `./hub codes add NAME PATH --desc TEXT`（増えたら `--group G` で `codes/G/NAME`、`--clone URL` なら PATH に clone してから。
  PATH の既定は hub の隣）。`codes/NAME/` に checkout への link `main`、worktree の置き場への link `worktrees`、検証の出力を置く
  `working/`、その code に固有の規則を書く `AGENTS.md`（雛形）、依頼・変更・採用の記録 `LOG.md` を作り、relink する。worktree の
  置き場は、既に加えた code と同じ親の下（初めてなら checkout の隣の `worktrees/NAME`）。`--worktrees DIR` で変えられる。
  加えた code にもう一度 `add` すると、欠けているものだけを作る。
- 作業する: `main` では作業しない。変更ごとに `./hub codes worktree NAME TOPIC` で `worktrees/TOPIC` に worktree と branch を切る
  （branch は TOPIC、`--branch B` で変える。同じ名前の branch があればそれを checkout する。新しい branch は origin の既定 branch から
  切り、`--base REF` で変える）。`working/TOPIC/` も作るので、そこに出力を置く（`working/` の中は relink が見ない）。どこまで
  確認なしで進めるか（commit、push、release、build の job）は hub の `AGENTS.md` に書く。
- できた版は、使う project の側で採用する（`runops.toml` の指し先を替える。継続中の系列は版を固定してから）。
- 一覧は `./hub codes`。外すのは `./hub codes remove NAME`（link だけを消す。checkout、worktree、記録は残る）。
