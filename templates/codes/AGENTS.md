# $name（codes）

${intro}
- `main` の checkout（`$checkout`）では作業しない。変更ごとに `./hub codes worktree $name TOPIC` で `worktrees/TOPIC` に worktree を切る。
- build・テストの job script と出力は `working/TOPIC/` に置く。
