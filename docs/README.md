# 開発者向けのドキュメント

アプリの使い方は、[使い方のページ](https://freedom645.github.io/Donderfolio/)を見てください。
ここにあるのは、コマンドでの使い方、作り、出力の形、運用の説明です。

## 開発を始める

Python 3.11 以降が要ります。リポジトリの直下で次を打つと、部品を入れて、すべての検査とテストを行います。

```
python -m pip install -e ".[dev]"
python scripts/check.py
```

守ることと作りは [`CLAUDE.md`](../CLAUDE.md) にあります。

## 機能ごとの説明

どこまで実機で確かめたかも、それぞれのドキュメントに書いてあります。

| ドキュメント | 内容 |
|---|---|
| [watch.md](watch.md) | 画面を見続けて `state.txt` を書き、リザルトを記録する |
| [gui.md](gui.md) | ウィンドウのボタンで監視を始めて止め、自己ベストとプレイ履歴を表で見る |
| [stream.md](stream.md) | OBS・スマホ向けページの使い方。利用者向け |
| [stream-dev.md](stream-dev.md) | 表示ページの仕様、コマンドでの始め方、実機での確かめ方 |
| [glossary.md](glossary.md) | ドキュメント、アプリの画面、ログで使う用語の一覧 |
| [import-scores.md](import-scores.md) | 前からある自己ベストを `scores.tsv` から一度だけ取り込む「スコアインポート」の使い方。利用者向け |

## データと画像認識

| ドキュメント | 内容 |
|---|---|
| [file-output.md](file-output.md) | 保存先フォルダに出力するファイルの一覧。利用者向け。後半は、ほかのツールから読むための約束 |
| [song-list.md](song-list.md) | 楽曲リストの形と出どころ、曲名の決め方 |
| [chart-table.md](chart-table.md) | 自分で用意した難易度表に自己ベストを重ねて表示する方法と、ファイル形式。利用者向け |
| [screen-layout.md](screen-layout.md) | ゲームの画面の座標 |
| [check-images.md](check-images.md) | 手元のスクリーンショットで読み取りを確かめる。認識用データの作り方 |

## 配布と運用

| ドキュメント | 内容 |
|---|---|
| [release.md](release.md) | 配布する zip の中身、版の上げ方、公開の手順 |
| [`CHANGELOG.md`](../CHANGELOG.md) | 版ごとの、利用者に関係する変更。書き方と時期は release.md |
| [maintainer/autodev.md](maintainer/autodev.md) | GitHub Actions による自動開発の仕組みと止め方。所有者向け |
| [maintainer/issues.md](maintainer/issues.md) | Issue の作り方。マイルストーン、ラベル、親の Issue の決め方と、公開の前に次の版の Issue を見直す決まり。所有者と、手元で動かす AI 向け |
| [maintainer/sharing-form.md](maintainer/sharing-form.md) | 利用者が送る曲名のデータの受け取り方と、フォームの作り方。所有者向け |
| [maintainer/report-form.md](maintainer/report-form.md) | 不具合の報告フォームの中身と、回答の扱い。所有者向け |
| [`SECURITY.md`](../SECURITY.md) | 脆弱性の報告の受け方と、公開した zip の確かめ方 |
| [`GOALS.md`](../GOALS.md) | 自動開発に渡す目標。人間が書く |
