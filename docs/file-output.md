# 出力ファイルの形

外部ツールが読むための約束。**キー名・列名・語を変えない。** 足すときは末尾に。
書き出しは一時ファイルに書いてから置き換える。文字コードは UTF-8。

## state.txt

改行なしの 1 語: `選曲画面` / `プレイ中` / `プレイ終了` / `待機`。
判定できない間は書き換えず、直前の状態を保つ。

## result.json

```json
{
  "stamp": "20260102-030405",
  "time": "2026-01-02 03:04:05",
  "uid": null,
  "music": {"uid": null, "id": null, "title": "曲名", "subtitle": null, "star": null},
  "course": 2,
  "course_name": "むずかしい",
  "play": {"score": 700000, "good": 200, "ok": 50, "bad": 10, "combo": 120, "renda": 60, "crown": 2},
  "score": 700000,
  "crown": 2,
  "crown_name": "クリア",
  "new_best": true,
  "new_crown": true
}
```

- `course`: 0 かんたん / 1 ふつう / 2 むずかしい / 3 おに / 4 おに(裏)
- `crown`: -1 未プレイ / 0 未クリア / 2 クリア / 3 フルコンボ / 4 ドンダフル
- `uid` は使わない欄で、いつも `null`
- 読めなかった値は `null`
- `new_best` / `new_crown`: 判定していないときは `null`、`plays.tsv` では空欄

## plays.tsv

`stamp uid title course course_name score good ok bad combo renda crown crown_name best_before
best_after new_best new_crown fast slow timing_ms`（タブ区切り、見出しあり）。
`uid` / `fast` / `slow` / `timing_ms` は空欄にする。
曲名と自己ベストの列（`title` `best_before` `best_after` `new_best` `new_crown`）も、まだ空欄になる。

## shots/

`<stamp>.png`。完成したリザルト画面を、取り込んだままの大きさで残す。ゲームの画像なので公開しない。

## dondafolio.sqlite3

プレイ履歴の SQLite。表の形は変わることがあるので、外部ツールはほかのファイルを読む。

## scores.tsv

`uid title subtitle course course_name star score good ok bad combo renda crown crown_name play_count`
（タブ区切り、BOM 付き）。
