"""1 日の成果のツイート文と、投稿画面を開くボタン。曲名は架空のもの。"""
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from dondafolio.adapters.gui.preferences import Form
from dondafolio.adapters.gui.records import read_tweet
from dondafolio.adapters.recorder import database_payload, result_payload
from dondafolio.adapters.store import Store
from dondafolio.application.song_identifying import IdentifiedSong
from dondafolio.domain.records import Best, Music
from dondafolio.domain.tweet import CrownUpdate, DayPlays, count_growth, tweet_text
from tests.test_gui import STAMP, FakeMonitor, opened
from tests.test_watch import FakeDesktop
from tests.test_watch_record import FULL

DAY, BEFORE = "2026-12-04", "2026-12-03"
SHIN, NORMAL = "真打", "通常"


def update(crown, uid=1, date=DAY, star=8, score_type=SHIN, first=False, course=3):
    return CrownUpdate(date, uid, course, score_type, crown, star, first)


@pytest.mark.parametrize(("updates", "growth"), [
    ([], {}),
    ([update(2)], {8: {2: 1}}),
    ([update(3)], {8: {2: 1, 3: 1}}),  # 初めてのクリアがフルコンボなら、両方が増える
    ([update(2), update(3), update(4)], {8: {2: 1, 3: 1}}),  # 同じ譜面は 1 回
    ([update(2, date=BEFORE), update(4)], {8: {3: 1}}),
    ([update(3, date=BEFORE), update(4)], {}),
    ([update(2, date=BEFORE, score_type=NORMAL), update(2)], {}),  # もう一方の種類でクリア済み
    ([update(2), update(2, course=4, star=10), update(2, 2)], {8: {2: 2}, 10: {2: 1}}),
    ([update(2, star=None)], {None: {2: 1}}),
])
def test_growth(updates, growth):
    assert count_growth(updates, DAY, ()) == growth


@pytest.mark.parametrize(("updates", "growth"), [
    ([update(2)], {8: {2: 1}}),  # クリアへ更新したのだから、前は未クリア
    ([update(3)], {8: {3: 1}}),  # 前からクリアしていたかもしれない
    ([update(4)], {}),
    ([update(4, first=True)], {8: {2: 1, 3: 1}}),
    ([update(2, date=BEFORE), update(4)], {8: {3: 1}}),
    ([update(3, score_type=NORMAL)], {8: {2: 1, 3: 1}}),  # 取り込んでいない種類
])
def test_growth_that_cannot_be_known_is_not_counted(updates, growth):
    assert count_growth(updates, DAY, {SHIN}) == growth


def test_the_text():
    updates = [update(2, 1), update(3, 2, star=10), update(2, 3, star=None), update(3, 4), update(2, 5, date=BEFORE)]
    assert tweet_text(DayPlays(DAY, 12, updates), ()) == (
        "太鼓の達人 ドンダフルフェスティバル\n12/4 の成果（プレイ 12 回）\n"
        "★10 クリア +1 フルコンボ +1\n★8 クリア +2 フルコンボ +1\n★不明 クリア +1\n#Dondafolio")
    assert tweet_text(DayPlays(DAY, 1), ()) == (
        "太鼓の達人 ドンダフルフェスティバル\n12/4 の成果（プレイ 1 回）\n#Dondafolio")


def record(folder: Path, at: datetime, *results, title="架空の曲", star=8):
    with closing(Store(folder / "dondafolio.sqlite3")) as store:
        [music] = store.register_songs([Music(0, "", title, stars=(0, 0, 0, star, 0))])
        for result in results:
            song = IdentifiedSong(title, music)
            store.record(database_payload(result_payload(result, at, song), song))


def test_the_last_day_is_used_even_after_the_day_has_changed(tmp_path):
    record(tmp_path, datetime(2026, 12, 3, 12), replace(FULL, crown=2))
    record(tmp_path, datetime(2026, 12, 5, 5, 59), replace(FULL, crown=0), replace(FULL, crown=3))  # 6 時までは前の日
    assert read_tweet(tmp_path).splitlines()[1:3] == ["12/4 の成果（プレイ 2 回）", "★8 フルコンボ +1"]


def test_an_imported_crown_is_not_counted_as_new(tmp_path):
    song = Music(0, "", "架空の曲", stars=(0, 0, 0, 8, 0))
    with closing(Store(tmp_path / "dondafolio.sqlite3")) as store:
        store.import_bests([song], [(song, Best(0, 3, score=1, crown=2, score_type=FULL.score_type))], [FULL.score_type])
    record(tmp_path, datetime(2026, 12, 4, 12), replace(FULL, crown=3))
    assert "★8 フルコンボ +1" in read_tweet(tmp_path)


def test_the_button_opens_the_text_even_while_monitoring(tmp_path):
    desktop = FakeDesktop()
    window = opened(FakeMonitor(), Form(str(tmp_path)), open_tweet=desktop.open_tweet)
    assert not window.controls.tweet  # まだプレイが無い
    record(tmp_path, datetime(2026, 12, 4, 12), FULL)
    window.actions.reload_records()
    assert window.controls.tweet
    assert desktop.tweets == []  # 押すまで開かない
    window.actions.open_tweet()
    assert desktop.tweets == [read_tweet(tmp_path)]


def test_a_browser_that_cannot_open_is_explained(tmp_path):
    def fail(text):
        raise OSError(2, "わざと")

    record(tmp_path, datetime(2026, 12, 4, 12), FULL)
    window = opened(FakeMonitor(), Form(str(tmp_path)), open_tweet=fail)
    window.actions.open_tweet()
    assert window.log[-1] == f"{STAMP}ツイートの画面を開けません: わざと"
