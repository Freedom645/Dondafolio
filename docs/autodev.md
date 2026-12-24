# 自動開発の仕組み

4 時間ごとに GitHub Actions（`autodev.yml`）が動き、1 回につき Issue を 1 件進めます。

```
GOALS.md → 計画 → 実装 → 確認(Windows/Linux) → AI レビュー → 機械判定 → マージ
           (Issue が無いときだけ)     └── だめなら理由を Issue に残し、次の回でやり直す（3 回まで）
```

## 人間がすること

| いつ | 何を |
|---|---|
| 方向を変えたいとき | `GOALS.md` を書き換えて main に push する |
| 急ぎの作業があるとき | Issue を書いてラベル `autodev` を付ける（先に処理される） |
| `needs-human` が付いたとき | 書いてある作業をしてコメントし、ラベルを外す。PR の確認ならマージするか閉じる |
| `blocked` が付いたとき | 3 回失敗した Issue。書き直してラベルを外すか、閉じる |

`needs-human` と `blocked` は所有者に割り当てるので、GitHub の通知が届きます。

## 止める・調整する

| 操作 | コマンド |
|---|---|
| 止める | `gh variable set AUTODEV_ENABLED --body false` |
| 再開する | `gh variable set AUTODEV_ENABLED --body true` |
| 1 日の上限（既定 6 回） | `gh variable set AUTODEV_DAILY_LIMIT --body 3` |
| モデル（既定 opus） | `gh variable set AUTODEV_MODEL --body sonnet` |
| 今すぐ 1 回動かす | `gh workflow run autodev.yml` |

## 安全のための作り

- AI のジョブには GitHub への書き込みの権限が無い。書き込みは `autodev/flow.py` だけが行う
- AI が書いたコードの最終確認は、認証情報の無い別のマシンで行う
- 所有者とこの仕組みが書いた Issue とコメントしか、AI に渡さない
- `autodev/guard.py` が、仕組み自体の変更・バイナリ・認証情報を捨て、依存や決まりの変更を人間に回す
  （`.gitignore` は、除外を足すだけなら通す）。
  AI の承認では覆らない

認証は `claude setup-token` のトークン（有効期間 1 年）をシークレット `CLAUDE_CODE_OAUTH_TOKEN` に登録します。
切れたら登録し直してください。Claude のサブスクリプションの利用枠は、普段の利用と共有です。
