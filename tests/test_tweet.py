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
from donderfolio.domain.tweet import WEIGHT_MAX, CrownUpdate, DayPlays, count_crowns, tweet_text, tweet_weight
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


START, AFTER = "2026-12-02", "2026-12-05"


@pytest.mark.parametrize(("updates", "counts"), [
    ([update(2, date=START), update(3, date=DAY)], {8: {3: 1}}),  # 範囲の中で 2 回上がっても 1 回
    ([update(2, date="2026-12-01"), update(3, date=START), update(4, date=DAY)], {8: {4: 1}}),
    ([update(3, date="2026-12-01"), update(2, date=BEFORE), update(3, date=DAY)], {}),  # もう一方の種類で、範囲の前に取っていた
    ([update(2, date=START), update(2, date=DAY)], {8: {2: 1}}),  # 通常と真打のどちらでも取った
    ([update(2, date=DAY), update(4, date=AFTER)], {8: {2: 1}}),  # 範囲の後は見ない
    ([update(4, date=AFTER)], {}),
    ([update(2, date=None), update(2, date=DAY)], {}),
    ([update(2, date=START, star=None), update(3, 2, date=DAY)], {None: {2: 1}, 8: {3: 1}}),
])
def test_crowns_in_a_range(updates, counts):
    assert count_crowns(updates, DAY, START) == counts


@pytest.mark.parametrize(("start", "end", "first"), [
    ("2026-12-26", "2026-12-28", "12/26〜12/28"),
    ("2026-12-30", "2027-01-03", "2026/12/30〜2027/1/3"),
])
def test_a_range_is_written_on_the_first_line(start, end, first):
    text = tweet_text(DayPlays(end, 35, 12354, [update(3, date=end)], start))
    assert text == f"{first}\nプレイ数:35、打数:12354\n☆8 FC+1\n#Donderfolio"


def test_a_range_of_one_day_reads_the_same_as_before():
    updates = [update(4, 1, star=10), update(2, 2, star=None), update(2, 3, date=BEFORE)]
    assert tweet_text(DayPlays(DAY, 3, 500, updates, DAY)) == tweet_text(DayPlays(DAY, 3, 500, updates))


@pytest.mark.parametrize(("text", "weight"), [
    ("", 0), ("a1 \n#+:/", 8), ("あ漢、。", 8), ("☆〜", 4), ("ｱ", 2), ("Aあ", 3)])
def test_the_length_is_counted_like_x_does(text, weight):
    assert tweet_weight(text) == weight


def many_updates(stars, each):
    """どの★でも、3 種類の王冠が each 個ずつ増えている。"""
    return [update(crown, uid=n * 100 + crown * 10000, star=star, course=index)
            for index, star in enumerate(stars) for crown in (2, 3, 4) for n in range(each)]


def test_a_long_text_drops_the_lowest_stars():
    stars = [*range(10, 0, -1), None]
    text = tweet_text(DayPlays(DAY, 9999, 9999999, many_updates(stars, 100), START))
    first, second, *lines, rest, tag = text.split("\n")
    assert (first, second, rest, tag) == ("12/2〜12/4", "プレイ数:9999、打数:9999999", "ほか", "#Donderfolio")
    assert lines == [f"☆{star} DFC+100、FC+100、CL+100" for star in stars[:len(lines)]]
    assert 0 < len(lines) < len(stars)
    weight = tweet_weight(text)
    # 1 行戻すと超える（すべての行が残るときだけ「ほか」が要らないが、ここでは当たらない）
    assert weight <= WEIGHT_MAX < weight + tweet_weight(f"☆{stars[len(lines)]} DFC+100、FC+100、CL+100\n")


def test_a_text_within_the_limit_keeps_every_line():
    text = tweet_text(DayPlays(DAY, 30, 9999, many_updates(range(10, 2, -1), 1), START))
    assert "ほか" not in text and text.count("☆") == 8


def record(folder: Path,at: datetime, *results, title="架空の曲", star=8):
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
