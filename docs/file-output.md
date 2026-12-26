# 出力ファイルの形

外部ツールが読むための約束。**キー名・列名・語を変えない。** 足すときは末尾に。
書き出しは一時ファイルに書いてから置き換える。文字コードは UTF-8。

## state.txt

改行なしの 1 語: `選曲画面` / `プレイ中` / `プレイ終了` / `待機`。
判定できない間は書き換えず、直前の状態を保つ。

演奏の前に曲名を出す画面でも `選曲画面` になる。**やり直したときも `プレイ中` → `選曲画面` → `プレイ中` と変わる**ので、
`プレイ中` に変わった回数が、遊び始めた回数になる。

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
  "new_crown": true,
  "score_type": "通常",
  "support": false,
  "auto": false
}
```

- `course`: 0 かんたん / 1 ふつう / 2 むずかしい / 3 おに / 4 おに(裏)
- `crown`: -1 未プレイ / 0 未クリア / 2 クリア / 3 フルコンボ / 4 ドンダフル
- `uid`・`music.uid`・`music.id` は使わない欄で、いつも `null`
- `music.title`: 曲名。[曲リスト](song-list.md)を渡していないか、曲名が決まらなければ `null`
- `music.subtitle` と `music.star`: 曲リストに書かれた副題と、遊んだ難易度の★。
  同じ曲名の曲が 2 つ以上あって曲が決まらないときは、どちらも `null`。
  副題が空のときと、難易度か★が分からないときも、それぞれ `null`（上の例は、副題も★も書かれていない曲）
- 読めなかった値は `null`
- `new_best`: このプレイで自己ベストのスコアを更新したか。`true` / `false`。判定しなかったときは `null`
- `new_crown`: このプレイで自己ベストの王冠を更新したか。`true` / `false`。判定しなかったときは `null`
- `score_type`: スコアの種類。`"通常"` / `"真打"`。読めなければ `null`
- `support`: 演奏オプションの「サポート」（演奏の補助）を付けたか。`true` / `false`。分からなければ `null`
- `auto`: 演奏オプションの「オート」（自動演奏）を付けたか。`true` / `false`。分からなければ `null`

同じ譜面でも、スコアの種類で点の付き方がまったく違う。
**自己ベストは、譜面とスコアの種類の組ごとに別に持つ。`score_type` が `null` の結果では自己ベストを更新しない。**

オートとサポートの結果は、自力の記録ではない。オートの結果はドンダフルコンボになる。
**自己ベストは、`support` と `auto` がどちらも偽の結果だけで更新する。分からないときも更新しない。**
曲（曲リストのどの曲か）か難易度が分からない結果でも更新しない。
履歴（`plays.tsv` と SQLite）には、オートやサポートの結果も残す。

自己ベストのスコアは、前より高いときだけ、良・可・不可・コンボ・連打と一緒に置き換える。同点なら前のまま。
王冠はスコアとは別に、一番良いものを残す。スコアの低い回の王冠でも更新する。

比べる相手は、このツールで記録した結果だけ。**初めて記録した譜面では、スコアが読めていれば `new_best` は真になる。**
`new_crown` は、王冠がクリア以上のときだけ真になる。

`new_best` と `new_crown` は、次のとき空（`result.json` では `null`、`plays.tsv` では空欄）になる。

- 上に書いた、自己ベストを更新しない結果。どちらも空になる
- SQLite に書けなかったか、書き終わる前に止められた。どちらも空になる
- スコアか王冠の片方だけが読めなかった。読めなかったほうの判定だけが空になる
- 前の自己ベストに、比べるスコアか王冠が無い（読めた記録がまだ無い）。その判定だけが空になる

## playing.json

`watch --record` のときだけ、プレイが始まるたびに上書きする。やり直しや、途中でやめたプレイでも書く。
`state.txt` が `プレイ中` になるより**先に**書くので、`プレイ中` を見てから読めばよい。

```json
{
  "stamp": "20260102-030405",
  "time": "2026-01-02 03:04:05",
  "uid": null,
  "music": {"uid": null, "id": null, "title": "曲名", "subtitle": null, "star": null},
  "course": null,
  "course_name": null
}
```

- キーの意味は `result.json` と同じ。`time` は `プレイ中` と分かった時刻で、`result.json` の `time` とは違う
- `course`・`course_name`・`music.star` は、始まりの画面に難易度が出ないので、いつも `null`
- 曲名が分からなくても書き、`music` の値がすべて `null` になる。前のプレイの曲名は残らない

## plays.tsv

`stamp uid title course course_name score good ok bad combo renda crown crown_name best_before
best_after new_best new_crown fast slow timing_ms score_type support auto`（タブ区切り、見出しあり）。
`uid` / `fast` / `slow` / `timing_ms` は空欄にする。
`title` は `result.json` の `music.title` と同じ。`null` なら空欄。
`best_before` と `best_after` は、このプレイの前と後の自己ベストのスコア。更新しなかったときは同じ値になる。
前の記録が無ければ `best_before` は空欄。スコアの読めた記録がまだ無ければ、どちらも空欄。
`new_best` と `new_crown` は、`result.json` の同じ名前の値と同じ意味で、更新したら `1`、しなかったら `0`。
自己ベストを判定しなかった結果では、この 4 つの欄がすべて空欄になる。
後から書き直した行でも、4 つの欄はそのプレイの時点の値になる。
`score_type` は `通常` / `真打`。読めなければ空欄。
`support` と `auto` は、付けていれば `1`、付けていなければ `0`。分からなければ空欄。

`score_type` `support` `auto` の列が無い古いファイルに記録を足すときは、先に見出しと既存の行の末尾に足りない列を足す。
既存の値は変えず、足した欄は空にする。直せない（UTF-8 のタブ区切りとして読めないなど）ファイルには書かない。

## shots/

`<stamp>.png`。完成したリザルト画面を、取り込んだままの大きさで残す。ゲームの画像なので公開しない。

## dondafolio.sqlite3

プレイ履歴と自己ベストの SQLite。表の形は変わることがあるので、外部ツールはほかのファイルを読む。

曲を見分けるため、ゲームの画面から切り出した曲名の画像の形（白黒）も入る。**このファイルは公開しない。**

## scores.tsv

`uid title subtitle course course_name star score good ok bad combo renda crown crown_name play_count
score_type`（タブ区切り、BOM 付き）。

1 行は、譜面とスコアの種類の組 1 つの自己ベスト。同じ譜面に `通常` と `真打` の 2 行があることもある。
`play_count` は、このツールで記録した、自己ベストの対象になる結果の数。分からない値は空欄。
