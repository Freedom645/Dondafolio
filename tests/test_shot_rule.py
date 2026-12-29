"""更新したときだけリザルトの画像を残す。規則と、本物の SQLite への記録、監視のログで確かめる。曲名は架空のもの。"""
import csv
import json
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta

import numpy as np
import pytest

from donderfolio.adapters import recorder
from donderfolio.adapters.files import FileOutputs
from donderfolio.adapters.naming import Named, name_play, to_play
from donderfolio.adapters.recorder import ResultOutput
from donderfolio.adapters.songs import load_songs
from donderfolio.adapters.store import Store
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.play import PlayResult
from donderfolio.domain.shot_rule import ShotRule
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_watch_log import texts
from tests.test_watch_output import Stopping, one_play
from tests.test_watch_record import FULL, templates  # noqa: F401
from tests.test_watch_songs import DRUM, FLUTE, SONGS

AT = datetime(2026, 1, 2, 3, 4, 5)
BEST, CROWN, BOTH = ShotRule(crown=False), ShotRule(best=False), ShotRule()
FIRST = PlayResult(score=700000, good=200, ok=50, bad=10, combo=120, renda=60, crown=2, course=3, score_type="通常",
                   support=False, auto=False)


@pytest.mark.parametrize(("new_best", "new_crown", "best", "crown", "both"), [
    (True, False, True, False, True),
    (False, True, False, True, True),
    (True, True, True, True, True),
    (False, False, False, False, False),
    (None, False, True, False, True),
    (False, None, False, True, True),
    (None, None, True, True, True),
])
def test_chosen_updates_and_unknown_ones_are_kept(new_best, new_crown, best, crown, both):
    judged = {"new_best": new_best, "new_crown": new_crown}
    known = [rule.keeps(titled=True, support=False, auto=False, **judged) for rule in (BEST, CROWN, BOTH)]
    assert known == [best, crown, both]
    for rule in (BEST, CROWN, BOTH):
        for support, auto in ((True, False), (False, True), (True, None), (None, True)):
            assert not rule.keeps(titled=True, support=support, auto=auto, **judged)
            assert rule.keeps(titled=False, support=support, auto=auto, **judged)
        assert rule.keeps(titled=False, support=False, auto=False, **judged)


class Output:
    """1 曲目の結果を残した後の保存先。"""

    def __init__(self, folder, rule):
        self.folder = folder
        self.songs = folder.parent / "songs.tsv"
        self.songs.write_text(SONGS, encoding="utf-8")
        with closing(Store(folder / "donderfolio.sqlite3")) as store:
            [music] = store.register_songs([m for m in load_songs(self.songs).songs if m.title == DRUM])
        self.song = IdentifiedSong(DRUM, music)
        self.logs, self.details, self.count = [], [], 0
        self.listener = ResultOutput(folder, FileOutputs(folder), self.logs.append, lambda image: self.song,
                                     shot_rule=rule, detail=self.details.append)
        assert self.play(FIRST)  # 初めての結果は、スコアも王冠も更新

    def play(self, result):
        """画像を残したか。履歴の shot とログも、それに合うことを確かめる。"""
        self.stamp = f"{AT + timedelta(minutes=self.count):%Y%m%d-%H%M%S}"
        details = len(self.details)
        self.listener.result_decided(result, AT + timedelta(minutes=self.count), np.zeros((4, 4, 3), np.uint8))
        self.count += 1
        kept = (self.folder / "shots" / f"{self.stamp}.png").exists()
        assert [self.stamp in text for text in self.details[details:]] == ([] if kept else [True])
        if self.plays()[-1]["stamp"] == self.stamp:
            assert self.plays()[-1]["shot"] == (f"shots/{self.stamp}.png" if kept else None)
        return kept

    def plays(self):
        """古い順。"""
        with closing(Store(self.folder / "donderfolio.sqlite3")) as store:
            return sorted(store.plays(), key=lambda play: play["id"])

    def rows(self):
        with open(self.folder / "plays.tsv", encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file, delimiter="\t"))


@pytest.fixture
def make(tmp_path):
    made = []

    def make(rule):
        (tmp_path / "out").mkdir()
        made.append(Output(tmp_path / "out", rule))
        return made[-1]

    yield make
    for output in made:
        output.listener.close()


@pytest.mark.parametrize(("rule", "better_score", "better_crown"), [
    (BEST, True, False), (CROWN, False, True), (BOTH, True, True)])
def test_only_the_chosen_updates_leave_an_image(make, rule, better_score, better_crown):
    output = make(rule)
    assert output.play(replace(FIRST, score=800000)) is better_score
    assert output.play(replace(FIRST, crown=3)) is better_crown
    assert output.play(replace(FIRST, score=900000, crown=4))
    assert not output.play(FIRST)
    assert output.play(replace(FIRST, score=None)) is rule.best
    assert output.play(replace(FIRST, crown=None)) is rule.crown
    assert output.play(replace(FIRST, course=None))
    assert not output.play(replace(FIRST, score=990000, auto=True))
    assert not output.play(replace(FIRST, score=990000, support=True))
    output.song = None
    assert output.play(FIRST) and output.play(replace(FIRST, auto=True))
    assert len(output.plays()) == len(output.rows()) == output.count and output.logs == []


def test_an_image_is_kept_when_the_database_fails(make, monkeypatch):
    output = make(BOTH)

    def fail(*args):
        raise OSError("わざと")

    monkeypatch.setattr(Store, "record", fail)
    assert output.play(FIRST)
    assert not output.play(replace(FIRST, auto=True))
    assert len(output.plays()) == 1 and len(output.rows()) == 3


def test_everything_else_remains_when_stopped_while_saving_the_image(make, monkeypatch):
    output = make(BOTH)

    def stop(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(recorder, "save_shot", stop)
    with pytest.raises(KeyboardInterrupt):
        output.play(replace(FIRST, score=800000))
    assert [play["score"] for play in output.plays()] == [700000, 800000]
    assert [(row["score"], row["new_best"]) for row in output.rows()] == [("700000", "1"), ("800000", "1")]
    written = json.loads((output.folder / "result.json").read_text(encoding="utf-8"))
    assert (written["stamp"], written["new_best"]) == (output.stamp, True)


def test_a_record_without_an_image_is_corrected_alone(make):
    output = make(BOTH)
    assert not output.play(FIRST) and not output.play(FIRST)
    output.listener.close()
    chosen = to_play(output.plays()[1])
    assert not chosen.has_shot
    assert name_play(output.folder, chosen, FLUTE, output.songs) == Named(FLUTE, 1, False, 0, True)
    assert [play["title"] for play in output.plays()] == [DRUM, FLUTE, DRUM]
    # 曲名が空の記録に入力するときも同じ
    output.song = None
    output.play(FIRST)
    output.listener.close()
    (output.folder / "shots" / f"{output.stamp}.png").unlink()
    assert name_play(output.folder, to_play(output.plays()[-1]), DRUM, output.songs) == Named(DRUM, 1, False, 0, True)


def test_only_the_log_file_tells_that_no_image_was_kept(tmp_path, templates):  # noqa: F811
    out, songs = tmp_path / "out", tmp_path / "songs.tsv"
    songs.write_text(SONGS, encoding="utf-8")
    images = one_play({"演奏": playing_screen(), "選曲": song_list_screen(),
                       "完成": result_screen(FULL, balloon="normal", title="Drum gji")})
    run = Stopping(out, images * 2, templates=templates, songs=songs, shot_rule=BOTH).run()
    first, second = run.output.of("結果")
    assert (first["new_best"], second["new_best"], second["new_crown"]) == (True, False, False)
    assert [path.stem for path in (out / "shots").iterdir()] == [first["stamp"]]
    [told] = [text for text in texts(out) if "画像を保存せず" in text]
    assert second["stamp"] in told
    assert not any("画像を保存せず" in text for text in run.output.of("ログ"))
