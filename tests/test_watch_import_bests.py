"""監視中に難易度の選択を開くと、ゲームの自己ベストが取り込まれるまでの流れ。"""
from contextlib import closing
from dataclasses import replace

import pytest

from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.recorder import DATABASE
from donderfolio.adapters.store import Store
from tests.synthetic import course_select_screen, draw_best, draw_select_song, playing_screen, result_screen
from tests.test_best_panel import digits  # noqa: F401
from tests.test_gui import FakeMonitor, opened
from tests.test_watch import TITLE
from tests.test_watch_record import FULL, Recording, templates  # noqa: F401
from tests.test_watch_songs import DRUM, SONGS, FakeOcr, SongRecording

PLACE = min(FULL.course, 3)
GAME = (900000, 300, 40, 5, 200, 60)


@pytest.fixture
def songs(tmp_path):
    path = tmp_path / "songs.tsv"
    path.write_text(SONGS, encoding="utf-8")
    return path


def select(values=GAME, crown=2):
    image = draw_select_song(course_select_screen((PLACE,)), "Drum gji", place=PLACE, ura=FULL.course == 4)
    return draw_best(image, PLACE, values, crown)


def play(**changes):
    return [playing_screen()] * 3 + [result_screen(replace(FULL, **changes), balloon="normal", title="Drum gji")] * 6


def bests(out):
    with closing(Store(out / DATABASE, existing=True)) as store:
        return [(row["title"], row["course"], row["score_type"], row["score"], row["game_crown_name"], row["play_count"])
                for row in store.bests()]


def test_the_best_is_imported_and_the_next_play_is_compared(tmp_path, songs, templates, capsys):  # noqa: F811
    out = tmp_path / "out"
    images = [select()] * 8 + play(crown=2) + [select()] * 8 + play(score=950000)
    run = SongRecording(out, images, songs, FakeOcr(), "--templates", templates).run()
    assert run.query("SELECT best_before, new_best, new_crown FROM play") == [(900000, 0, 0), (900000, 1, 1)]
    assert bests(out) == [(DRUM, FULL.course, "真打", 950000, "クリア", 2)]
    lines = [line for line in capsys.readouterr().out.splitlines() if "取り込み" in line]
    assert len(lines) == 1 and DRUM in lines[0] and "真打 900000" in lines[0] and "王冠 クリア" in lines[0]


def test_it_can_be_turned_off(tmp_path, songs, templates, capsys):  # noqa: F811
    out = tmp_path / "out"
    SongRecording(out, [select()] * 8, songs, FakeOcr(), "--templates", templates, "--no-import-bests").run()
    assert bests(out) == [] and "取り込み" not in capsys.readouterr().out


def test_a_failure_is_told_once_and_the_play_is_still_recorded(tmp_path, songs, templates, monkeypatch, capsys):  # noqa: F811
    def fail(*args):
        raise OSError("わざと")

    monkeypatch.setattr(Store, "import_game_best", fail)
    images = [select()] * 5 + [select((910000, *GAME[1:]))] * 5 + play()
    run = SongRecording(tmp_path / "out", images, songs, FakeOcr(), "--templates", templates).run()
    assert run.query("SELECT score FROM play") == [(FULL.score,)]
    assert capsys.readouterr().err.count("わざと") == 1


def test_the_window_shows_the_line_and_reads_the_records_again(tmp_path):
    from donderfolio.adapters.monitor import BestImported

    monitor = FakeMonitor()
    window = opened(monitor, Form(str(tmp_path), TITLE))
    monitor.events = [BestImported("取り込んだもの")] * 2
    window.tick()
    assert window.reads == 2 and window.log[-1].endswith("取り込んだもの")


def test_the_setting_reaches_the_monitor(tmp_path):
    assert Form(str(tmp_path)).settings().import_bests
    assert not Form(str(tmp_path), import_bests=False).settings().import_bests
