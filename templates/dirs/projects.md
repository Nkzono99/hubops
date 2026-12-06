# projects/

simulation や観測解析の project（runops・obsops の project）への symlink を置く場所です。実体は hub の外にあります。

- 新しく作る: `./hub new NAME SIM... --desc "目的"`
- 既にある project を加える: `./hub attach NAME PATH SIM --desc "目的"`
- グループに分ける: `./hub move NAME GROUP`（`projects/GROUP/NAME` になります）
- 全体を見る: `./hub sync` → `./hub status`

agent に「〜を計算したい」と頼めば、ここに project を作るところから進めます。
