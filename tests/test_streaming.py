"""配信ページの問い合わせへの答えと、監視で起きたことのメッセージ。"""
import copy
import json
from dataclasses import replace
from datetime import datetime

import pytest

from donderfolio.adapters import protocol
from donderfolio.adapters.recorder import playing_payload, result_payload
from donderfolio.adapters.store import STATUS_ABANDONED, Store
from donderfolio.adapters.streaming import LOG_LINES, LiveEvents, RequestHandler
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.play import PlayResult
from donderfolio.domain.records import Best, Music
from donderfolio.domain.screen import ScreenState
from donderfolio.domain.tweet import tweet_text

NOON = datetime(2026, 12, 4, 12, 0, 0)
RESULT = PlayResult(course=3, score=900000, good=500, ok=50, bad=5, combo=300, renda=40, crown=2)
SONG = IdentifiedSong("架空の曲", None)


class Clock:
    def __init__(self, now=NOON):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    yield store
    store.close()


def record(store, at, title="架空の曲"):
    store.record(result_payload(RESULT, at, IdentifiedSong(title, None)))


def ask(store, type_name, clock=None, **payload):
    text = json.dumps({"type": type_name, "payload": {"request_id": "r1", **payload}})
    [message] = protocol.answer(text, RequestHandler(store, clock or Clock()))
    json.dumps(message)  # そのまま送れる
    assert message["payload"]["request_id"] == "r1"
    return message["type"], message["payload"]


def titles(entries):
    return [entry["music"]["title"] for entry in entries]


# ---- 問い合わせ ----

def test_recent_returns_the_newest_first_up_to_the_limit(store):
    for n in range(3):
        record(store, NOON.replace(minute=n), f"架空の曲{n}")
    kind, payload = ask(store, "recent.request", limit=2)
    assert kind == "recent.response"
    assert titles(payload["entries"]) == ["架空の曲2", "架空の曲1"]


@pytest.mark.parametrize("day", ["2026-12-04", "20261204"])
def test_day_returns_only_that_day_oldest_first(store, day):
    record(store, datetime(2026, 12, 3, 12), "前の日")
    record(store, datetime(2026, 12, 4, 12), "昼")
    record(store, datetime(2026, 12, 5, 2), "深夜")
    record(store, datetime(2026, 12, 5, 6), "次の日")
    kind, payload = ask(store, "day.request", date=day)
    assert kind == "day.response"
    assert payload["business_date"] == "2026-12-04"
    assert titles(payload["results"]) == ["昼", "深夜"]
    assert payload["summary"]["results"] == 2
    assert payload["summary"]["best_score"] == 900000
    assert [(row["star"], row["plays"]) for row in payload["stars"]] == [(None, 2)]


def test_day_without_a_date_follows_the_six_am_cutoff(store):
    clock = Clock(datetime(2026, 12, 5, 5, 59, 59))
    assert ask(store, "day.request", clock)[1]["business_date"] == "2026-12-04"
    clock.now = datetime(2026, 12, 5, 6)
    assert ask(store, "day.request", clock)[1]["business_date"] == "2026-12-05"


def test_an_abandoned_play_counts_as_a_play_but_not_as_a_result(store):
    session = store.start_session("2026-12-04")
    store.finish_session(session, {"good": 10}, STATUS_ABANDONED)
    record(store, NOON)
    _, payload = ask(store, "day.request", days=1)
    assert (payload["summary"]["plays"], payload["summary"]["results"]) == (1, 1)
    assert [play["status"] for play in payload["plays"]] == [STATUS_ABANDONED]
    assert payload["notes_by_date"][0]["plays"] == 1
    assert payload["notes_by_date"][0]["judge"]["total"] == 10


def test_an_empty_database_gives_empty_lists_and_zero_counts(store):
    assert ask(store, "recent.request")[1]["entries"] == []
    _, payload = ask(store, "day.request", days=3)
    assert (payload["results"], payload["plays"], payload["stars"]) == ([], [], [])
    assert (payload["summary"]["plays"], payload["summary"]["results"]) == (0, 0)
    assert payload["score_gain"] == {"total": 0, "entries": []}
    assert [(row["business_date"], row["plays"]) for row in payload["notes_by_date"]] == [
        ("2026-12-02", 0), ("2026-12-03", 0), ("2026-12-04", 0)]


@pytest.mark.parametrize(("type_name", "args", "code"), [
    ("bests.request", {"limit": 201}, "INVALID_REQUEST"),
    ("unknown.request", {}, "INVALID_REQUEST"),
    ("recent.request", {"limit": 0}, "INVALID_REQUEST"),
    ("recent.request", {"limit": 51}, "INVALID_REQUEST"),
    ("day.request", {"date": "0001-01-01"}, "INVALID_REQUEST"),
])
def test_requests_that_cannot_be_answered_become_errors(store, type_name, args, code):
    kind, payload = ask(store, type_name, **args)
    assert (kind, payload["code"]) == ("error", code)


def record_song(store, at, title="架空の曲", star=8, **change):
    [song] = store.register_songs([Music(0, "", title, stars=(0, 0, 0, star, 0))])
    result = replace(RESULT, **{"score_type": "通常", "support": False, "auto": False, **change})
    store.record({**result_payload(result, at, IdentifiedSong(title, song)), "uid": song.uid})


def test_a_tweet_sums_up_the_days_in_the_range(store):
    record_song(store, datetime(2026, 12, 1, 12), crown=2)
    record_song(store, datetime(2026, 12, 2, 5, 59), "前の日の曲", crown=2)  # 6 時までは前の日
    record_song(store, datetime(2026, 12, 2, 6), "二度上がる曲", crown=2)
    # 3 日は記録が無い
    record_song(store, datetime(2026, 12, 4, 12), "二度上がる曲", crown=3)
    record_song(store, datetime(2026, 12, 4, 13), crown=2, score_type="真打")  # 通常では、範囲の前に取っていた
    record_song(store, datetime(2026, 12, 5, 5, 59), "星の無い曲", star=0, crown=2)
    record_song(store, datetime(2026, 12, 5, 6), "次の日の曲", crown=4)
    for day, good in (("2026-12-01", 1000), ("2026-12-02", 100), ("2026-12-04", 20), ("2026-12-05", 1000)):
        store.finish_session(store.start_session(day), {"good": good})
    store.start_session("2026-12-04")

    kind, payload = ask(store, "tweet.request", **{"from": "2026-12-02", "to": "20261204"})
    assert kind == "tweet.response"
    assert payload == {
        "request_id": "r1", "from": "2026-12-02", "to": "2026-12-04", "count": 4,
        "text": "12/2〜12/4\nプレイ数:4、打数:120\n☆8 FC+1\n☆不明 CL+1\n#Donderfolio"}


def test_a_tweet_without_dates_is_the_one_of_the_app(store):
    assert ask(store, "tweet.request")[1] == {
        "request_id": "r1", "text": None, "from": "2026-12-04", "to": "2026-12-04", "count": 0}
    record_song(store, datetime(2026, 11, 30, 12))
    record_song(store, datetime(2026, 12, 1, 12), crown=3)
    _, payload = ask(store, "tweet.request")
    assert (payload["from"], payload["to"], payload["count"]) == ("2026-12-01", "2026-12-01", 1)
    assert payload["text"] == tweet_text(store.last_day()) == "プレイ数:1、打数:0\n☆8 FC+1\n#Donderfolio"


def test_a_range_without_plays_has_no_text(store):
    record(store, NOON)
    _, payload = ask(store, "tweet.request", **{"from": "2026-12-01", "to": "2026-12-03"})
    assert (payload["text"], payload["count"]) == (None, 0)


@pytest.mark.parametrize("dates", [
    {"from": "2026-13-01"}, {"to": "きのう"}, {"from": 20261204}, {"from": ""},
    {"from": "2026-12-05", "to": "2026-12-04"},
    {"from": "2026-01-01", "to": "2027-01-02"},  # 367 日
])
def test_a_wrong_range_is_an_error(store, dates):
    kind, payload = ask(store, "tweet.request", **dates)
    assert (kind, payload["code"]) == ("error", "INVALID_REQUEST")


def test_the_longest_range_is_366_days(store):
    assert ask(store, "tweet.request", **{"from": "2026-01-01", "to": "2027-01-01"})[0] == "tweet.response"


def test_history_returns_only_the_chart_newest_first(store):
    [song] = store.register_songs([Music(0, "", "架空の曲")])
    for n, course in enumerate([3, 3, 2]):
        at = NOON.replace(minute=n)
        store.record({**result_payload(replace(RESULT, course=course, score=900000 + n), at, SONG), "uid": song.uid})
    kind, payload = ask(store, "history.request", uid=song.uid, course=3)
    assert kind == "history.response"
    assert (payload["uid"], payload["course"]) == (song.uid, 3)
    assert [entry["score"] for entry in payload["entries"]] == [900001, 900000]
    assert ask(store, "history.request", uid=song.uid, course=0)[1]["entries"] == []


def test_bests_follow_the_last_score_type_unless_asked(store):
    [song, _] = store.register_songs([Music(0, "", "かくうの曲"), Music(0, "", "別の曲", stars=(1, 0, 0, 0, 0))])
    store.upsert_bests([Best(song.uid, 3, 900000, crown=2, score_type="通常"), Best(song.uid, 3, 1000000, crown=3, score_type="真打")])
    kind, payload = ask(store, "bests.request")
    assert kind == "bests.response"
    # ★の分からない曲は遊んだ譜面だけ、★の分かる曲は遊んでいなくても出る
    assert [(e["title"], e["star"], e["score"]) for e in payload["entries"]] == [("別の曲", 1, None), ("かくうの曲", None, 900000)]
    assert (payload["total"], payload["score_type"]) == (2, "通常")
    _, payload = ask(store, "bests.request", score_type="真打", played="played")
    assert ([e["score"] for e in payload["entries"]], payload["score_type"]) == ([1000000], "真打")
    assert ask(store, "bests.request", q="カクウ")[1]["total"] == 1


def test_notes_and_log_lines_are_kept_for_pages_opened_later():
    sent = []
    events = LiveEvents(sent.append, Clock())
    events.judge_counted({"total": 1}, {"total": 5})
    events.log_appended([])
    for n in range(LOG_LINES + 5):
        events.log_appended([(NOON, f"行{n}")])
    assert len(sent) == 1 + LOG_LINES + 5
    state, judge, log = events.snapshot()
    assert (judge["type"], judge["payload"]["daily"], judge["payload"]["business_date"]) == ("judge.tick", {"total": 5}, "2026-12-04")
    lines = log["payload"]["lines"]
    assert (len(lines), lines[0]["text"], lines[-1]["text"]) == (LOG_LINES, "行5", f"行{LOG_LINES + 4}")
    assert lines[0]["ts"].startswith("2026-12-04T12:00:00")


def test_the_snapshot_has_the_song_selected_after_the_last_play():
    events = LiveEvents(lambda message: None, Clock())
    events.result_recorded(result_payload(RESULT, NOON, SONG))
    events.select_changed(protocol.select_changed({"title": "次の曲"}))
    assert [m["type"] for m in events.snapshot()] == ["state.changed", "result.recorded", "select.changed"]
    events.play_started(playing_payload(NOON, SONG))
    assert [m["type"] for m in events.snapshot()] == ["state.changed", "play.started"]


def test_broken_json_becomes_an_error(store):
    [message] = protocol.answer("{", RequestHandler(store, Clock()))
    assert message["type"] == "error"
    assert (message["payload"]["code"], message["payload"]["request_id"]) == ("INVALID_REQUEST", None)


# ---- 監視で起きたこと ----

def test_events_are_sent_in_order_without_changing_the_given_values():
    sent = []
    events = LiveEvents(sent.append, Clock())
    late = datetime(2026, 12, 5, 2)
    playing, result = playing_payload(late, SONG), result_payload(RESULT, late, SONG)
    before = copy.deepcopy((playing, result))

    events.state_changed(ScreenState.SELECT)
    events.state_changed(ScreenState.PLAYING)
    events.state_changed(ScreenState.PLAYING)  # 変わっていないので送らない
    events.play_started(playing)
    events.result_recorded(result)

    assert (playing, result) == before
    assert [m["type"] for m in sent] == ["state.changed", "state.changed", "play.started", "result.recorded"]
    first, second, started, recorded = [m["payload"] for m in sent]
    assert first == {"state": "選曲画面", "previous_state": None}
    assert second == {"state": "プレイ中", "previous_state": "選曲画面"}
    assert started["music"]["title"] == "架空の曲"
    assert started["business_date"] == recorded["business_date"] == "2026-12-04"
    assert (recorded["stamp"], recorded["score"], recorded["cleared"]) == ("20261205-020000", 900000, True)
    assert (recorded["music"]["title"], recorded["music"]["course_name"]) == ("架空の曲", "おに")

    result["play"]["score"] = 0  # 後で変えても、覚えた値は変わらない
    assert events.snapshot()[1]["payload"]["play"]["score"] == 900000


@pytest.mark.parametrize("change", [{}, {"music": None}])
def test_an_unknown_song_is_sent_as_empty_values(change):
    sent = []
    LiveEvents(sent.append, Clock()).play_started({**playing_payload(NOON, None), **change})
    music = sent[0]["payload"]["music"]
    assert "title" in music
    assert set(music.values()) == {None}


def test_an_unreadable_time_leaves_the_business_date_empty():
    sent = []
    LiveEvents(sent.append, Clock()).play_started({**playing_payload(NOON, SONG), "time": None})
    assert sent[0]["payload"]["business_date"] is None


def test_snapshot_has_the_state_and_only_the_last_play_or_result():
    events = LiveEvents(lambda message: None, Clock())
    [state] = events.snapshot()
    assert (state["type"], state["payload"]["state"]) == ("state.changed", "待機")

    events.state_changed(ScreenState.RESULT)
    events.result_recorded(result_payload(RESULT, NOON, SONG))
    assert [m["type"] for m in events.snapshot()] == ["state.changed", "result.recorded"]

    events.play_started(playing_payload(NOON, None))
    events.state_changed(ScreenState.PLAYING)
    state, play = events.snapshot()
    assert state["payload"]["state"] == "プレイ中"
    assert (play["type"], play["payload"]["music"]["title"]) == ("play.started", None)


def test_a_message_is_in_the_snapshot_by_the_time_it_is_sent():
    seen = []
    events = LiveEvents(lambda message: seen.append(message in events.snapshot()), Clock())
    events.state_changed(ScreenState.PLAYING)
    events.play_started(playing_payload(NOON, SONG))
    assert seen == [True, True]


def test_day_rolled_is_sent_once():
    sent = []
    clock = Clock(datetime(2026, 12, 5, 5, 59, 59))
    events = LiveEvents(sent.append, clock)
    events.check_day()
    assert sent == []
    clock.now = datetime(2026, 12, 5, 6)
    events.check_day()
    events.check_day()
    assert [(m["type"], m["payload"]) for m in sent] == [
        ("day.rolled", {"previous_date": "2026-12-04", "current_date": "2026-12-05"})]
