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
| 急ぎの作業があるとき | Issue を書いてラベル `autodev` を付ける（すぐに動き出す） |
| `autodev:needs-human` が付いたとき | 書いてある作業をしてコメントし、ラベルを外す。PR の確認ならマージするか閉じる |
| `autodev:blocked` が付いたとき | 3 回失敗した Issue。書き直してラベルを外すか、閉じる |

`autodev:needs-human` と `autodev:blocked` は所有者に割り当てるので、GitHub の通知が届きます。

## ラベル

名前が `autodev` で始まる 4 つは自動開発用です。付け外しするのは、所有者と自動開発だけです。

| ラベル | 付ける人 | 外す人 | 付いたときにすること |
|---|---|---|---|
| `autodev` | 所有者。自動開発が計画で作った Issue には自動で付く | 自動開発に任せるのをやめるとき、所有者 | 所有者が付けると、すぐに動き出す |
| `autodev:needs-human` | 自動開発。人間の作業、PR の確認、マージのどれかが要るとき。所有者が付けて止めてもよい | 所有者 | コメントに書いてある作業をして、結果をコメントに書いてから外す。PR をマージすれば Issue も閉じるので、外さなくてよい。PR を閉じたなら、理由をコメントに書いて外すか、Issue も閉じる |
| `autodev:blocked` | 自動開発。3 回失敗したとき | 所有者 | 失敗の理由を読み、Issue を書き直してから外すか、閉じる |
| `autodev:goals-done` | 自動開発。今の目標で進められる作業が無いと知らせる Issue に付く | 外さない | `GOALS.md` を書き換えるか、止まっている Issue を片付ける。知らせの Issue は、`main` か止まっている Issue が変わると、その後の回で自動で閉じる |

- `autodev:needs-human` か `autodev:blocked` が付いている間は、`autodev` が付いていても着手しない。同じ計画で後に続く Issue も待つ
- この 2 つは、外してもすぐには動き出さない。次の定期実行を待つか、`gh workflow run autodev.yml` で動かす
- 失敗の回数は、ラベルを外しても 0 に戻らない。`autodev:blocked` を外した後は、1 回の失敗でまた付く。大きく書き直すなら、新しい Issue にする
- ラベルの名前は `autodev/flow.py` と `autodev/prompts/plan.md` にも書いてある。`autodev` は `autodev.yml` の起動条件にもある。
  GitHub とコードがずれている間に動くと、止めた Issue に着手する。変えるときは、自動開発を止めてから両方を変える

一般の Issue には次を使います。付けても自動開発は動きません。

| ラベル | 使い道 |
|---|---|
| `bug` | 不具合。不具合報告のテンプレートが付ける |
| `enhancement` | 機能の追加や改善。要望のテンプレートが付ける |
| `documentation` | 文書だけの変更 |
| `question` | 使い方などの質問 |

## 利用者の報告や要望を任せるまで

自動開発は、所有者と自動開発が書いた Issue とコメントしか読みません。ほかの人の Issue は、`autodev` を付けても実装しません。

1. 所有者が内容を確かめる。足りないことは、元の Issue で尋ねる
2. 進めるなら、所有者が新しい Issue を自分の言葉で書く。背景、やること、完了条件、関係するファイルを書き、元の Issue の番号を添える。
   本文は AI への指示になるので、報告の文章やログをそのまま貼らない。リンク先は AI には読めないので、要ることは本文に書く
3. 新しい Issue に `autodev` を付ける
4. 新しい Issue が閉じたら、元の Issue で知らせて閉じる。元の Issue は自動では閉じない

## 自動開発に任せないもの

次は `autodev/guard.py` が機械的に止めます。手元で作業してください。

| 扱い | 対象 |
|---|---|
| 変更を捨てる（失敗に数える） | `.github/`、`.claude/`、`autodev/`、`GOALS.md`、`.gitattributes`、`.mcp.json`、画像などのバイナリ、リンク、認証情報や個人の環境のパスを含む変更 |
| 人間の確認に回す | `LICENSE`、`pyproject.toml`、`CLAUDE.md`、`conftest.py`、`scripts/check.py`、`tests/test_layers.py`、`tests/test_autodev.py`、依存や検査の設定、`.gitignore`（除外を足すだけなら通す）、テストのファイルの削除、3000 行を超える変更 |

捨てる対象が 1 つでも混ざると、変更の全体を捨てます。ゲームの実機や実画像が要る作業も、AI だけでは終わりません。

## 手元の作業と重ならないようにする

所有者か自動開発の開いている PR の本文に `Closes #番号` があれば、その Issue には着手しません。同じ計画で後に続く Issue も待ちます。

1. 自分で進める Issue は、作業を始める前に PR を作る（下書きでよい）
2. PR の本文に `Closes #番号` を書く

自動開発が実装している途中に PR を作ったときも、その回の変更は捨てられます。

## PR の `ci` が動いていないとき

自動開発の PR では、`ci` が承認待ちのままになるか、マージ済みなのに失敗と出ます。自動開発がマージした後の `main` でも、`ci` は動きません。
GitHub が、Actions の作った PR と push では、ほかのワークフローを自動で始めないためです。
**自動でマージされた変更は、PR を作る前に `autodev` の `verify` が Windows と Linux で全テストを通しています。**

人の確認に回った PR は、待つ間に `main` が進むと、合わせた状態を確かめていません。マージする前に次をします。

1. PR の画面で、`main` より遅れていれば「Update branch」を押す。競合していれば、手元で `main` を取り込んで直す
2. `ci` が承認待ちなら、PR の画面で実行を承認する
3. `ci` が Windows と Linux の両方で通ってからマージする

## 止める・調整する

| 操作 | コマンド |
|---|---|
| 止める | `gh variable set AUTODEV_ENABLED --body false` |
| 再開する | `gh variable set AUTODEV_ENABLED --body true` |
| 5 時間枠の使用率の上限（既定 60%） | `gh variable set AUTODEV_LIMIT_5H --body 60` |
| 週枠の使用率の上限（既定 60%） | `gh variable set AUTODEV_LIMIT_WEEK --body 60` |
| 1 日の上限（既定 6 回） | `gh variable set AUTODEV_DAILY_LIMIT --body 3` |
| モデル（既定 opus） | `gh variable set AUTODEV_MODEL --body sonnet` |
| 今すぐ 1 回動かす | `gh workflow run autodev.yml` |

## 利用枠の使いすぎを防ぐ

定期実行は、始める前に Claude の利用枠の使用率を調べます。5 時間枠か週枠のどちらかが上限以上なら、何もせずに終わります。
枠がリセットされると、次の定期実行から自動で再開します（最大で 4 時間ほど後）。

- 計画をした回は、実装の前にもう一度調べる。実行の途中では止めないので、上限を少し超えることはある
- 所有者が Issue にラベル `autodev` を付けた回と、手動で動かした回は、使用率と 1 日の回数の上限に関係なく動く。
  ただし、利用枠そのものを使い切っていると動かない
- 頼んだ Issue は、実行中の回が終わってから始まる。待てるのは 1 件だけなので、続けて頼むと古いほうは定期実行に回る。
  急ぐなら `gh workflow run autodev.yml` で動かす
- 使用率を読めないときは進めず、実行を失敗にして GitHub の通知で知らせる
- 1 日の回数に数えるのは、定期実行のうち AI が計画か実装をした回だけ

使用率は Claude Code の出力（`rate_limit_event`）から読みます。公式の文書に無い項目なので、
`CLAUDE_CODE_VERSION` を上げるときは、読めることを確かめてください。

## 安全のための作り

- AI のジョブには GitHub への書き込みの権限が無い。書き込みは `autodev/flow.py` だけが行う
- AI が書いたコードの最終確認は、認証情報の無い別のマシンで行う
- 所有者とこの仕組みが書いた Issue とコメントしか、AI に渡さない
- `autodev/guard.py` が、仕組み自体の変更・バイナリ・認証情報を捨て、依存・決まり・利用条件の変更を人間に回す
  （`.gitignore` は、除外を足すだけなら通す）。
  AI の承認では覆らない

認証は `claude setup-token` のトークン（有効期間 1 年）をシークレット `CLAUDE_CODE_OAUTH_TOKEN` に登録します。
切れたら登録し直してください。Claude のサブスクリプションの利用枠は、普段の利用と共有です。
