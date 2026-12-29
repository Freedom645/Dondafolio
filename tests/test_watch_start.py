"""プレイの始まりとやり直しを、コマンドの入口から偽の画面で確かめる。曲名は架空のもの。"""
import json

import pytest

from donderfolio.adapters import files, watch
from donderfolio.adapters.cli import main
from tests.synthetic import intro_screen, playing_screen, result_screen, song_list_screen
from tests.test_watch import TITLE, FakeDesktop
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FakeOcr, SongRecording, out, songs, templates  # noqa: F401

NAME = "Drum gji"
SELECT, PLAYING, RESULT = "選曲画面", "プレイ中", "プレイ終了"


class Once(FakeOcr):
    """始めの 1 枚だけ読める。"""

    def read(self, image):
        super().read(image)
        return self.answer if self.count == 1 else ""


@pytest.fixture(scope="module")
def screens():
    return {
        "選曲": song_list_screen(), "始まり": intro_screen(NAME), "演奏": playing_screen(),
        "完成": result_screen(FULL, balloon="normal", title=NAME),
        "別の曲名": result_screen(FULL, balloon="normal", title="OTHER"),
    }


def show(screens, *names):
    counts = {"始まり": 10, "完成": 4, "別の曲名": 4}
    return [screens[name] for name in names for _ in range(counts.get(name, 2))]


def changes(states):
    return [state for before, state in zip([None, *states], states, strict=False) if state != before]


@pytest.fixture
def started(monkeypatch):
    """`playing.json` を書いたときの (中身, その時点の state.txt)。"""
    found = []
    write = files.FileOutputs.write_playing_json

    def spy(self, payload):
        write(self, payload)
        with open(self.playing_json, encoding="utf-8") as playing, open(self.state_txt, encoding="utf-8") as state:
            found.append((json.load(playing), state.read()))

    monkeypatch.setattr(files.FileOutputs, "write_playing_json", spy)
    return found


def test_a_retry_is_a_new_play_with_its_song(out, songs, templates, screens, started, capsys):  # noqa: F811
    images = show(screens, "選曲", "始まり", "演奏", "始まり", "演奏", "完成", "始まり", "演奏", "選曲")
    run = SongRecording(out, images, songs, FakeOcr(), "--templates", templates).run()
    assert changes(run.states) == ["待機", SELECT, PLAYING, SELECT, PLAYING, RESULT, SELECT, PLAYING, SELECT]
    assert run.sessions() == ["abandoned", "done", "abandoned"]
    assert [(payload["music"]["title"], state) for payload, state in started] == [(DRUM, SELECT)] * 3
    assert len({payload["time"] for payload, _ in started}) == 3
    assert started[0][0] == {
        "stamp": "20260102-030013", "time": "2026-01-02 03:00:13", "uid": None,
        "music": {"uid": None, "id": None, "title": DRUM, "subtitle": "架空の副題", "star": None},
        "course": None, "course_name": None,
    }
    assert capsys.readouterr().out.count(f" 曲名 {DRUM}\n") == 3
    [log] = (out / "logs").iterdir()
    assert log.read_text(encoding="utf-8").count(f" 曲名 {DRUM}\n") == 3


def test_the_song_from_the_intro_is_used_when_the_result_is_unreadable(out, songs, templates, screens):  # noqa: F811
    run = SongRecording(out, show(screens, "選曲", "始まり", "演奏", "別の曲名"), songs, Once(), "--templates", templates).run()
    assert run.written()["music"]["title"] == DRUM
    assert run.written()["new_best"] is True


def test_without_the_intro_the_file_does_not_keep_the_last_song(out, songs, screens, started):  # noqa: F811
    images = show(screens, "始まり", "演奏", "選曲", "演奏")
    SongRecording(out, images, songs, FakeOcr()).run()
    assert [payload["music"]["title"] for payload, _ in started] == [DRUM, None]


def test_a_retry_is_seen_without_recording(out, screens):  # noqa: F811
    run = SongRecording(out, show(screens, "演奏", "始まり", "演奏"), "", FakeOcr())
    run.arguments = ["watch", str(out), "--window", TITLE]
    assert main(run.arguments, FakeDesktop(run.source), run._wait, run._clock) == 0
    assert changes(run.states) == ["待機", PLAYING, SELECT, PLAYING]
    assert sorted(path.name for path in out.iterdir()) == ["logs", "state.txt"]


def test_watching_goes_on_when_the_file_cannot_be_written(out, songs, templates, screens, monkeypatch, capsys):  # noqa: F811
    def fail(self, payload):
        raise PermissionError(13, "書けない")

    monkeypatch.setattr(watch.FileOutputs, "write_playing_json", fail)
    run = SongRecording(out, show(screens, "始まり", "演奏", "完成"), songs, FakeOcr(), "--templates", templates).run()
    assert run.written()["music"]["title"] == DRUM
    assert "playing.json の書き込みに失敗: 書けない" in capsys.readouterr().err
