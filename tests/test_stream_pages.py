"""ページを出す側と、監視をつなぐ側を、別々に始めて止める。本物のサーバとクライアントで確かめる。"""
import contextlib
import sqlite3
import threading
from datetime import datetime

import pytest

from donderfolio.adapters.livestream import StreamPages, WatchFeed
from donderfolio.adapters.recorder import DATABASE, playing_payload, result_payload
from donderfolio.adapters.store import Store
from donderfolio.application.selecting import Selection
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.play import PlayResult
from donderfolio.domain.records import Best, Music
from donderfolio.domain.screen import ScreenState
from tests.test_watch_stream import FakeKeyboard, NoServer, NotSending, client, is_free, keyboards, port_of  # noqa: F401

NOON = datetime(2026, 12, 4, 12, 0, 0)
RESULT = PlayResult(course=3, score=900000, good=500, ok=50, bad=5, combo=300, renda=40, crown=2)
TITLE = "架空の曲"
STARS = (1, 3, 5, 7, None)


class Clock:
    now = NOON

    def __call__(self):
        return self.now


@pytest.fixture
def database(tmp_path):
    return tmp_path / DATABASE


@pytest.fixture
def opened():
    """始めた配信を、テストが失敗しても止める。"""
    with contextlib.ExitStack() as stack:
        def open_pages(database, port=0, **options):
            logs = []
            pages = StreamPages(database, port, options.pop("clock", Clock()), logs.append, **options)
            stack.callback(pages.close)
            pages.start()
            return pages, logs
        yield open_pages


def record(database):
    """1 回のプレイを残し、その曲を返す。"""
    with contextlib.closing(Store(database)) as store:
        [music] = store.register_songs([Music(0, "", TITLE, stars=(1, 3, 5, 7, 0))])
        session = store.start_session("2026-12-04", started_at="2026-12-04T11:58:00+09:00")
        song = IdentifiedSong(TITLE, music)
        payload = result_payload(RESULT, NOON, song)
        recorded = store.record({**payload, "uid": music.uid})
        store.upsert_bests([Best(music.uid, 3, RESULT.score, crown=2, play_count=1, score_type="通常")])
        store.link_session(recorded.play_id, session)
        store.finish_session(session, payload["play"])
    return song, payload


def types(messages):
    return [message["type"] for message in messages]


class Keeping(NoServer):
    """送ったものと、接続直後に送る値を見る。"""

    made: list["Keeping"] = []

    def __init__(self, port, lan, on_message, snapshot, log, draw_shot, draw_merged):
        super().__init__(port, lan, on_message, snapshot, log, draw_shot, draw_merged)
        self.sent, self.snapshot = [], snapshot
        self.made.append(self)

    def broadcast(self, message):
        self.sent.append(message)


@pytest.fixture
def kept(monkeypatch):
    monkeypatch.setattr(Keeping, "made", [])
    return Keeping.made


def test_records_can_be_asked_for_without_watching(database, opened):
    song, _ = record(database)
    _, logs = opened(database)
    with client(port_of(logs)) as page:
        assert page.read()["payload"]["state"] == "待機"
        assert [entry["score"] for entry in page.ask("bests.request", played="played")["entries"]] == [RESULT.score]
        [entry] = page.ask("history.request", uid=song.music.uid, course=3)["entries"]
        assert entry["score"] == RESULT.score
        day = page.ask("day.request")
        assert (day["summary"]["plays"], [entry["score"] for entry in day["results"]]) == (1, [RESULT.score])


def test_a_watch_can_be_connected_again(database, opened):
    song, payload = record(database)
    pages, logs = opened(database)
    port = port_of(logs)
    with client(port) as page:
        for feed in (WatchFeed(pages, logs.append), again := WatchFeed(pages, logs.append), again):
            feed.start()
            feed.state_changed(ScreenState.SELECT)
            page.wait_for("state.changed", state="選曲画面")
            feed.select_changed(Selection(song, 3, STARS))
            assert page.wait_for("select.changed")[1]["record"]["score"] == RESULT.score
            feed.state_changed(ScreenState.PLAYING)
            feed.play_started(playing_payload(NOON, song))
            assert page.wait_for("play.started")[1]["music"]["course"] == 3
            feed.result_recorded(payload)
            assert page.wait_for("result.recorded")[1]["best_after"]["score"] == RESULT.score
            feed.select_changed(Selection(song, 3, STARS))
            page.wait_for("select.changed")
            feed.close()
            page.wait_for("state.changed", state="待機")
            assert page.wait_for("select.changed")[1]["music"] is None
            assert page.ask("recent.request")["entries"]
    assert not any("失敗" in line for line in logs)


@pytest.mark.parametrize("playing", [False, True])
def test_the_song_of_the_last_watch_is_not_left(database, opened, kept, playing):
    song, _ = record(database)
    pages, _ = opened(database, open_server=Keeping)
    feed = WatchFeed(pages, print)
    feed.start()
    feed.state_changed(ScreenState.SELECT)
    feed.select_changed(Selection(song, 3, STARS))
    if playing:
        feed.state_changed(ScreenState.PLAYING)
        feed.play_started(playing_payload(NOON, song))
    [server] = kept
    server.sent.clear()
    feed.close()
    feed.close()  # 2 回目に送るのは、消えたままという知らせだけ
    assert types(server.sent)[:2] == ["state.changed", "select.changed"]
    state, selected, _ = server.snapshot()
    assert (state["payload"]["state"], selected["type"], selected["payload"]["music"]) == ("待機", "select.changed", None)
    # 前の監視で選んでいた難易度を、次の監視の曲に付けない
    feed.start()
    feed.play_started(playing_payload(NOON, song))
    assert server.sent[-1]["payload"]["music"]["course"] is None


def test_the_last_result_is_kept_after_watching(database, opened, kept):
    _, payload = record(database)
    pages, _ = opened(database, open_server=Keeping)
    feed = WatchFeed(pages, print)
    feed.start()
    feed.state_changed(ScreenState.RESULT)
    feed.result_recorded(payload)
    feed.close()
    assert types(kept[0].snapshot()) == ["state.changed", "result.recorded", "judge.tick"]


def test_a_new_day_is_told_without_watching(database, opened, kept):
    record(database)
    clock = Clock()
    pages, _ = opened(database, open_server=Keeping, clock=clock)
    [server] = kept
    assert server.sent[-1]["payload"]["daily"]["total"] > 0
    pages.tick()
    clock.now = datetime(2026, 12, 5, 6)
    pages.tick()
    pages.tick()
    assert types(server.sent) == ["judge.tick", "day.rolled", "judge.tick"]
    assert server.sent[-1]["payload"]["daily"]["total"] == 0


def test_keys_are_received_only_while_watching(database, opened, kept, keyboards):  # noqa: F811
    pages, _ = opened(database, open_server=Keeping)
    assert keyboards == []
    feed = WatchFeed(pages, print, keys="DFJK")
    for count in (1, 2):
        feed.start()
        assert (len(keyboards), keyboards[-1].running) == (count, True)
        feed.state_changed(ScreenState.PLAYING)
        keyboards[-1].hit("F")
        feed.close()
        assert not keyboards[-1].running
        keyboards[-1].hit("F")
        assert types(kept[0].sent).count("input.hit") == count


def test_keys_are_not_received_when_the_pages_cannot_be_shown(database, keyboards):  # noqa: F811
    feed = WatchFeed(StreamPages(database, 0, Clock(), print, NoServer), print, keys="DFJK")
    feed.start()
    feed.state_changed(ScreenState.PLAYING)
    feed.close()
    assert keyboards == []


def test_a_file_made_later_is_read(database, opened):
    _, logs = opened(database)
    with client(port_of(logs)) as page:
        assert page.ask("bests.request")["entries"] == []
        assert page.ask("history.request", uid=1, course=3)["entries"] == []
        assert page.ask("recent.request")["entries"] == []
        day = page.ask("day.request")
        assert (day["results"], day["summary"]["plays"]) == ([], 0)
        assert list(database.parent.iterdir()) == []
        song, _ = record(database)
        assert [entry["score"] for entry in page.ask("recent.request")["entries"]] == [RESULT.score]
        assert page.ask("history.request", uid=song.music.uid, course=3)["entries"]
        assert page.ask("day.request")["summary"]["plays"] == 1
    assert not any("記録" in line for line in logs)


def test_a_file_that_is_not_ready_is_read_after_it_is_prepared(database, opened):
    record(database)
    with contextlib.closing(sqlite3.connect(database)) as db, db:
        db.execute("ALTER TABLE play DROP COLUMN auto")  # 前の版の形
    pages, logs = opened(database)
    with client(port_of(logs)) as page:
        for _ in range(2):
            assert page.ask("recent.request")["entries"] == []
        with contextlib.closing(sqlite3.connect(database)) as db:
            assert "auto" not in [row[1] for row in db.execute("PRAGMA table_info(play)")]  # 直さない
        Store(database).close()  # 監視を始めると、今の形になる
        assert len(page.ask("recent.request")["entries"]) == 1
    pages.tick()
    assert sum("準備ができていない" in line for line in logs) == 1


def test_a_broken_file_is_told_once(database, opened):
    database.write_bytes(b"not a database" * 100)
    pages, logs = opened(database)
    with client(port_of(logs)) as page:
        for _ in range(2):
            page.ws.send('{"type": "recent.request"}')
            page.wait_for("error")
    for _ in range(3):
        pages.tick()
    assert sum("要求の処理に失敗" in line for line in logs) == 1


def test_the_pages_can_be_stopped_any_number_of_times_and_started_again(database, opened):
    pages, logs = opened(database)
    port = port_of(logs)
    pages.close()
    pages.close()
    pages.tick()
    assert not pages.running and is_free(port)
    pages, logs = opened(database, port)
    for _ in range(2):
        with client(port) as page:
            assert page.ask("recent.request")["entries"] == []
            pages.start()  # 始まっていれば、何もしない
            pages.close()  # ページを開いたまま止める
        assert is_free(port)
        logs.clear()
        pages.start()
        assert port_of(logs) == port
    pages.close()
    assert is_free(port)


def test_failures_do_not_stop_the_watch_and_are_told_once(database, opened):
    class Failing(NotSending):
        def stop(self):
            raise OSError("止められない")

    class BadKeyboard(FakeKeyboard):
        def stop(self):
            raise OSError("離せない")

    pages, logs = opened(database, open_server=Failing)
    feed_logs = []
    feed = WatchFeed(pages, feed_logs.append, keys="DFJK", open_keyboard=BadKeyboard)
    for _ in range(2):
        feed.start()
        for state in (ScreenState.SELECT, ScreenState.PLAYING):
            feed.state_changed(state)
            feed.tick()
            pages.tick()
        feed.close()
    pages.close()
    assert logs == ["OBS・スマホ向けページへの送信に失敗: ValueError: 送れない", "終了処理の一部に失敗: OSError: 止められない"]
    assert feed_logs == ["終了処理の一部に失敗: OSError: 離せない"]


def test_the_pages_can_be_stopped_while_watching(database, opened):
    record(database)
    pages, logs = opened(database)
    feed = WatchFeed(pages, logs.append)
    feed.start()
    stop = threading.Event()

    def watch():
        while not stop.is_set():
            for state in (ScreenState.SELECT, ScreenState.PLAYING):
                feed.state_changed(state)
                feed.result_recorded(result_payload(RESULT, NOON, None))

    thread = threading.Thread(target=watch)
    thread.start()
    try:
        for _ in range(3):
            pages.close()
            pages.start()
    finally:
        stop.set()
        thread.join(10)
    assert not thread.is_alive()
    feed.close()
    pages.close()
    assert not any("失敗" in line for line in logs)
