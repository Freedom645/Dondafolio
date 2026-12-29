"""決まった結果を残す（docs/file-output.md の約束）。"""
import csv
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from donderfolio.adapters import files as files_module
from donderfolio.adapters.files import FileOutputs, append_play
from donderfolio.adapters.recorder import ResultOutput, result_payload
from donderfolio.adapters.samples import load_answers, match_images, read_image
from donderfolio.adapters.store import Store
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.play import PlayResult
from donderfolio.domain.records import Best, Music

AT = datetime(2026, 1, 2, 3, 4, 5)
STAMP = "20260102-030405"
SHOT = f"shots/{STAMP}.png"
FULL = PlayResult(score=700000, good=200, ok=50, bad=10, combo=120, renda=60, crown=2, course=2, score_type="通常",
                  support=False, auto=False)
HOLES = PlayResult(score=0, good=None, ok=0, bad=None, combo=0, renda=None, crown=0, course=0)
UID = 987654321  # ほかの値と紛れない番号
OUTPUTS = [SHOT, "result.json", "plays.tsv", "donderfolio.sqlite3"]


def picture():
    return np.random.default_rng(0).integers(0, 256, (45, 83, 3), np.uint8)


class Output:
    def __init__(self, folder, identify=None):
        self.folder = folder
        self.logs = []
        self.files = FileOutputs(folder)
        self.listener = ResultOutput(folder, self.files, self.logs.append, identify)

    def play(self, result=FULL, at=AT):
        self.listener.play_started(at - timedelta(seconds=90))
        self.listener.result_decided(result, at, picture())

    def rows(self):
        with open(self.folder / "plays.tsv", encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f, delimiter="\t"))

    def stamps(self):
        return [row["stamp"] for row in self.rows()]

    def query(self, sql):
        db = sqlite3.connect(self.folder / "donderfolio.sqlite3")
        db.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in db.execute(sql)]
        finally:
            db.close()

    def plays(self):
        return self.query("SELECT * FROM play ORDER BY id")

    def sessions(self):
        return self.query("SELECT * FROM play_session ORDER BY session_id")


@pytest.fixture
def output(tmp_path):
    output = Output(tmp_path / "保存先")
    yield output
    output.listener.close()


@pytest.fixture
def locked(monkeypatch):
    """on の間、plays.tsv に書けない。"""
    state = {"on": True}

    def append(path, payload):
        if state["on"]:
            raise PermissionError(13, "開かれている")
        append_play(path, payload)

    monkeypatch.setattr(files_module, "append_play", append)
    return state


def test_one_result_is_written_to_all_outputs(output):
    output.play()
    assert output.logs == []
    assert np.array_equal(read_image(output.folder / SHOT), picture())
    written = json.loads((output.folder / "result.json").read_text(encoding="utf-8"))
    assert (written["stamp"], written["time"], written["score"]) == (STAMP, "2026-01-02 03:04:05", 700000)
    [row] = output.rows()
    assert (row["stamp"], row["score"], row["course_name"], row["crown_name"]) == (STAMP, "700000", "むずかしい", "クリア")
    assert (row["title"], row["new_best"], row["new_crown"]) == ("", "", "")
    [play] = output.plays()
    expected = {
        "stamp": STAMP, "played_at": "2026-01-02 03:04:05", "business_date": "2026-01-01",
        "score": 700000, "good": 200, "ok": 50, "bad": 10, "combo": 120, "renda": 60, "crown": 2, "course": 2,
        "shot": SHOT, "title": None, "uid": None,
    }
    assert {key: play[key] for key in expected} == expected


@pytest.fixture
def known(tmp_path):
    """どの画像でも曲が決まる出力。"""
    output = Output(tmp_path, lambda image: IdentifiedSong("曲名", Music(UID, "", "曲名")))
    yield output
    output.listener.close()


def bests(output):
    """plays.tsv の自己ベストの欄。"""
    return [tuple(row[name] for name in ("best_before", "best_after", "new_best", "new_crown"))
            for row in output.rows()]


def test_judged_result_matches_the_documented_example_and_hides_the_uid(known):
    known.play()
    text = Path(__file__).parents[1].joinpath("docs/file-output.md").read_text(encoding="utf-8")
    example = json.loads(re.search(r"```json\n(.*?)```", text, re.S)[1])
    written = (known.folder / "result.json").read_text(encoding="utf-8")
    assert json.dumps(json.loads(written)) == json.dumps(example)
    assert bests(known) == [("", "700000", "1", "1")]
    known.play(replace(FULL, score=600000), AT + timedelta(minutes=5))  # 前の自己ベストがあるとき
    for name in ("result.json", "plays.tsv"):
        assert str(UID) not in (known.folder / name).read_text(encoding="utf-8")
    assert [play["uid"] for play in known.plays()] == [UID, UID]


@pytest.mark.parametrize(("missing", "cells", "judged"), [
    ("score", ("700000", "700000", "", "1"), (None, True)),
    ("crown", ("700000", "800000", "1", ""), (True, None)),
])
def test_only_the_unread_judgement_is_empty(known, missing, cells, judged):
    known.play()
    better = replace(FULL, score=800000, crown=3)
    known.play(replace(better, **{missing: None}), AT + timedelta(minutes=5))
    assert bests(known)[1] == cells
    written = json.loads((known.folder / "result.json").read_text(encoding="utf-8"))
    assert (written["new_best"], written["new_crown"]) == judged


def test_waiting_rows_keep_the_judgement_of_their_own_play(known, locked):
    known.play()
    known.play(replace(FULL, score=800000, crown=3), AT + timedelta(minutes=5))
    assert not (known.folder / "plays.tsv").exists()
    locked["on"] = False
    known.play(replace(FULL, score=600000), AT + timedelta(minutes=10))
    assert known.stamps() == [STAMP, "20260102-030905", "20260102-031405"]
    assert bests(known) == [
        ("", "700000", "1", "1"), ("700000", "800000", "1", "1"), ("800000", "800000", "0", "0")]


@pytest.mark.parametrize(("method", "cells"), [
    ("record", ("", "", "", "")),
    ("set_shot", ("", "700000", "1", "1")),  # 判定は決まっている
])
def test_interrupt_in_the_database_keeps_the_row(known, monkeypatch, method, cells):
    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(Store, method, interrupted)
    with pytest.raises(KeyboardInterrupt):
        known.play()
    known.listener.close()
    assert known.stamps() == [STAMP]
    assert bests(known) == [cells]


def test_best_is_kept_in_the_database_when_the_song_is_known(tmp_path):
    song = IdentifiedSong("架空の曲", Music(7, "", "架空の曲"))
    listener = ResultOutput(tmp_path, FileOutputs(tmp_path), pytest.fail, lambda image: song)
    listener.play_started(AT - timedelta(seconds=90))
    written = listener.result_decided(FULL, AT, picture())
    listener.close()
    assert (written["new_best"], written["new_crown"]) == (True, True)
    with closing(Store(tmp_path / "donderfolio.sqlite3")) as store:
        [play] = store.plays()
        assert (play["best_after"], play["new_best"], play["first_play"], play["shot"]) == (700000, 1, 1, SHOT)
        assert play["session_id"] is not None
        assert store.tables("通常")[1] == {(7, 2): Best(7, 2, 700000, 200, 50, 10, 120, 60, 2, 1, "通常")}


def test_payload_matches_the_documented_example():
    text = Path(__file__).parents[1].joinpath("docs/file-output.md").read_text(encoding="utf-8")
    example = json.loads(re.search(r"```json\n(.*?)```", text, re.S)[1])
    example["music"]["title"] = example["new_best"] = example["new_crown"] = None
    # 文字列で比べて、入れ子の中のキーの順番も確かめる
    assert json.dumps(result_payload(FULL, AT)) == json.dumps(example)


@pytest.mark.parametrize("score_type", ["真打", "通常", None])
def test_score_type_is_the_same_in_every_output(output, score_type):
    output.play(replace(FULL, score_type=score_type))
    written = json.loads((output.folder / "result.json").read_text(encoding="utf-8"))
    assert list(written)[-3:] == ["score_type", "support", "auto"] and written["score_type"] == score_type
    assert output.rows()[0]["score_type"] == (score_type or "")
    assert output.plays()[0]["score_type"] == score_type
    assert output.logs == []


@pytest.mark.parametrize(("support", "auto"), [
    (True, False), (False, True), (True, True), (True, None), (None, None)])
def test_options_mean_the_same_in_every_output(output, support, auto):
    result = replace(FULL, support=support, auto=auto)
    output.play(result)
    written = json.loads((output.folder / "result.json").read_text(encoding="utf-8"))
    assert written["support"] is support and written["auto"] is auto
    [row] = output.rows()
    cells = {True: "1", False: "0", None: ""}
    assert (row["support"], row["auto"]) == (cells[support], cells[auto])
    [play] = output.plays()
    assert (play["support"], play["auto"]) == (support, auto)
    [answer] = load_answers(output.folder / "plays.tsv").values()
    assert answer == result and answer.support is support and answer.auto is auto
    assert output.logs == []


def test_unread_values_are_null_and_zero_stays_zero(output):
    output.play(HOLES)
    written = json.loads((output.folder / "result.json").read_text(encoding="utf-8"))
    assert written["play"] == {"score": 0, "good": None, "ok": 0, "bad": None, "combo": 0, "renda": None, "crown": 0}
    assert (written["score"], written["crown"], written["crown_name"]) == (0, 0, "未クリア")
    assert (written["course"], written["course_name"]) == (0, "かんたん")


def test_result_without_any_value_is_kept(output):
    output.play(PlayResult())
    written = json.loads((output.folder / "result.json").read_text(encoding="utf-8"))
    assert [written[k] for k in ("course", "course_name", "score", "crown", "crown_name")] == [None] * 5
    assert load_answers(output.folder / "plays.tsv") == {STAMP: PlayResult()}
    assert output.plays()[0]["shot"] == SHOT and (output.folder / SHOT).exists()
    assert output.logs == []


def test_plays_tsv_is_read_back_and_matched_with_the_shots(output):
    results = [FULL, HOLES, PlayResult()]
    for index, result in enumerate(results):
        output.play(result, AT + timedelta(minutes=index))
    answers = load_answers(output.folder / "plays.tsv")
    assert list(answers.values()) == results
    matching = match_images(output.folder / "shots", answers)
    assert [(s.stamp, s.answer) for s in matching.samples] == list(answers.items())
    assert matching.images_without_answer == [] and matching.stamps_without_image == []


def test_existing_shot_is_not_overwritten(output):
    path = output.folder / SHOT
    path.parent.mkdir()
    path.write_bytes(b"before")
    output.play()
    assert path.read_bytes() == b"before"
    # 別のプレイの画像を、この結果の画像として残さない
    assert output.plays()[0]["shot"] is None
    assert len(output.logs) == 1 and SHOT in output.logs[0]


def test_sessions_are_closed_and_linked(output):
    output.play()
    output.listener.play_started(AT + timedelta(hours=4))
    assert [s["status"] for s in output.sessions()] == ["done", "playing"]
    output.listener.play_ended_without_result(AT + timedelta(hours=4, seconds=30))
    done, abandoned = output.sessions()
    assert (done["status"], done["business_date"], done["good"], done["renda"]) == ("done", "2026-01-01", 200, 60)
    assert (abandoned["status"], abandoned["business_date"], abandoned["good"]) == ("abandoned", "2026-01-02", 0)
    [play] = output.plays()
    assert play["session_id"] == done["session_id"]
    seconds = [
        (datetime.fromisoformat(s["ended_at"]) - datetime.fromisoformat(s["started_at"])).total_seconds()
        for s in (done, abandoned)
    ]
    assert seconds == [90, 30]


def test_session_left_open_is_closed_on_the_next_start(tmp_path):
    first = Output(tmp_path)
    first.listener.play_started(AT)
    first.listener.close()
    assert [s["status"] for s in first.sessions()] == ["playing"]
    second = Output(tmp_path)
    assert [s["status"] for s in second.sessions()] == ["abandoned"]
    second.listener.close()


@pytest.mark.parametrize("broken", OUTPUTS)
def test_the_others_are_written_when_one_fails(output, monkeypatch, broken):
    def fail(*args):
        raise (sqlite3.OperationalError if broken == "donderfolio.sqlite3" else OSError)("わざと")

    target, name = {
        SHOT: ("donderfolio.adapters.recorder", "write_bytes_atomic"),
        "result.json": ("donderfolio.adapters.files", "write_atomic"),
        "plays.tsv": ("donderfolio.adapters.files", "append_play"),
        "donderfolio.sqlite3": ("donderfolio.adapters.store.Store", "record"),
    }[broken]
    monkeypatch.setattr(f"{target}.{name}", fail)
    output.play()
    written = {name: (output.folder / name).exists() for name in OUTPUTS[:3]}
    written["donderfolio.sqlite3"] = bool(output.plays())
    assert written == {name: name != broken for name in OUTPUTS}
    assert output.logs == [f"{broken} の書き込みに失敗: わざと"]
    assert [s["status"] for s in output.sessions()] == ["done"]


def test_database_that_cannot_be_opened_is_tried_again(tmp_path):
    database = tmp_path / "donderfolio.sqlite3"
    database.mkdir()
    output = Output(tmp_path)
    output.play()
    assert output.stamps() == [STAMP] and (tmp_path / SHOT).exists()
    assert output.logs and all("donderfolio.sqlite3 の書き込みに失敗" in line for line in output.logs)
    database.rmdir()
    output.play(at=AT + timedelta(minutes=5))
    assert [play["stamp"] for play in output.plays()] == ["20260102-030905"]
    output.listener.close()


def test_unwritten_rows_are_written_once_in_order(output, locked):
    output.play()
    output.play(HOLES, AT + timedelta(minutes=5))
    assert not (output.folder / "plays.tsv").exists()
    locked["on"] = False
    output.listener.play_started(AT + timedelta(minutes=6))
    expected = [STAMP, "20260102-030905"]
    assert output.stamps() == expected
    output.listener.play_ended_without_result(AT + timedelta(minutes=7))
    output.listener.close()
    assert output.stamps() == expected


def test_unwritten_row_is_written_before_the_next_result(output, locked):
    output.play()
    locked["on"] = False
    output.listener.result_decided(HOLES, AT + timedelta(minutes=5), picture())
    assert output.stamps() == [STAMP, "20260102-030905"]


def test_close_writes_the_unwritten_rows(output, locked):
    output.play()
    locked["on"] = False
    output.listener.close()
    assert output.stamps() == [STAMP]


def test_close_reports_rows_that_were_never_written_once(output, locked):
    output.play()
    output.play(HOLES, AT + timedelta(minutes=5))
    output.logs.clear()
    output.listener.close()
    assert f"{STAMP}, 20260102-030905" in output.logs[-1]
    count = len(output.logs)
    output.listener.close()
    assert len(output.logs) == count


def test_close_closes_the_store(output, monkeypatch):
    closed = []
    close = Store.close
    monkeypatch.setattr(Store, "close", lambda store: (closed.append(store), close(store)))
    output.listener.close()
    output.listener.close()
    assert len(closed) == 1


class HalfWriter:
    """途中で容量が尽きたファイル。"""

    def __init__(self, *args, **options):
        self._file = open(*args, **options)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._file.close()

    def __getattr__(self, name):
        return getattr(self._file, name)

    def write(self, data):
        return self._file.write(data[: len(data) // 2])


def test_partly_written_row_is_undone(tmp_path, monkeypatch):
    path = tmp_path / "plays.tsv"
    payload = result_payload(FULL, AT)

    def fail_halfway():
        with monkeypatch.context() as patch:
            patch.setattr(files_module, "open", HalfWriter, raising=False)
            with pytest.raises(OSError, match="書き込みが途中で終了"):
                append_play(path, payload)

    fail_halfway()
    append_play(path, payload)  # 見出しも書き直される
    before = path.read_bytes()
    fail_halfway()
    assert path.read_bytes() == before
    assert load_answers(path) == {STAMP: FULL}


def test_flags_keep_their_meaning_in_plays_tsv(output):
    missing = result_payload(FULL, AT)
    del missing["new_best"], missing["new_crown"]
    path = output.folder / "plays.tsv"
    append_play(path, missing)
    append_play(path, {**missing, "new_best": True, "new_crown": False})
    append_play(path, {**missing, "new_best": None, "new_crown": None})
    assert [(r["new_best"], r["new_crown"]) for r in output.rows()] == [("0", "0"), ("1", "0"), ("", "")]
