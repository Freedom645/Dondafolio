"""ファイル出力の形（docs/file-output.md の約束）。"""
import csv
import json

import pytest

from donderfolio.adapters import files
from donderfolio.adapters.files import PLAYS_COLUMNS, SCORES_COLUMNS, FileOutputs, append_play, write_scores
from donderfolio.adapters.store import Store
from donderfolio.domain.records import Best, Music


def payload(**play):
    return {
        "stamp": "20260102-030405", "time": "2026-01-02 03:04:05", "uid": None,
        "music": {"uid": None, "id": None, "title": "曲名", "subtitle": None, "star": None},
        "course": 2, "course_name": "むずかしい",
        "play": {"score": 700000, "good": 200, "ok": 0, "bad": None, "combo": 120, "renda": 60,
                 "crown": 0, **play},
        "crown_name": "未クリア", "best_before": None, "best_after": {"score": 700000},
        "new_best": True, "new_crown": False,
    }


def test_state_txt(tmp_path):
    out = FileOutputs(tmp_path)
    path = tmp_path / "state.txt"
    assert path.read_text(encoding="utf-8") == "待機"
    for state, want in (("選曲画面", "選曲画面"), (None, "選曲画面"), ("プレイ中", "プレイ中"),
                        ("プレイ終了", "プレイ終了"), ("待機", "待機")):
        out.write_state(state)
        assert path.read_text(encoding="utf-8") == want
    with pytest.raises(ValueError):
        out.write_state("その他")


def test_result_and_plays(tmp_path):
    out = FileOutputs(tmp_path)
    out.write_result(payload())
    out.write_result(payload(score=1))
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))["play"]["score"] == 1
    with open(tmp_path / "plays.tsv", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    assert list(rows[0]) == PLAYS_COLUMNS
    assert [r["score"] for r in rows] == ["700000", "1"]
    # 0 と「読めなかった」を区別する
    assert (rows[0]["ok"], rows[0]["bad"], rows[0]["crown"]) == ("0", "", "0")
    assert [rows[0][k] for k in ("uid", "fast", "slow", "timing_ms")] == ["", "", "", ""]
    assert (rows[0]["new_best"], rows[0]["best_before"], rows[0]["best_after"]) == ("1", "", "700000")


OLD_COLUMNS = [
    "stamp", "uid", "title", "course", "course_name", "score", "good", "ok", "bad", "combo", "renda",
    "crown", "crown_name", "best_before", "best_after", "new_best", "new_crown", "fast", "slow", "timing_ms",
]


ADDED = ["score_type", "support", "auto"]


def read_cells(path, encoding="utf-8"):
    with open(path, encoding=encoding, newline="") as f:
        return list(csv.reader(f, delimiter="\t"))


def write_cells(path, rows, encoding="utf-8"):
    with open(path, "w", encoding=encoding, newline="") as f:
        csv.writer(f, delimiter="\t", lineterminator="\n").writerows(rows)


def old_row(stamp, title):
    return [stamp, "", title, "2", "むずかしい", "0700", *["1"] * 14]


def test_added_columns_are_at_the_end(tmp_path):
    assert PLAYS_COLUMNS == [*OLD_COLUMNS, *ADDED]
    path = tmp_path / "plays.tsv"
    for values in (("真打", True, False), ("通常", False, True), (None, None, None)):
        append_play(path, {**payload(), **dict(zip(ADDED, values, strict=True))})
    append_play(path, payload())  # キーが無ければ「付けていない」でなく「分からない」
    assert [row[-3:] for row in read_cells(path)] == [
        ADDED, ["真打", "1", "0"], ["通常", "0", "1"], ["", "", ""], ["", "", ""]]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
@pytest.mark.parametrize("known", [[], ["真打"]])  # score_type の列だけは、すでにあることもある
def test_old_plays_tsv_gets_the_columns_without_changing_values(tmp_path, encoding, known):
    path = tmp_path / "plays.tsv"
    old = [[*old_row("a", '引用符 " と\n改行'), *known], [*old_row("b", ""), *known]]
    write_cells(path, [PLAYS_COLUMNS[: len(old[0])], *old], encoding)
    for score_type in ("真打", "通常"):
        append_play(path, {**payload(), "score_type": score_type, "support": True, "auto": False})
    header, *rows = read_cells(path, encoding)
    assert header == PLAYS_COLUMNS
    assert rows[:2] == [[*row, *[""] * (3 - len(known))] for row in old]
    assert [(len(row), row[0], *row[-3:]) for row in rows[2:]] == [
        (23, "20260102-030405", "真打", "1", "0"), (23, "20260102-030405", "通常", "1", "0")]
    assert [p.name for p in tmp_path.iterdir()] == ["plays.tsv"]


def test_row_follows_the_columns_of_the_file(tmp_path):
    path = tmp_path / "plays.tsv"
    write_cells(path, [["memo", *OLD_COLUMNS], ["メモ", *old_row("a", "")]])
    append_play(path, {**payload(), "score_type": "真打"})
    header, first, second = read_cells(path)
    assert header == ["memo", *PLAYS_COLUMNS]
    assert first == ["メモ", *old_row("a", ""), "", "", ""]
    assert (second[0], second[1], second[-3]) == ("", "20260102-030405", "真打")


@pytest.mark.parametrize("tail", [
    b"\t" * 20 + b"\n",  # 見出しより欄が多い
    b'"a\t1\n',  # 引用符が閉じていない
    "曲\n".encode("cp932"),
])
def test_unusable_old_file_is_left_as_it_is(tmp_path, tail):
    path = tmp_path / "plays.tsv"
    before = "\t".join(OLD_COLUMNS).encode() + b"\n" + tail
    path.write_bytes(before)
    with pytest.raises(OSError):
        append_play(path, payload())
    assert path.read_bytes() == before


def test_file_without_a_header_is_left_as_it_is(tmp_path):
    path = tmp_path / "plays.tsv"
    path.write_bytes(b"a\tb\n")
    with pytest.raises(OSError, match="stamp"):
        append_play(path, payload())
    assert path.read_bytes() == b"a\tb\n"


def test_failed_replacement_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "plays.tsv"
    write_cells(path, [OLD_COLUMNS, old_row("a", "")])
    before = path.read_bytes()

    def fail(*args):
        raise PermissionError(13, "開かれている")

    monkeypatch.setattr(files, "_replace", fail)
    with pytest.raises(OSError):
        append_play(path, payload())
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["plays.tsv"]


def test_scores_tsv(tmp_path):
    store = Store(tmp_path / "x.sqlite3")
    store.upsert_musics([Music(1, "x", "曲名", "", 0, (1, 2, 3, 4, 0))])
    store.upsert_bests([Best(1, 2, score=800000, crown=2, play_count=3, score_type="真打")])
    path = write_scores(tmp_path / "scores.tsv", store.bests())
    store.close()
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    assert list(rows[0]) == SCORES_COLUMNS
    assert (rows[0]["title"], rows[0]["score"], rows[0]["star"]) == ("曲名", "800000", "3")
    # 分からない値は 0 でなく空欄。score_type は後から足したので末尾
    assert (rows[0]["good"], rows[0]["score_type"], SCORES_COLUMNS[-2:]) == ("", "真打", ["play_count", "score_type"])
