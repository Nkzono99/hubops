# 開発・テスト

## clone 方式での初期化

コードの編集をすぐ hub へ反映したい場合は、repository への symlink 方式で初期化できます。

```bash
git clone https://github.com/Nkzono99/hubops.git
cd hubops
./hub init ~/work/dev-hub
```

## 構成

- `src/hubops/` が `hubops init` の入口で、`hub`・`lib/`・`templates/`・`skills/` を配布します。
- `lib/*.py` は `RUNOPS_HUB_DIR`（`./hub` が設定する）を hub directory として扱います。
- Python は `uvx` 仮想環境への symlink を解決して `.hub/python` に記録し、通常の Python 3.11 以上も利用できます。
- `vscode/` は hub を VS Code で見るための拡張の試作です（project の一覧、hub auto の対象と設定、エクスプローラーの印、
  あなた待ちの提案・質問への返事）。hub の file は読むだけで、返事は確認の後に `./hub auto` を端末で実行して伝えます。
  PyPI の配布物には入りません。入れ方とテストは [vscode/README.md](../vscode/README.md)。

## テストと配布物チェック

```bash
python3 -m unittest discover -s tests -t tests
uv build
python3 tests/check_distribution.py dist
```

- 単体テストは標準ライブラリだけで動きます（Python 3.11 以上）。HPC では環境の規則に従って計算ノードで実行してください。
- `tests/check_distribution.py` は wheel と sdist をそれぞれ `uvx` で実行し、キャッシュ削除後の `./hub`、project の attach・detach、編集した規則を保持する再初期化を確かめます（`uv` とネットワーク接続を使います）。

## PyPI への公開

`hubops` は PyPI の Trusted Publishing で公開します（token を置かない）。GitHub で release を publish すると、
`.github/workflows/publish.yml` が wheel と sdist を作り、`twine check` の後に PyPI へ上げます。

1. 初回だけ PyPI で、project `hubops` の pending publisher を足す（owner `Nkzono99`、repository `hubops`、
   workflow `publish.yml`、environment `pypi`）。
2. `pyproject.toml` と `src/hubops/__init__.py` の version を上げ、`uv build`・`uvx twine check --strict dist/*`・
   `python3 tests/check_distribution.py dist` を通す。
3. `v<version>` の tag で GitHub の release を作る。公開後は `uvx hubops init DIR` で入る。

PyPI の頁には README がそのまま出るので、README の画像と link は GitHub の絶対 URL で書きます。
