# CLAUDE.md — Donderfolio

画面の画像認識だけで太鼓の達人のプレイ結果を記録する Windows 用ツール。
何を作るかは `GOALS.md`、画面の座標は `docs/screen-layout.md`、出力の形は `docs/file-output.md`。

## 絶対に守ること

- **ゲームのプロセスに触れない。** メモリの読み書き、注入、フック、ゲームファイルの読み取りや変更をしない。
  ゲームから得てよいのは、窓の位置と、窓がフォーカス中かと、取り込んだ画面だけ
- **ゲームの画像・音・フォントをリポジトリや配布物に入れない。** 切り抜いたテンプレートも同じ。
  テストの画像はコードで合成する。テンプレートが要るなら利用者の PC で作る
  - 例外: 多くの画像を種類ごとに平均し、粗い升目（1 種類 36 升まで）と 16 段までに丸めた、元の画像や字の細かい輪郭・書体に戻せない数値は、
    同梱してよい（`src/donderfolio/data/features.json`）。作り方と理由を `docs/check-images.md` に書く。1 枚の画像だけから作らない
  - 例外: 曲名の字は、OCR で決まらない曲に限り、2 枚以上の画像から作った、1 字あたり 16 升（4×4。1 字の曲名は 24 升）・16 段までの数値を同梱してよい（`src/donderfolio/data/titles.json`）
  - 例外: 配信の例として使い方のページと README に載せる `site/images/stream.png` の 1 枚は、所有者の判断で、引用として入れてよい。
    出どころを画像の下に書き、配布する zip には入れない。ほかの画像には広げない
- **他者の著作物やデータを入れない。** ただし、引用の範囲であれば、出どころと入れる理由をドキュメントに書いて入れてよい
  （例: `docs/song-list.md` の曲名の一覧）。必要な項目だけにし、有志の難易度表の中身や Wiki の表を丸ごと写さない。
  ゲームの画像・音・フォントには当てはまらない（上の例外のほかは入れない）。テストの曲名は架空のものにする
- **勝手に外へ通信しない。** 利用者が操作したときだけ。
  例外は、利用者が同意した、起動時の更新の確認（GitHub への最新バージョンの問い合わせだけ。初期値はオフ）
- **個人名・メールアドレス・個人の環境のパスを成果物に書かない**
- **読めなかった値は `None` にする。** 推測で埋めない。誤った記録は、記録が無いことより悪い
- 出力ファイルのキー名・列名を変えない。足すときは末尾に

## 作り

- 依存の向きは `infra -> adapters -> application -> domain` の一方通行
  - `domain`: 値と規則。標準ライブラリだけ
  - `application`: 処理の流れ。外の世界は `Protocol` で受け取る
  - `adapters`: 画像認識、ファイル、GUI、配信
  - `infra`: Windows の API、サーバの待ち受け
- 先に作ってある部品（使う側はまだ無い。作り直さずに使う）
  - `adapters/files.py` ファイル出力、`adapters/store.py` SQLite、`domain/bests.py`・`summary.py`・`keycount.py` 集計
  - `infra/server.py` 配信サーバ、`adapters/protocol.py` そのメッセージ、`browser_source/` OBS とスマホ用のページ
  - `infra/keyinput.py` と `domain/keys.py` キー入力の表示
  - `uid` はこのツールが曲に振る番号。外へ出すファイルでは空にする
- Windows 専用の import は関数の中で行い、Linux でもテストが通るようにする
- 画像は BGR の `numpy.ndarray`、1920×1080 に正規化してから扱う

## ブランチ

開発は `main`。公開中の版のドキュメントと使い方のページは `releases`。利用者向けのリンクは `blob/releases/` にする。決まりは `docs/release.md` の「ブランチ」

## Issue

Issue を作る前に `docs/maintainer/issues.md` を読み、マイルストーン、ラベル、親の Issue をそろえる

## 用語

ドキュメント、アプリの画面、ログ、表示ページの文は、`docs/glossary.md` の用語で書く。新しい用語は、先にそこへ足す

## 確認

```
python -m pip install -e ".[dev]"
python scripts/check.py
```

テストを弱める・消す・飛ばすことで通さない。
