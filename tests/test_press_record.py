"""演奏を見ていないリザルトを、スクリーンショットのキーで記録する。偽の画面とキーボードで、監視の入口から確かめる。"""
import csv
import json
import sqlite3
from dataclasses import replace

import pytest

from donderfolio.adapters.store import Store
from tests.synthetic import result_screen
from tests.test_screenshots import Session, frames, out, raws, records  # noqa: F401
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, templates  # noqa: F401

pytestmark = pytest.mark.usefixtures("raws")

PLAYED = [*["演奏"] * 2, *["結果"] * 6]


@pytest.fixture
def run(out, frames, templates):  # noqa: F811
    """names の画面を見せ、presses で押す監視。"""
    def start(names, presses, folder=out, shown=frames, **options):
        return Session(folder, shown, names, presses, **{"templates": templates, **options})

    return start


def query(folder, sql):
    db = sqlite3.connect(folder / "donderfolio.sqlite3")
    try:
        with db:
            return db.execute(sql).fetchall()
    finally:
        db.close()


def plays(folder):
    return query(folder, "SELECT score, title FROM play ORDER BY id")


def told(session, word):
    return [text for text in session.output.of("ログ") if word in text]


def without_times(folder):
    """残したもののうち、見始めた時刻で変わらないもの。"""
    rows, played, bests, (result, *_), shots = records(folder)
    result = json.loads(result)
    del result["time"]
    for values in (*rows, result):
        del values["stamp"]
    sessions = query(folder, "SELECT status, business_date, good, ok, bad, renda FROM play_session")
    played = [play[3:18] + play[19:] for play in played]  # 番号と時刻と画像の名前を除く
    return rows, played, bests, result, list(shots.values()), sessions


def refuse(*args):
    raise sqlite3.OperationalError("わざと")


def test_an_unseen_result_is_recorded_like_an_automatic_one(tmp_path, run):
    seen, unseen = tmp_path / "a" / "out", tmp_path / "b" / "out"
    unseen.mkdir(parents=True)
    seen.parent.mkdir()
    run(PLAYED, [], seen)
    (unseen / "playing.json").write_text("元のまま", encoding="utf-8")
    session = run(["結果"] * 10, range(2, 10), unseen)
    assert without_times(unseen) == without_times(seen)
    assert plays(unseen) == [(FULL.score, DRUM)]
    assert (unseen / "playing.json").read_text(encoding="utf-8") == "元のまま"
    assert session.output.started == []
    assert session.output.of("状態") == ["待機", "プレイ終了", "待機"]
    assert len(session.output.of("結果")) == 1 and len(session.saved()) == 8
    assert len(told(session, "記録をスキップ（F8 キーを押すと記録できます）")) == 1


def test_the_same_result_is_not_recorded_after_starting_again(out, run):  # noqa: F811
    run(PLAYED, [])
    before = records(out)
    session = run(["結果"] * 8, [2, 7])
    assert records(out) == before
    assert len(told(session, "前の記録と同じ")) == 1 and len(told(session, "記録済み")) == 1
    assert session.output.of("結果") == []


def test_a_record_with_holes_is_the_same_result(out, run):  # noqa: F811
    run(PLAYED[:5], [])  # 確かめ終わる前に止めた
    assert plays(out) == [(None, DRUM)]
    session = run(["結果"] * 8, [2])
    assert plays(out) == [(None, DRUM)]
    assert len(told(session, "前の記録と同じ")) == 1


def test_a_difference_of_one_point_is_recorded(out, run):  # noqa: F811
    run(PLAYED, [])
    query(out, "UPDATE play SET score = score - 1")
    run(["結果"] * 8, [2])
    assert plays(out) == [(FULL.score - 1, DRUM), (FULL.score, DRUM)]


def test_the_song_played_before_is_not_used(out, run, frames):  # noqa: F811
    another = result_screen(replace(FULL, score=FULL.score - 1), balloon="normal")  # 曲名の字が無い
    names = [*["開始"] * 5, *PLAYED, *["一覧"] * 2, *["別の結果"] * 6]  # 2 曲目の演奏は見落とした
    run(names, [17], shown=frames | dict([("別の結果", another)]))
    assert plays(out) == [(FULL.score, DRUM), (FULL.score - 1, None)]


def test_nothing_is_recorded_if_the_last_play_cannot_be_read(out, run, monkeypatch):  # noqa: F811
    monkeypatch.setattr(Store, "last_result", refuse)
    session = run([*["結果"] * 8, *["一覧"] * 2], [2])
    assert plays(out) == [] and not (out / "plays.tsv").exists()
    assert told(session, "記録しません") == ["前の記録を読み込めないため、記録しません: わざと"]
    assert session.output.of("状態")[-2:] == ["選曲画面", "待機"]


def test_a_result_missing_in_the_database_is_not_written_twice(out, run, monkeypatch):  # noqa: F811
    monkeypatch.setattr(Store, "record", refuse)
    session = run([*["結果"] * 6, *["一覧"] * 2, *["結果"] * 6], [2, 10])
    with open(out / "plays.tsv", encoding="utf-8", newline="") as file:
        assert len(list(csv.DictReader(file, delimiter="\t"))) == 1
    assert told(session, "donderfolio.sqlite3 の書き込みに失敗")
    assert len(told(session, "前の記録と同じ")) == 1
    assert session.output.of("状態")[-3:] == ["選曲画面", "プレイ終了", "待機"]


def test_other_screens_leave_only_the_image(out, run):  # noqa: F811
    session = run([*["一覧"] * 3, *["ほか"] * 2, *["演奏"] * 3], [2, 4, 7])
    assert len(session.saved()) == 3
    assert plays(out) == [] and told(session, "記録しません") == []


def test_without_recording_only_the_image_is_left(out, run):  # noqa: F811
    session = run(["結果"] * 6, [2, 4], record=False, songs=None, templates=None)
    assert len(session.saved()) == 2 and not (out / "donderfolio.sqlite3").exists()
