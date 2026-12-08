# projects/

simulation や観測解析の project（runops・obsops の project）への symlink を置く場所です。実体は hub の外にあります。

- 新しく作る: `./hub new NAME SIM... --desc "目的"`
- 既にある project を加える: `./hub attach NAME PATH SIM --desc "目的"`
- グループに分ける: `./hub move NAME GROUP`（`projects/GROUP/NAME` になります）
- 全体を見る: `./hub sync` → `./hub status`

agent に「〜を計算したい」と頼めば、ここに project を作るところから進めます。

## agent が project を加える・作る手順

人に `attach` などのコマンドを実行してもらう前提にせず、依頼の path と目的を使って agent が行います。

1. `runo` が使えるか確かめる。無ければ次を実行し、tool の bin directory をこの session の PATH に加える。
   既に使える runops は、この準備のために更新しない。

   ```bash
   uv tool install --python 3.11 --from git+https://github.com/Nkzono99/runops runops
   export PATH="$(uv tool dir --bin):$PATH"
   ```

   obsops project を扱うなら `obso` も要る。無ければ `uv tool install git+https://github.com/Nkzono99/obsops`
   で入れる。解析スクリプトを動かす Python（sopran などの venv）にも obsops が要るので、その project の
   `obso doctor` で確かめる。
2. 既存 project を加える依頼なら、指定された directory の `runops.toml` か `obsops.toml` と、`AGENTS.md` を読む。
   simulator（obsops project なら扱うデータ）と目的を確かめ、`./hub attach NAME PATH SIM... --desc "目的"` で加える
   （obsops project では SIM を省ける）。名前と説明は内容から決め、path や対象が分からなければ、その不足だけを聞く。
3. 新しい計算や解析を始める依頼なら、まず既存 project の続きで扱えるか調べる。新規なら
   `./hub new NAME SIM... --desc "目的"` を使い、作成先の `AGENTS.md` と `runo context` に従う。衛星観測データの解析なら
   `./hub new NAME obsops --desc "目的"` で obsops project を作り、`obso context` に従う。
   simulator の設定・計算資源・投入の確認は project 側の規則に従う。
4. `--desc` は hub の `AGENTS.md` の表に入る 1 行なので、目的だけを書く。
5. 追加後は `./hub context` と `./hub relink --check` で入口と skill を確かめ、何を加えたかと次にできることを短く返す。
