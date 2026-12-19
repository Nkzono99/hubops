# 開発・テスト

## clone 方式での初期化

コードの編集をすぐ hub へ反映したい場合は、repository への symlink 方式で初期化できます。

```bash
git clone https://github.com/Nkzono99/hubops.git
cd hubops
./hub init ~/work/dev-hub
```

## 構成

- `lib/hubops/` が package です。`./hub` の各 command は `lib/hubcmd.py MODULE` が `hubops.MODULE` を `__main__` として動かし、
  hub auto は `lib/hubops/auto/`（module の並びは `auto/__init__.py` の docstring）、`hubops init` の入口は `cli.py` です。
  `hubops init` は `hub`・`lib/`・`templates/`・`skills/` を hub の `.hub/runtime/` に写します。
- hub directory は `RUNOPS_HUB_DIR`（`./hub` が設定する。無ければ cwd）で、各 module は import のときではなく使うときに
  `hubops.hubdir.hub_root()` で読みます。試験は `tests/helpers.py` の `load` が `use_hub` で一時 hub を指し、module を読み込み直します。
- 計算機の場所に依る処理（Slurm の引数と PBS の `#PBS` の行の読み取り、squeue・sacct・qstat、割当の command、メールの command）は
  `hubops.site` に集め、`auto/config.toml` の `[site]` で選びます。profile は `templates/sites/NAME.toml`（`hubops init --site NAME`）。
  agent の sandbox の中で scheduler の command が通らない場所（PBS）では、agent の投入をループが代わりに行います（`hubops.auto.relay`）。
  agent の CLI ごとの呼び方は `hubops.auto.backends`、どの役にどの agent を使うかは `hubops.auto.roster`（`[agents]`・`[roles]`）。
- member の種類（runops・obsops）で違うこと（simulation の run の有無、安全網、`list` の flag、skill、run の job script、
  manifest の `origin`、hub 節の写し）は `hubops.projects.MemberType` の表に名前を付けて置き、ほかの module は `member_type(path)` の
  値を見ます。種類を足すときはこの表に 1 行足し、command の違い（`TOOL list` の出力など）を確かめます。
- 文章は code に書かず `templates/` に置き、`hubops.texts` で読みます。agent への prompt は `templates/auto_*.md`。
  一度だけ書いて人か agent が埋める雛形（`research/CHARTER.md`・`PLAN.md`・`INBOX.md`、点検と見どころの見出し、slides の `INDEX.md`・`card.toml`、
  codes の `AGENTS.md`・`LOG.md`、ローカルルール）は `templates/research/`・`slides/`・`codes/`・`rules/` の file で、`texts.file(NAME, **fields)` が読みます。
  code が場合に応じて選ぶ短い文（trigger や期間の段階の説明、tool ごとの言い回し、prompt に並べる一覧と予算の行、slides の build の警告と
  まとめの行、スライドに出る語、skill の写しにルールを足すときの行、雛形の任意の行）は `templates/words.toml` に名前を付けて置き、`texts.word("phase.wrapup", days_left=...)` で読みます。
  どちらも `$name` を厳密に埋めます（code が渡さない欄があれば失敗する）。`tests/test_texts.py` が、code が名指す語が在ること、
  使われない語・雛形が無いこと、雛形が全部埋まること、どの呼び出しも文の `$name` とちょうど同じ欄を渡すこと（試験が通らない経路も）を確かめます。
  code に残すのは、code が読み取る目印（INDEX.md の「題」「要点」「節の表紙」など、`## 主張`、`smoke 合格:`）と、
  記録の 1 行（`LOG.md` の行、commit の文、tick の報告の行）です。文言を直すときは `templates/` だけを変え、どの文を選ぶか・何で埋めるかを変えるときに code を変えます。
- `lib/slidestyle/` は slides の card の作図（`make_fig.py`）が path で読むので、package の外に置きます。
- Python は `uvx` 仮想環境への symlink を解決して `.hub/python` に記録し、通常の Python 3.11 以上も利用できます。
- `vscode/` は hub を VS Code で見るための拡張の試作です（project の一覧、hub auto の対象と設定、エクスプローラーの印、
  あなた待ちの提案・質問への返事）。hub の file は読むだけで、返事は確認の後に `./hub auto` を端末で実行して伝えます。
  PyPI の配布物には入りません。入れ方とテストは [vscode/README.md](../vscode/README.md)。

## 指示に何を書くか（`AGENTS.md` と skill）

hub・project・論文の各ディレクトリで、エージェントは作業開始時にその場所の指示と skill の説明を読みます。`templates/AGENTS.md`、
`templates/member_section*.md`、hub auto（`lib/hubops/auto/`）が member に足す注記、`skills/` を変えるときは、1 行ごとに次を問い、
どれにも当たらない行は書きません。

1. **モデルの既定の振る舞いを変えるか。** 例: 投入の前に確認する、project の記録は確認なしで commit する。
   言われなくてもすること（差分を見てから commit する、図に軸の名前を書く）は書きません。
2. **その環境やその repository でしか分からない事実か。** 例: `runo` は cwd から `runops.toml` を探す、
   `projects/<name>/` の link は `archive`・`defer`・`move` で動く。
3. **実際に起きた失敗から来たか。** 再発を防ぐための条件と対処を書きます。個別の経緯は運用先の `LOG.md` や `FEEDBACK.md` に残します。
4. **毎回の判断に要るか、ある作業のときだけ要るか。** 毎回要るものだけを `AGENTS.md` に書きます。ある作業のときだけ
   要るものは、その作業で読む場所に置きます（project を加える手順は `projects/README.md`、論文を加える手順は
   `papers/README.md`、command の一覧は `./hub help`、skill の本文）。
5. **状態から導けるか。** project・論文・command・skill の一覧と現状は書かず、`./hub list`・`context`・`status`・`help` と
   ハーネスの skill 一覧に任せます。表の「内容」は目的 1 行です。

特定の利用者の判断や日付、計算機固有の手順は、運用先の hub や project に記録します。
配布する指示には、どの環境で何を確認する必要があるかを書きます。

### 規則ごとの正本

同じ規則を複数の階層に写すと、hub から project を読んだ session に二重に入り、片方だけが直されます。規則は
1 か所に書き、ほかからは節の名前で指します。

| 規則 | 正本 | ほかの場所に書くもの |
|---|---|---|
| 戻せる判断と、聞くこと（投入・push・release・削除） | hub `AGENTS.md`「作業の進め方」 | member section に 1 項（聞くことの一覧）と節の名前 |
| 事前に決めた分岐と承認の印の書き方 | hub `AGENTS.md`「作業の進め方」 | member section は節の名前だけ。hub auto の節には書かない |
| run が従う論文の区分 | hub `AGENTS.md`「作業の進め方」「論文」 | member section に 1 項。区分の値は論文の `paper.toml` |
| hub auto の claim・hold | hub `AGENTS.md`「自動運用」 | member には `auto enable` が足す注記（claim された run に触らない、作るときに claim しない） |
| 研究モードの project での人と agent の分担 | hub `AGENTS.md`「自動運用」 | member には `auto research init`（と研究モードの project の `auto enable`）が足し、古ければ書き直す注記（その project が研究モードの間だけ） |
| commit・push・release | hub `AGENTS.md`「作業の進め方」「論文」 | member section に 1 項。paperops の管理区間は、方針が無いときの既定だけ |
| simulator、`runo` の使い方、投入前の確認 | project の `AGENTS.md`（runops の管理区間） | hub には書かない |
| BRIEF・`numbers.tex`・`refs.bib` の規則 | 論文の `AGENTS.md`（paperops の管理区間） | hub には並列作業の単位だけ |
| その hub に固有の環境の事実と手順、詳しい説明 | hub の `docs/`（`init` が README を置き、中身は hub ごと） | hub `AGENTS.md` には置き場の 1 項と、その hub が足す読むときの表 |
| hubops が配る skill への、その hub の上乗せ | hub の `.hub/rules/`（`./hub rules`、relink が skill の写しに差し込む） | hub `AGENTS.md` には置き場と、agent が作ってよい範囲だけ |

member section は、project を直接開いた session が hub の規則を読まずに始めても困らない最小限（並列作業と commit、
聞くことの一覧、論文の区分）にします。project の `AGENTS.md` は物理 path で探されるので、hub の `AGENTS.md` は
project を直接開いた session には読み込まれません。

skill も同じ考えで置きます。hub の session に link するのは hub 自身の skill だけで、project と論文の skill は
それぞれの directory にあります（`./hub relink`）。

### 量を測る・減らす

- `./hub doctor` の最後の表が、各階層で毎回読み込まれる量です（[reference.md](reference.md) の「毎回読み込まれる指示の量」）。
- `tests/test_instructions.py` は template の大きさに上限を置いています（`AGENTS.md` は 12,400 バイト、runops 用の節は 1,500 バイト、obsops 用の節は 2,000 バイト）。
  上限を上げるのは、足す行が上の基準に当たり、ほかに削れる行が無いときだけです。
- 行を消してよいか迷うときは、消した版と残した版で同じ依頼を数件流し、振る舞いが変わらなければ消します。
  変わったら残し、理由を 1 行添えます。
- 既にある hub は `init` し直しても `AGENTS.md`・`.hub/member_section*.md`・各置き場の README・`.gitignore` を上書きしません。
  template を変えると、`./hub templates`（`init` と `doctor` の 1 行）が、その hub が前に見た template との差を見出しと規則の単位で
  示します。agent がそれを読んで hub の写しに取り込み、その hub で足された規則を残しながら縮めます。member の `## runops hub`
  の節は、`./hub relink` が `.hub/member_section*.md` から書き直すので、写しを直せば各 project に届きます。
- `templates/` に hub へ写す file を足したら、`lib/hubops/template_diff.py` の `COPIED` にも足します（足さないと変更が知らされません）。

## テストと配布物チェック

```bash
python3 -m unittest discover -s tests -t tests
uv build
python3 tests/check_distribution.py dist
```

- 単体テストには Python 3.11 以上を使います。Matplotlib と NumPy がない場合は `slidefig` の描画テストがスキップされます。
  HPC では、テストを実行できるノードと資源の上限を利用環境の規則で確認してください。
- `tests/check_distribution.py` は wheel と sdist をそれぞれ `uvx` で実行し、キャッシュ削除後の `./hub`、project の attach・detach、編集した規則を保持する再初期化を確かめます（`uv` とネットワーク接続を使います）。

## README の図

`.github/assets/hero-*.svg` と `pipeline-*.svg` は `.github/assets/readme_art.typ`（Typst）から作ります。文言や配置を変えたら
source を直し、4 枚を作り直します。README は main の SVG を URL で読むので、merge すると PyPI の頁の図も替わります。

```bash
python3 .github/assets/make_readme_art.py --font-path <IBM Plex の font の directory>
```

書体は IBM Plex Mono と IBM Plex Sans JP（OFL。<https://github.com/google/fonts> の `ofl/ibmplexmono`・`ofl/ibmplexsansjp`）で、
SVG には輪郭で入ります。図の文言を変えたら、`make_readme_art.py` の `FIGURES`（SVG の `<desc>`）と README の `alt` も合わせます。

## PyPI への公開

`hubops` は PyPI の Trusted Publishing で公開します（token を置かない）。GitHub で release を publish すると、
`.github/workflows/publish.yml` が wheel と sdist を作り、`twine check` の後に PyPI へ上げます。

1. 初回だけ PyPI で、project `hubops` の pending publisher を足す（owner `Nkzono99`、repository `hubops`、
   workflow `publish.yml`、environment `pypi`）。
2. `pyproject.toml` と `lib/hubops/__init__.py` の version を上げ、`uv build`・`uvx twine check --strict dist/*`・
   `python3 tests/check_distribution.py dist` を通す。
3. `v<version>` の tag で GitHub の release を作る。公開後は `uvx hubops init DIR` で入る。

PyPI の頁には README がそのまま出るので、README の画像と link は GitHub の絶対 URL で書きます。
