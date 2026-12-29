"""1 日の成果のツイート文と、投稿画面を開くボタン。曲名は架空のもの。"""
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.records import read_tweet
from donderfolio.adapters.recorder import database_payload, result_payload
from donderfolio.adapters.store import Store
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.records import Music
from donderfolio.domain.tweet import CrownUpdate, DayPlays, count_crowns, tweet_text
from tests.test_gui import STAMP, FakeMonitor, opened
from tests.test_watch import FakeDesktop
from tests.test_watch_record import FULL

DAY, BEFORE = "2026-12-04", "2026-12-03"


def update(crown, uid=1, date=DAY, star=8, course=3):
    return CrownUpdate(date, uid, course, crown, star)


@pytest.mark.parametrize(("updates", "counts"), [
    ([], {}),
    ([update(2)], {8: {2: 1}}),
    ([update(2), update(3), update(4)], {8: {4: 1}}),  # 同じ譜面は、一番上の王冠で 1 回
    ([update(2, date=BEFORE), update(3)], {8: {3: 1}}),
    ([update(3, date=BEFORE), update(4)], {8: {4: 1}}),
    ([update(3, date=BEFORE)], {}),
    ([update(3, date=BEFORE), update(2), update(3)], {}),  # 通常と真打のもう一方で、すでに取っていた
    ([update(2), update(2, course=4, star=10), update(2, 2), update(3, 3)], {8: {2: 2, 3: 1}, 10: {2: 1}}),
    ([update(2, star=None)], {None: {2: 1}}),
])
def test_crowns(updates, counts):
    assert count_crowns(updates, DAY) == counts


def test_the_text():
    updates = [update(4, 1, star=10), update(3, 2, star=10), update(3, 3, star=10), update(2, 4, star=10),
               update(2, 5, star=None), update(3, 6, star=9), update(2, 7, date=BEFORE)]
    assert tweet_text(DayPlays(DAY, 35, 12354, updates)) == (
        "プレイ数:35、打数:12354\n☆10 DFC+1、FC+2、CL+1\n☆9 FC+1\n☆不明 CL+1\n#Donderfolio")
    assert tweet_text(DayPlays(DAY, 1, 0)) == "プレイ数:1、打数:0\n#Donderfolio"


def record(folder: Path, at: datetime, *results, title="架空の曲", star=8):
    with closing(Store(folder / "donderfolio.sqlite3")) as store:
        [music] = store.register_songs([Music(0, "", title, stars=(0, 0, 0, star, 0))])
        for result in results:
            song = IdentifiedSong(title, music)
            store.record(database_payload(result_payload(result, at, song), song))


def test_the_last_day_is_used_even_after_the_day_has_changed(tmp_path):
    record(tmp_path, datetime(2026, 12, 3, 12), replace(FULL, crown=2))
    record(tmp_path, datetime(2026, 12, 5, 5, 59), replace(FULL, crown=0), replace(FULL, crown=3))  # 6 時までは前の日
    with closing(Store(tmp_path / "donderfolio.sqlite3")) as store:
        for date, good in ((BEFORE, 1000), (DAY, 300), (DAY, 0)):
            store.finish_session(store.start_session(date), {"good": good, "ok": 20, "bad": 3, "renda": 4})
    assert read_tweet(tmp_path) == "プレイ数:2、打数:354\n☆8 FC+1\n#Donderfolio"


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
