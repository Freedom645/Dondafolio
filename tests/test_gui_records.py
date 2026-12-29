"""自己ベストとプレイ履歴の一覧を、偽のウィンドウと本物の SQLite で確かめる。"""
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from donderfolio.adapters.gui import presenter as gui
from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.records import BEST_COLUMNS, PLAY_COLUMNS, Records
from donderfolio.adapters.monitor import Logged, ResultRecorded
from donderfolio.adapters.recorder import DATABASE, database_payload, result_payload
from donderfolio.adapters.store import Store
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.play import PlayResult
from donderfolio.domain.records import UID_UNASSIGNED, Music
from tests.test_gui import NOW, STAMP, FakeMonitor, monitoring, opened  # noqa: F401
from tests.test_watch import TITLE, FakeDesktop, Source
from tests.test_watch_bests import images
from tests.test_watch_record import FULL
from tests.test_watch_songs import SONGS, FakeOcr, templates  # noqa: F401

SONG = Music(UID_UNASSIGNED, "", "架空の曲", "架空の副題", stars=(0, 0, 0, 7, 0))
TIME = "2026-01-02 03:04:05"


def record(folder, *plays, song=SONG):
    """監視と同じ形で、1 件ずつ記録する。"""
    with closing(Store(folder / DATABASE)) as store:
        identified = None
        if song:
            [music] = store.register_songs([song])
            identified = IdentifiedSong(music.title, music)
        for play in plays:
            store.record(database_payload(result_payload(play, NOW, identified), identified))


def show(folder, monitor=None):
    return opened(monitor or FakeMonitor(), Form(str(folder), TITLE))


def bests(window, *names):
    return [tuple(row[BEST_COLUMNS.index(name)] for name in names) for row in window.records.bests]


def plays(window, *names):
    return [tuple(row[PLAY_COLUMNS.index(name)] for name in names) for row in window.records.plays]


def test_columns_and_order(tmp_path):
    record(tmp_path, FULL, replace(FULL, score_type="通常", score=1000, crown=0), replace(FULL, score=0, renda=0))
    window = show(tmp_path)
    chart = ("おに", "7")
    judge = ("208", "59", "13", "1467", "63")
    assert BEST_COLUMNS == (
        "曲名", "副題", "難易度", "★", "スコアの種類", "スコア", "王冠", "良", "可", "不可", "最大コンボ", "連打",
        "記録回数", "ゲームの王冠")
    assert window.records.bests == [
        ("架空の曲", "架空の副題", *chart, "真打", "876540", "フルコンボ", *judge, "2", ""),
        ("架空の曲", "架空の副題", *chart, "通常", "1000", "未クリア", *judge, "1", ""),
    ]
    assert PLAY_COLUMNS == (
        "日時", "曲名", "副題", "難易度", "★", "スコアの種類", "スコア", "王冠", "良", "可", "不可", "最大コンボ", "連打",
        "自己ベスト更新", "王冠更新", "サポート", "オート")
    assert window.records.plays == [
        (TIME, "架空の曲", "架空の副題", *chart, "真打", "0", "フルコンボ", *judge[:4], "0", "－", "－", "－", "－"),
        (TIME, "架空の曲", "架空の副題", *chart, "通常", "1000", "未クリア", *judge, "○", "－", "－", "－"),
        (TIME, "架空の曲", "架空の副題", *chart, "真打", "876540", "フルコンボ", *judge, "○", "○", "－", "－"),
    ]
    assert window.notes[0].startswith("2 件") and "500 件まで" in window.notes[1]
    assert window.log == []


def test_unknown_values_are_blank(tmp_path):
    record(tmp_path, PlayResult(), song=None)
    record(tmp_path, replace(FULL, bad=None, renda=0), song=replace(SONG, stars=(0,) * 5))
    window = show(tmp_path)
    assert window.records.plays[1] == (TIME, *[""] * 16)
    assert plays(window, "★", "不可", "連打")[0] == ("", "", "0")
    assert bests(window, "★", "不可", "連打") == [("", "", "0")]


def test_a_star_of_zero_is_blank_in_plays(tmp_path):
    record(tmp_path, FULL)
    with closing(sqlite3.connect(tmp_path / DATABASE)) as db, db:
        db.execute("UPDATE play SET star = 0")
    assert plays(show(tmp_path), "★") == [("",)]


def test_the_song_number_is_never_shown(tmp_path):
    record(tmp_path)
    with closing(sqlite3.connect(tmp_path / DATABASE)) as db, db:
        db.execute("UPDATE music SET uid = 987001")
    record(tmp_path, FULL)
    with closing(sqlite3.connect(tmp_path / DATABASE)) as db:
        assert db.execute("SELECT uid FROM best").fetchall() == [(987001,)]
    window = show(tmp_path)
    assert window.records.bests and window.records.plays
    assert "987001" not in str((window.records, window.notes, window.log))


@pytest.mark.parametrize(("value", "text"), [(True, "○"), (False, "－"), (None, "")])
def test_yes_no_and_unknown_can_be_told_apart(tmp_path, value, text):
    record(tmp_path, replace(FULL, support=value), replace(FULL, auto=value))
    window = show(tmp_path)
    assert plays(window, "サポート", "オート") == [("－", text), (text, "－")]
    # 自己ベストの対象にならない結果は判定しないので、更新も空欄
    judged = [("－", "－"), ("○", "○")] if value is False else [("", "")] * 2
    assert plays(window, "自己ベスト更新", "王冠更新") == judged


def test_looking_creates_nothing(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    for folder in (empty, tmp_path / "none" / "deep"):
        window = show(folder)
        assert window.records == Records()
        assert window.notes[0] == "自己ベストなし"
        assert window.notes[1].startswith("プレイ履歴なし")
        assert window.log == []
    assert list(tmp_path.rglob("*")) == [empty]


def test_a_broken_database_is_explained_once(tmp_path):
    database = tmp_path / DATABASE
    database.write_bytes(b"broken" * 1000)
    monitor = FakeMonitor()
    window = show(tmp_path, monitor)
    window.actions.reload_records()
    window.actions.reload_records()
    [line] = window.log
    assert line.startswith(f"{STAMP}記録の読み込みに失敗: ")
    assert window.records == Records() and "読み込みに失敗" in window.notes[0]
    monitor.events = [Logged("続き")]
    window.tick()
    assert window.log == [line, f"{STAMP}続き"]
    window.actions.start()
    assert len(monitor.started) == 1
    database.unlink()
    record(tmp_path, FULL)
    window.actions.reload_records()
    assert len(window.records.plays) == 1 and len(window.log) == 2


def test_a_recorded_result_appears_by_itself(tmp_path, monitoring, templates):  # noqa: F811
    songs = tmp_path / "songs.tsv"
    songs.write_text(SONGS, encoding="utf-8")
    monitor = monitoring(FakeDesktop(Source(*images(FULL))), FakeOcr)
    window = opened(
        monitor, Form(str(tmp_path / "out"), TITLE, True, str(templates), str(songs)))
    assert window.records == Records()
    window.actions.start()
    window.wait_until(lambda: window.records.plays)
    assert plays(window, "スコア", "自己ベスト更新") == [("876540", "○")]
    assert bests(window, "スコア", "記録回数") == [("876540", "1")]
    window.actions.stop()
    window.wait_for("停止中")
    assert window.reads == 3  # 開いたときと、結果が残ったときと、止めたとき


def test_records_are_read_only_when_needed(tmp_path):
    monitor = FakeMonitor()
    window = opened(monitor, Form(str(tmp_path)))
    for _ in range(3):
        window.tick()
    window.actions.apply_settings(Form(str(tmp_path), "別のタイトル"))  # 保存先は変わっていない
    assert window.reads == 1
    monitor.events = [ResultRecorded(result_payload(FULL, NOW))] * 2
    window.tick()
    assert window.reads == 2


def test_records_follow_the_folder(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    record(first, FULL)
    record(second, replace(FULL, score=1000))
    window = show(first)
    for folder, expected in [
        (second, [("1000",)]), (tmp_path / "none", []), (first, [("876540",)]),
    ]:
        window.actions.apply_settings(Form(str(folder), TITLE))
        assert plays(window, "スコア") == bests(window, "スコア") == expected


def test_only_the_newest_plays_are_shown(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "PLAY_LIMIT", 2)
    record(tmp_path, *[replace(FULL, score=score) for score in (1000, 2000, 3000)])
    window = show(tmp_path)
    assert plays(window, "スコア") == [("3000",), ("2000",)]
    assert "2 件まで" in window.notes[1]
