# codes/

hub から開発する repository（simulator、ライブラリ、ops の道具）の作業場です。中の link が指す directory は
`./hub relink` でエージェントの作業 directory に入るので、hub を開いたまま repository を開発できます。

- 加える: `./hub codes add NAME PATH --desc TEXT`（増えたら `--group G` で `codes/G/NAME`、`--clone URL` なら PATH に clone してから。
  PATH の既定は hub の隣）。`codes/NAME/` に checkout への link `main`、worktree の置き場への link `worktrees`、検証の出力を置く
  `working/`、その code に固有の規則を書く `AGENTS.md`（雛形）、依頼・変更・採用の記録 `LOG.md` を作り、relink する。worktree の
  置き場は、既に加えた code と同じ親の下（初めてなら checkout の隣の `worktrees/NAME`）。`--worktrees DIR` で変えられる。
  加えた code にもう一度 `add` すると、欠けているものだけを作る。
- `main`（checkout）は origin（fork では upstream か、`follow` で決めた origin）を追う置き場で、読むのと worktree を切る元にだけ使う。そこで作業せず、project からも指さない。
  `./hub codes tidy` が遅れを示し（`advance`）、`--apply` で origin の既定 branch へ fast-forward する（既定 branch にいて、手元の
  commit と追跡している file の変更が無く、checkout の code を使うものが無いときだけ。そうでなければ `hold` と理由を示して触らない）。
  使うものとして見るのは、project の設定の値、project・論文・hub の script が書く checkout の中の path、使われている Python 環境
  （project と論文の `.venv`、script が書く `…/bin/python`、user site、uv の tool）への editable な install。判定が見ない使い方が
  あれば `./hub codes hold NAME --why TEXT` で止める（`codes/NAME/main.hold`。外すのは `unhold`）。`./hub codes` の一覧は止めた理由と、
  最後に fetch した origin からの遅れを、`./hub codes worktree` は進められる main を示す。
  worktree は fetch した origin から切るので、main の遅れは開発には効かないが、`codes/NAME/main` を読む agent は古い版を読む。
- 作業する: `main` では作業しない。変更ごとに `./hub codes worktree NAME TOPIC` で `worktrees/TOPIC` に worktree と branch を切る
  （branch は TOPIC、`--branch B` で変える。同じ名前の branch があればそれを checkout する。新しい branch は origin の既定 branch から
  切り、`--base REF` で変える）。`working/TOPIC/` も作るので、そこに出力を置く（`working/` の中は relink が見ない）。どこまで
  確認なしで進めるか（commit、push、release、build の job）は hub の `AGENTS.md` に書く。
- 他人の repository（研究室で共有する simulator など）は fork にして使う: `./hub codes fork NAME --apply`（加えるときは
  `add ... --fork`。`--apply` なしでは何をするかを示すだけ）。自分の写しが origin、元が upstream になる。そのうえで次のように動く。
  - `git push` はどの worktree からも写しへ行く。
  - worktree は元の既定 branch から切る。
  - main は元を追う。
  - 元への PR は依頼されたときだけ、`gh pr create --repo 元 --head 自分:BRANCH` で出す。
  - 写しで開発して元へは時々返すなら `./hub codes follow NAME origin`（作るときは `--follow origin`。戻すのは `follow NAME upstream`）。
    worktree は写しの既定 branch から切ってそこへ merge し（PR は写しに出す）、main も写しを追う。元への PR は依頼されたときだけ、
    写しの main（`--head 自分:main`）か、`--base upstream/main` で切った branch から出す。`./hub codes` の一覧が写しと元の差を示し、
    写しが遅れているだけなら追いつく command を示す（同期はしない）。
- project が build する source（`runops.toml` の `source_repo`）は、その code の worktree の実体の path を指す。release の版は
  動かさない固定の worktree（`./hub codes worktree NAME v1.2.0 --branch pin/v1.2.0 --base v1.2.0`。commit しない・進めない。
  同じ版を使う project で共有する）、改造と実験は topic の worktree。`main` は進むので指さない（進めると、系列の次の build と
  checkpoint からの継続が黙って新しい版になる。main を origin に進めるたびに、指している系列の版が変わる）。project の中や
  scratch に source の写しを作らない。
- できた版は、使う project の側で採用する（指し先を新しい版の固定の worktree に替える。継続中の系列は版を固定してから）。
- 片付ける: `./hub codes tidy [NAME]` が worktree ごとに remove（origin の既定 branch に入り、変更が無く、project の設定・script も
  Python 環境も使っておらず、14 日触られていない）、decide（origin にあるが merge されていない。持ち主が決める）、keep（project が指す、
  変更が残る、commit がここにしか無い、新しい）を示す。`--apply` で remove の worktree と branch を消し、`LOG.md` に書く
  （`working/TOPIC/` は空なら消し、記録が入っていれば残す）。merge したら、その worktree を `./hub codes tidy NAME TOPIC --apply`
  で消す（名指しした worktree は日数を見ない。main も merge に追いつく）。`./hub codes worktree` も、置き場に消せるものがあれば名前を挙げる。置き場の外に
  以前の作業が残した worktree は、`--apply --elsewhere` のときだけ消す。
- 一覧は `./hub codes`。外すのは `./hub codes remove NAME`（link だけを消す。checkout、worktree、記録は残る）。

## 依頼から報告まで

1. 依頼が指す code の `codes/NAME/AGENTS.md` を読む。別の session の worktree が無いかを `./hub codes` で見る。
2. `./hub codes worktree NAME TOPIC` で worktree を切る（branch の名前は repository の流儀に合わせて `--branch feat/…`。
   同じ branch があればそれを checkout するので、続きの作業もこれで始める）。
3. `LOG.md` に足された見出しの下に、依頼、依頼元（project・論文）、状態「作業中」を書く。
4. worktree の中の `AGENTS.md`（repository の規則）に従って作業する。build、テスト、bench の出力は `working/TOPIC/` に置き、
   何を比べたかを README に書く。計算資源を使う検証の枠は hub の `AGENTS.md` に従う。
5. worktree の branch に commit する。push、PR、merge、release は hub の `AGENTS.md` の規則に従う。
6. `LOG.md` の状態（作業中・PR・merge・release）と検証を更新する。依頼元の project・論文があれば、その `LOG.md` にも見出しを書く。
7. 報告する: worktree の path、branch、変えたこと、通したテスト、未検証の経路、次の操作（push して PR を出す、project で試す）。
8. merge したら `./hub codes tidy NAME TOPIC --apply` で worktree を消し、main を進める。使う project が新しい版を採るのは、
   release の後にその project の作業として行う（固定の worktree を切り、`source_repo` を替える）。
