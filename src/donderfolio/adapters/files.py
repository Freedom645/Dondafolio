"""ファイル出力（`state.txt` / `playing.json` / `result.json` / `plays.tsv` / `scores.tsv`）。

仕様は `docs/file-output.md`。外部ツールがファイル監視で読む前提なので、
**キー名・列名は変えない。** 足すときは末尾に足す。
"""
from __future__ import annotations

import codecs
import contextlib
import csv
import io
import json
import os
import time

from donderfolio.domain.screen import ScreenState

STATE_IDLE = ScreenState.IDLE.value
STATE_WORDS = tuple(state.value for state in ScreenState)

PLAYS_COLUMNS = ["stamp", "uid", "title", "course", "course_name", "score",
                 "good", "ok", "bad", "combo", "renda", "crown", "crown_name",
                 "best_before", "best_after", "new_best", "new_crown",
                 # この 3 列は画面から分からず、uid は外へ出さない番号なので、いつも空欄（docs/file-output.md）
                 "fast", "slow", "timing_ms",
                 "score_type", "support", "auto"]

SCORES_COLUMNS = ["uid", "title", "subtitle", "course", "course_name", "star",
                  "score", "good", "ok", "bad", "combo", "renda", "crown", "crown_name",
                  "play_count", "score_type"]


def write_atomic(path, text):
    write_bytes_atomic(path, text.encode("utf-8"))


def write_bytes_atomic(path, data, check=None):
    """check には、ディスクに書き終えた一時ファイルのパスを渡す。check が例外を出したら、置き換えない。"""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            if check:  # 書き終える前に置き換えると、停電で前の中身まで失うことがある
                f.flush()
                os.fsync(f.fileno())
        if check:
            check(tmp)
        _replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):  # 書けなかった理由のほうを伝える
            os.remove(tmp)
        raise


# **Windows では、読み手が開いている間ファイルを置き換えられない**
# （`os.replace` が PermissionError）。`state.txt` / `result.json` は外部ツールが
# ファイル監視で読む前提なので普通に起きる。重なる時間は短いので少し待って試し直す。
REPLACE_RETRIES = 50
REPLACE_WAIT = 0.02


def _replace(tmp, path):
    for remaining in range(REPLACE_RETRIES - 1, -1, -1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not remaining:
                raise
            time.sleep(REPLACE_WAIT)


class FileOutputs:
    """画面が変わるたびに `state.txt` を、リザルトのたびに `result.json` を上書きし、
    `plays.tsv` に 1 行足す。"""

    def __init__(self, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        self.state_txt = os.path.join(out_dir, "state.txt")
        self.result_json = os.path.join(out_dir, "result.json")
        self.plays_tsv = os.path.join(out_dir, "plays.tsv")
        self.playing_json = os.path.join(out_dir, "playing.json")
        self.state_text = None
        self.write_state(STATE_IDLE)

    def write_state(self, text):
        """`None` は判定できなかったことを表し、直前の状態を保つ。"""
        if text is None or text == self.state_text:
            return
        if text not in STATE_WORDS:
            raise ValueError(f"知らない状態です: {text}")
        self.state_text = None  # 途中で止められると、書けたかどうか分からない
        write_atomic(self.state_txt, text)
        self.state_text = text

    def write_result(self, payload):
        self.write_result_json(payload)
        self.append_play(payload)

    def write_result_json(self, payload):
        write_atomic(self.result_json, json.dumps(payload, ensure_ascii=False, indent=2))

    def write_playing_json(self, payload):
        """外部ツールが `プレイ中` を見てすぐ読むので、`state.txt` より先に書く。"""
        write_atomic(self.playing_json, json.dumps(payload, ensure_ascii=False, indent=2))

    def append_play(self, payload):
        append_play(self.plays_tsv, payload)


def _cell(value):
    return "" if value is None else value


def _flag(payload, key, default=False):
    """分からない（None）なら空欄。キーが無ければ default とみなす。"""
    value = payload.get(key, default)
    return "" if value is None else int(bool(value))


def append_play(path, payload):
    """1 行足す。失敗しても途中までの行は残さないので、同じ行を書き直してよい。

    すでにあるファイルに足りない列があれば、先に全体を新しい形に直す。直せなければ OSError。
    """
    play = payload.get("play") or {}
    row = {
        "stamp": payload["stamp"],
        "title": _cell((payload.get("music") or {}).get("title")),
        "course": _cell(payload["course"]),
        "course_name": _cell(payload["course_name"]),
        **{k: _cell(play.get(k)) for k in
           ("score", "good", "ok", "bad", "combo", "renda", "crown")},
        "crown_name": _cell(payload.get("crown_name")),
        "best_before": _cell((payload.get("best_before") or {}).get("score")),
        "best_after": _cell((payload.get("best_after") or {}).get("score")),
        "new_best": _flag(payload, "new_best"),
        "new_crown": _flag(payload, "new_crown"),
        "score_type": _cell(payload.get("score_type")),
        "support": _flag(payload, "support", None),
        "auto": _flag(payload, "auto", None),
    }
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    columns = _prepare_columns(path)
    with open(path, "ab", buffering=0) as f:
        size = f.tell()
        text = io.StringIO()
        w = csv.DictWriter(text, fieldnames=columns, restval="", delimiter="\t",
                           lineterminator="\n")
        if not size:
            w.writeheader()
        w.writerow(row)
        data = text.getvalue().encode("utf-8")
        try:
            if f.write(data) != len(data):
                raise OSError("書き込みが途中で終了")
        except BaseException:
            with contextlib.suppress(OSError):  # 書けなかった理由のほうを伝える
                f.truncate(size)
            raise


def correct_plays(path, corrections):
    """すでにある行の欄を直す。`corrections` は、stamp から、列名と新しい値の辞書を引く辞書。

    ファイル・行・列が無ければ、そこは何もしない。stamp が重なる行は、どれのことか分からないので直さない。
    直せなければ OSError で、ファイルは元のまま。監視している間は呼ばない（足した行が消えることがある）。
    """
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return
    rows = _parse_rows(data)
    if not rows:
        return
    columns = rows[0]
    if "stamp" not in columns:
        raise OSError("ヘッダーに列 stamp がありません")
    at = columns.index("stamp")
    found = {}
    for row in rows[1:]:
        if len(row) > at:
            found.setdefault(row[at], []).append(row)
    changed = False
    for stamp, values in corrections.items():
        matched = found.get(stamp, [])
        if len(matched) != 1:
            continue
        [row] = matched
        row += [""] * (len(columns) - len(row))
        for name, value in values.items():
            if name in columns:
                row[columns.index(name)] = _cell(value)
                changed = True
    if changed:
        _write_rows(path, data, rows)


def _write_rows(path, old, rows):
    """rows で全体を置き換える。元の中身 old に BOM があれば残す。"""
    text = io.StringIO()
    csv.writer(text, delimiter="\t", lineterminator="\n").writerows(rows)
    bom = codecs.BOM_UTF8 if old.startswith(codecs.BOM_UTF8) else b""
    write_bytes_atomic(path, bom + text.getvalue().encode("utf-8"))


def _prepare_columns(path):
    """`plays.tsv` に書く列の順番。足りない列のあるファイルは、末尾に空の列を足した形に置き換える。"""
    try:
        with open(path, "rb") as f:
            header = _parse_rows(f.readline())
            if not header:
                return PLAYS_COLUMNS  # 空のファイル。見出しから書く
            [columns] = header
            if "stamp" not in columns:
                raise OSError("ヘッダーに列 stamp がありません")
            missing = [c for c in PLAYS_COLUMNS if c not in columns]
            if not missing:
                return columns
            f.seek(0)
            data = f.read()
    except FileNotFoundError:
        return PLAYS_COLUMNS
    rows = [[*columns, *missing]]
    for number, row in enumerate(_parse_rows(data)[1:], start=1):
        if len(row) > len(columns):  # 足した列に、別の値が入ってしまう
            raise OSError(f"{number} 件目の欄が見出しより多く、列 {', '.join(missing)} を足せない")
        rows.append(row and row + [""] * (len(columns) - len(row) + len(missing)))
    _write_rows(path, data, rows)
    return [*columns, *missing]


def _parse_rows(data):
    try:
        text = io.StringIO(data.decode("utf-8-sig"), newline="")
        # strict にしないと、閉じていない引用符が後ろの行を黙って飲み込む
        return list(csv.reader(text, delimiter="\t", strict=True))
    except (UnicodeDecodeError, csv.Error) as error:
        raise OSError(f"UTF-8 の TSV として読み込めません: {error}") from error


def write_scores(path, bests):
    """自己ベスト一覧を TSV に書く（`Store.bests()` の行を受ける）。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        # BOM 付き: Excel で開いたとき文字化けしないように
        w = csv.DictWriter(f, fieldnames=SCORES_COLUMNS, delimiter="\t",
                           lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for b in bests:
            w.writerow(b)
    _replace(tmp, path)
    return path
