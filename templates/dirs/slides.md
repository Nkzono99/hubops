# slides/

進捗スライドの置き場です。結果 1 つを card 1 つとして足し、発表ごとの deck を PDF と HTML にします。

- deck を作る: `./hub slides new YYYYMMDD`
- 結果を足す: agent に「この結果を進捗スライドに追加しておいて」と頼む（skill `hub-slides`）
- 作る・見る: `./hub slides build DECK`、`./hub slides status`
- 発表した後: `./hub slides archive DECK`
