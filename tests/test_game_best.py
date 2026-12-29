"""選曲画面で見たゲームの自己ベストの規則と、その保存。"""
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from donderfolio.adapters.recorder import database_payload, result_payload
from donderfolio.adapters.store import Store
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.game_best import GameBest, judge_game_best
from donderfolio.domain.records import Best, Music
from tests.test_watch_record import FULL, START

KEYS = ("score", "good", "ok", "bad", "combo", "renda")
PLAY = replace(FULL, course=3, score_type="真打", support=False, auto=False, crown=2, score=800000)
SEEN = GameBest("真打", 900000, 300, 40, 5, 200, 60, 3)
SONGS = [Music(0, "", "架空の曲"), Music(0, "", "別の架空の曲")]


@pytest.mark.parametrize(("values", "crown", "expected"), [
    ((900000, 300, 40, 5, 200, 60), 3, SEEN),  # 王冠はスコアと別のプレイのもの
    ((900000, 300, 40, 5, 200, 60), None, replace(SEEN, crown=None)),
    ((900000, 300, 40, 5, 341, 60), 3, None),  # コンボが多すぎる
    ((900000, 300, 40, 0, 339, 60), 3, None),  # 不可が無いのにコンボが切れている
    ((900000, 300, 40, 0, 340, 60), 2, None),  # フルコンボなのに王冠が低い
    ((900000, 300, 0, 0, 300, 60), 3, None),
    ((0, 0, 0, 0, 0, 0), 3, GameBest("真打", crown=3)),
    ((0, 0, 0, 0, 0, 0), 0, None),
    ((0, 0, 0, 0, 0, 0), None, None),
    ((0, 1, 0, 0, 1, 0), 3, None),
])
def test_values_that_do_not_agree_are_dropped(values, crown, expected):
    assert judge_game_best(dict(zip(KEYS, values, strict=True)), crown, "真打") == expected


class Opened:
    def __init__(self, path):
        self.store = Store(path)
        self.songs = self.store.register_songs(SONGS)
        self.uid = self.songs[0].uid

    def play(self, song=0, **changes):
        music = None if song is None else self.songs[song]
        payload = {**result_payload(replace(PLAY, **changes), START)}
        payload["music"]["title"] = music and music.title
        recorded = self.store.record(database_payload(payload, IdentifiedSong(music.title, music) if music else None))
        return recorded.play_id, recorded.update

    def see(self, song=0, **changes):
        return self.store.import_game_best(self.songs[song].uid, 3, replace(SEEN, **changes))

    def best(self, song=0, score_type="真打"):
        return self.store.tables(score_type)[1].get((self.songs[song].uid, 3))

    def judged(self):
        return [(row["best_before"], row["new_best"], row["new_crown"]) for row in reversed(self.store.plays())]

    def name(self, song, ids, old=None):
        return self.store.name_plays([SONGS[song]], ids, [], lambda rows: None, old)


@pytest.fixture
def opened(tmp_path):
    result = Opened(tmp_path / "a.sqlite3")
    yield result
    result.store.close()


def test_the_values_become_the_best_without_the_crown(opened):
    assert opened.see()
    assert opened.best() == Best(opened.uid, 3, 900000, 300, 40, 5, 200, 60, None, 0, "真打")
    assert opened.best(score_type="通常") is None
    [row] = opened.store.bests()
    assert (row["crown_name"], row["game_crown_name"]) == (None, "フルコンボ")
    assert opened.store.plays() == []


def test_seeing_the_same_again_changes_nothing(opened):
    assert opened.see()
    assert not opened.see() and not opened.see(score=850000, crown=2) and not opened.see(crown=None)
    assert opened.see(crown=4) and opened.see(score=950000)
    assert opened.see(score_type="通常", score=1)
    assert opened.best().score == 950000


def test_a_play_is_compared_with_the_game(opened):
    opened.see()
    _, lower = opened.play(crown=3)
    assert (lower.before.score, lower.new_best, lower.new_crown, lower.first_play) == (900000, False, False, False)
    _, higher = opened.play(score=950000, crown=4)
    assert (higher.new_best, higher.new_crown) == (True, True)
    assert opened.best().crown == 4 and opened.best().play_count == 2


def test_the_crown_counts_for_both_types_but_the_score_does_not(opened):
    opened.see(score=None, good=None, ok=None, bad=None, combo=None, renda=None, score_type="通常")
    assert opened.best(score_type="通常") is None
    for kind in ("通常", "真打"):
        _, update = opened.play(score_type=kind, crown=3)
        assert (update.new_best, update.new_crown, update.first_play) == (True, False, True)


def test_an_unread_crown_does_not_claim_an_update(opened):
    opened.see(crown=None)
    assert opened.play()[1].new_crown is None


def test_the_better_record_stays(opened):
    opened.play(score=990000)
    before = opened.best()
    assert opened.see()
    assert opened.best() == before


def test_naming_a_play_keeps_what_was_seen_and_judges_in_order(opened):
    early, _ = opened.play(None, score=700000)
    opened.see()
    late, _ = opened.play(None, score=950000, crown=4)
    opened.play(score=960000, crown=4)
    opened.name(0, {early, late})
    assert opened.judged() == [(None, 1, 1), (900000, 1, 1), (950000, 1, 0)]
    assert opened.best().score == 960000 and opened.best().play_count == 3


def test_renaming_a_play_leaves_what_was_seen(opened):
    opened.see()
    wrong, _ = opened.play(score=990000, crown=4)
    opened.play(score=920000, crown=3)
    opened.name(1, {wrong}, "架空の曲")
    assert opened.best().score == 920000 and opened.best().crown == 3
    assert opened.judged() == [(None, 1, 1), (900000, 1, 0)]
    assert opened.best(1).score == 990000


def test_renaming_the_only_play_returns_to_what_was_seen(opened):
    opened.see()
    wrong, _ = opened.play(score=990000)
    opened.name(1, {wrong}, "架空の曲")
    assert opened.best() == Best(opened.uid, 3, 900000, 300, 40, 5, 200, 60, None, 0, "真打")


def test_scores_can_be_imported_before_and_after(opened):
    opened.see()
    opened.store.import_bests(SONGS, [(SONGS[0], Best(0, 3, 910000, crown=2, score_type="真打"))], ["真打"])
    assert (opened.best().score, opened.best().crown) == (910000, 2)
    assert opened.see(score=930000)
    assert (opened.best().score, opened.best().crown) == (930000, 2)


def test_an_old_database_is_read_and_then_extended(tmp_path):
    path = tmp_path / "old.sqlite3"
    old = Opened(path)
    old.play()
    old.store.close()
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TABLE game_best")
        db.commit()
    with closing(Store(path, existing=True)) as store:
        assert store.bests()[0]["game_crown_name"] is None
        store.name_plays([SONGS[1]], {1}, [], lambda rows: None, "架空の曲")
    again = Opened(path)
    assert again.best(1).score == 800000 and again.see(1)
    assert again.best(1).score == 900000
    again.store.close()


def test_a_database_failure_is_an_os_error(opened):
    opened.store.db.execute("DROP TABLE best")
    with pytest.raises(OSError, match="ゲームの自己ベスト"):
        opened.see()
    assert opened.store.db.execute("SELECT COUNT(*) FROM game_best").fetchone()[0] == 0
