# Issue の作り方

所有者と、所有者に頼まれて Issue を作る AI（Claude Code など）のための決まり。
自動開発（[autodev.md](autodev.md)）が計画で作る Issue は対象外で、マイルストーンと親の Issue は付かない。要るなら所有者が付ける。

**Issue は、作った時点で誰でも読める。** 個人名、メールアドレス、個人の環境のパスのほか、
所有者が公開すると言っていない構想や、手元のメモにしか無いことを書かない。迷ったら、作る前に所有者に尋ねる。

## 決めること

| 項目 | 決め方 |
|---|---|
| マイルストーン | 今ある機能の改善と不具合の修正は早い版、新規機能は後の版に入れる。それぞれの版の範囲は、マイルストーンの説明に書いてある。公開済みの版には入れない。決められなければ所有者に尋ねる |
| 親の Issue | 同じマイルストーンの公開用の Issue（「1.2.0 を公開する」の形。ラベル `autodev:check`）の Sub-issue にする |
| ラベル | `bug`、`enhancement`、`documentation` のどれか。使い分けは [autodev.md のラベル](autodev.md#ラベル) |
| `autodev` と、それで始まるラベル | **所有者が頼んだときだけ付ける。** `autodev` は、付けるとすぐに実装が始まる |
| `Depends on` | 先に終わる必要のある Issue があれば、本文に `Depends on #12, #34` だけの行を書く。1 つ前の版が公開されるまで始めないものには、その版の公開用の Issue も書く |

- 構想だけのもの（題名の頭が「【構想】」）には、マイルストーンも親の Issue も付けない
- Sub-issue は、進み具合を見るためのもの。自動開発の順番は `Depends on` とラベルで、実機での確認を頼む時期はマイルストーンで決まるので、
  Sub-issue にしただけでは何も変わらない。**マイルストーンを付け忘れると、その Issue を待たずに実機での確認を頼んでしまう**
- 本文には、背景、やること、完了条件、関係するファイルを書く。自動開発は、リンク先を読まずに本文だけで実装する

## 手順

1. 同じ内容の Issue が無いか、閉じたものも含めて探す

   ```
   gh issue list --state all --search "<言葉>"
   ```

2. マイルストーンと、公開用の Issue の番号を調べる

   ```
   gh api "repos/{owner}/{repo}/milestones" --jq '.[] | "\(.title): \(.description)"'
   gh issue list --label autodev:check --json number,title,milestone
   ```

3. 作る。`autodev` は、ここでは付けない

   ```
   gh issue create --title "<題名>" --body-file <本文のファイル> --milestone "<1.2 など>" --label enhancement
   ```

4. 公開用の Issue の Sub-issue にする。渡すのは番号ではなく `id`（Bash で動かす）

   ```
   id=$(gh api "repos/{owner}/{repo}/issues/<作った番号>" --jq .id)
   gh api "repos/{owner}/{repo}/issues/<公開用の番号>/sub_issues" -F sub_issue_id="$id" --silent
   ```

5. 所有者が自動開発に任せると言ったときだけ、最後に `autodev` を付ける。`autodev:low` も付けるなら、`autodev` より先に付ける

マイルストーンを変えるときは、親の Issue も新しい版のものに変える。4 の 2 行目に `-F replace_parent=true` を足す。

## 新しい版を足すとき

1. マイルストーンを作り、説明に版の範囲を 1 行で書く
2. 公開用の Issue「<版> を公開する」を、前の版のものを元に作り、マイルストーンとラベル `autodev:check` を付ける。`autodev` は付けない
3. その版の Issue を Sub-issue にする。本文に番号を並べない。後から増えたときに、ずれるため
