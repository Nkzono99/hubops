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
- project が build する source（`runops.toml` の `source_repo`）は、その code の worktree の実体の path を指す。release の版は
  動かさない固定の worktree（`./hub codes worktree NAME v1.2.0 --branch pin/v1.2.0 --base v1.2.0`。commit しない・進めない。
  同じ版を使う project で共有する）、改造と実験は topic の worktree。`main` は進むので指さない（進めると、系列の次の build と
  checkpoint からの継続が黙って新しい版になる）。project の中や scratch に source の写しを作らない。
- できた版は、使う project の側で採用する（指し先を新しい版の固定の worktree に替える。継続中の系列は版を固定してから）。
- 片付ける: `./hub codes tidy [NAME]` が worktree ごとに remove（origin の既定 branch に入り、変更が無く、どの project の設定も
  名指ししておらず、14 日触られていない）、decide（origin にあるが merge されていない。持ち主が決める）、keep（project が指す、
  変更が残る、commit がここにしか無い、新しい）を示す。`--apply` で remove の worktree と branch を消し、`LOG.md` に書く
  （`working/TOPIC/` は空なら消し、記録が入っていれば残す）。merge したら、その worktree を `./hub codes tidy NAME TOPIC --apply`
  で消す（名指しした worktree は日数を見ない）。`./hub codes worktree` も、置き場に消せるものがあれば名前を挙げる。置き場の外に
  以前の作業が残した worktree は、`--apply --elsewhere` のときだけ消す。
- 一覧は `./hub codes`。外すのは `./hub codes remove NAME`（link だけを消す。checkout、worktree、記録は残る）。
