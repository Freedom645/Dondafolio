"""自己ベストの更新が result.json・plays.tsv・SQLite・標準出力でそろうことを、コマンドの入口から確かめる。"""
import json
import sqlite3
from dataclasses import replace

import pytest

from donderfolio.adapters import files as files_module
from donderfolio.adapters.files import append_play
from donderfolio.adapters.store import Store
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, SONGS, FakeOcr, SongRecording, spoken, templates  # noqa: F401

FIRST = replace(FULL, score=765432, crown=2)
HIGH = replace(FULL, score=876540, crown=2)
LOW = replace(FULL, score=723456, crown=2)
LOW_FULL_COMBO = replace(FULL, score=712345, crown=3)
COLUMNS = ("best_before", "best_after", "new_best", "new_crown")
NOT_JUDGED = (None,) * 4
BOTH = ["自己ベスト更新", "王冠更新"]


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


@pytest.fixture
def songs(tmp_path):
    path = tmp_path / "songs.tsv"
    path.write_text(SONGS, encoding="utf-8")
    return path


def images(*plays):
    shown = []
    for play in plays:
        result = result_screen(play, balloon="normal", title="Drum gji")
        shown += [*[playing_screen()] * 2, *[result] * 4, *[song_list_screen()] * 2]
    return shown


def in_tsv(run):
    return [tuple(int(row[name]) if row[name] else None for name in COLUMNS) for row in run.rows()]


def in_database(run):
    return run.query(f"SELECT {', '.join(COLUMNS)} FROM play ORDER BY id")


def in_json(run):
    return run.written()["new_best"], run.written()["new_crown"]


def marks(capsys):
    """標準出力の結果の行ごとの、スコアの種類より後ろ。"""
    return [line.partition("スコアの種類 ")[2].split("  ")[1:] for line in spoken(capsys)[0]]


def test_every_output_agrees_across_restarts(out, songs, templates, capsys):  # noqa: F811
    expected = []
    for play, best, judged, words in [
        (FIRST, (None, 765432, 1, 1), (True, True), BOTH),
        (HIGH, (765432, 876540, 1, 0), (True, False), BOTH[:1]),
        (LOW, (876540, 876540, 0, 0), (False, False), []),
        (LOW_FULL_COMBO, (876540, 876540, 0, 1), (False, True), BOTH[1:]),
    ]:
        # 1 回ごとに監視を始め直す
        run = SongRecording(out, images(play), songs, FakeOcr(), "--templates", templates).run()
        expected.append(best)
        assert in_tsv(run) == in_database(run) == expected
        assert in_json(run) == judged
        assert marks(capsys) == [words]


def test_three_plays_in_one_run(out, songs, templates, capsys):  # noqa: F811
    run = SongRecording(out, images(FIRST, HIGH, LOW), songs, FakeOcr(), "--templates", templates).run()
    assert in_tsv(run) == in_database(run) == [
        (None, 765432, 1, 1), (765432, 876540, 1, 0), (876540, 876540, 0, 0)]
    assert in_json(run) == (False, False)
    assert marks(capsys) == [BOTH, BOTH[:1], []]


@pytest.mark.parametrize(("without", "options", "words"), [
    ("--songs", {}, []), ("--templates", {}, []), ("曲の区別", {}, []),
    (None, {"support": True}, ["サポート"]), (None, {"auto": True}, ["オート"]), (None, {"score_type": None}, []),
])
def test_ineligible_results_are_recorded_without_a_judgement(
        out, songs, templates, capsys, without, options, words):  # noqa: F811
    if without == "曲の区別":
        songs.write_text(SONGS + f"{DRUM}\t別の副題\t3\t9\n", encoding="utf-8")
    run = SongRecording(out, images(replace(FIRST, **options)), songs, FakeOcr(), "--templates", templates)
    if without in run.arguments:
        at = run.arguments.index(without)
        del run.arguments[at:at + 2]
    assert run.run().code == 0
    assert in_tsv(run) == in_database(run) == [NOT_JUDGED]
    assert in_json(run) == (None, None)
    assert run.shots() == [run.written()["stamp"]]
    assert run.query("SELECT COUNT(*) FROM best") == [(0,)]
    assert marks(capsys) == [words]


def test_files_are_written_without_a_judgement_when_the_database_fails(
        out, songs, templates, monkeypatch, capsys):  # noqa: F811
    def fail(*args):
        raise sqlite3.OperationalError("わざと")

    monkeypatch.setattr(Store, "record", fail)
    run = SongRecording(out, images(FIRST), songs, FakeOcr(), "--templates", templates).run()
    assert run.code == 0
    assert in_tsv(run) == [NOT_JUDGED] and in_json(run) == (None, None)
    assert run.written()["score"] == 765432
    assert run.shots() == list(run.answers()) == [run.written()["stamp"]]
    [line], err = spoken(capsys)
    assert "更新" not in line
    assert err == "donderfolio.sqlite3 の書き込みに失敗: わざと\n"


def test_rows_written_later_keep_the_judgement_of_each_play(out, songs, templates, monkeypatch):  # noqa: F811
    def append(path, payload):
        if json.loads((out / "result.json").read_text(encoding="utf-8"))["score"] != LOW.score:
            raise PermissionError(13, "開かれている")  # 3 回目の結果が出るまで書けない
        append_play(path, payload)

    monkeypatch.setattr(files_module, "append_play", append)
    run = SongRecording(out, images(FIRST, HIGH, LOW), songs, FakeOcr(), "--templates", templates).run()
    assert [row["score"] for row in run.rows()] == ["765432", "876540", "723456"]
    assert in_tsv(run) == [(None, 765432, 1, 1), (765432, 876540, 1, 0), (876540, 876540, 0, 0)]


def test_interrupt_while_writing_to_the_database_keeps_the_row(out, songs, templates, monkeypatch):  # noqa: F811
    def interrupted(store, bests):
        if list(bests):  # 監視を始めるときの準備では、空のまま呼ばれる
            raise KeyboardInterrupt

    monkeypatch.setattr(Store, "_put_bests", interrupted)
    run = SongRecording(out, images(FIRST), songs, FakeOcr(), "--templates", templates).run()
    assert run.code == 0 and run.state() == "待機"
    assert list(run.answers().values()) == [FIRST]
    assert in_tsv(run) == [NOT_JUDGED]
    assert in_database(run) == []
