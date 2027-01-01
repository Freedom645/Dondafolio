"""watch --stream を、偽の画面・合成画像・本物のサーバとクライアントで確かめる。待つときは必ず上限を付ける。"""
import contextlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest
from websockets.sync.client import connect

from donderfolio.adapters.cli import main
from donderfolio.adapters.livestream import LiveStream, StreamPages, open_stream_server
from donderfolio.adapters.monitor import Failed, Logged, StateChanged
from donderfolio.adapters.recorder import DATABASE
from donderfolio.adapters.settings import STREAM_PORT, InputError, WatchSettings, check_settings
from donderfolio.adapters.store import Store
from donderfolio.adapters.streaming import RequestHandler
from donderfolio.adapters.vision.intro import IntroTitleCutter
from donderfolio.adapters.vision.title import extract_title
from donderfolio.adapters.vision.title_features import average_cells, load_title_features, write_titles
from donderfolio.adapters.watch import watch
from donderfolio.application import watching
from donderfolio.domain.keys import KeyScene
from donderfolio.domain.screen import ScreenState
from donderfolio.infra.server import DEFAULT_PORT
from tests.synthetic import (
    course_select_screen,
    draw_select_song,
    intro_screen,
    playing_screen,
    result_screen,
    song_list_screen,
)
from tests.test_monitor import LIMIT, watched  # noqa: F401
from tests.test_watch import CLOSED, TITLE, FakeDesktop, Source
from tests.test_watch_output import FakeOutput, Stopping, one_play
from tests.test_watch_record import FULL, START, completed, templates  # noqa: F401
from tests.test_watch_songs import DRUM, SONGS, FakeOcr


@pytest.fixture(scope="module")
def screens():
    return {
        "選曲": song_list_screen(), "演奏": playing_screen(), "完成": completed(FULL),
        "曲名": result_screen(FULL, balloon="normal", title="Drum gji"),
    }


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


@pytest.fixture(autouse=True)
def short_interval(monkeypatch):
    monkeypatch.setattr(watching, "CAPTURE_INTERVAL", 0.001)


class Client:
    """配信のページの代わり。"""

    def __init__(self, ws):
        self.ws = ws

    def read(self):
        return json.loads(self.ws.recv(timeout=LIMIT))

    def wait_for(self, type_name, **values):
        """payload に values を持つものが届くまで読む。届いた種別の並びと payload を返す。"""
        types = []
        while True:
            message = self.read()
            types.append(message["type"])
            payload = message["payload"]
            if message["type"] == type_name and all(payload[name] == value for name, value in values.items()):
                return types, payload

    def wait_for_order(self, type_name, **values):
        """wait_for と同じ。並びからは、いつでも割り込む打鍵数とログを除く。"""
        types, payload = self.wait_for(type_name, **values)
        return [name for name in types if name not in ("judge.tick", "log.appended")], payload

    def ask(self, type_name, **payload):
        self.ws.send(json.dumps({"type": type_name, "payload": payload}))
        return self.wait_for(type_name.replace(".request", ".response"))[1]


@contextlib.contextmanager
def client(port):
    with connect(f"ws://127.0.0.1:{port}/v1", open_timeout=LIMIT, close_timeout=LIMIT) as ws:
        yield Client(ws)


def port_of(texts):
    [port] = [int(found.group(1)) for text in texts if (found := re.search(r"ws://127\.0\.0\.1:(\d+)/v1", text))]
    return port


def is_free(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=LIMIT).close()
    except ConnectionRefusedError:
        return True
    return False


def start(run, out, port=0, **files):
    """始めて、始めの `待機` まで待つ。待ち受けているポートを返す。"""
    before = len(run.events)
    assert run.monitor.start(WatchSettings(out, TITLE, record=True, stream_port=port, **files))
    run.wait_for(StateChanged(ScreenState.IDLE))
    return port_of([event.text for event in run.events[before:] if isinstance(event, Logged)])


def log_lines(out):
    text = "".join(path.read_text(encoding="utf-8") for path in (out / "logs").iterdir())
    return text.splitlines()


def test_a_play_reaches_the_page_and_can_be_asked_for(out, tmp_path, screens, templates, watched):  # noqa: F811
    songs = tmp_path / "songs.tsv"
    songs.write_text(SONGS, encoding="utf-8")
    source = Source()
    run = watched(FakeDesktop(source), clock=lambda: START, open_ocr=FakeOcr)
    port = start(run, out, templates=templates, songs=songs)
    with client(port) as page:
        assert page.read()["payload"]["state"] == "待機"
        source.images += [screens["演奏"]] * 2
        types, _ = page.wait_for_order("state.changed", state="プレイ中")
        assert types[-2:] == ["play.started", "state.changed"]
        source.images += [screens["曲名"]] * 5
        _, result = page.wait_for("result.recorded")
        assert result["score"] == FULL.score and result["music"]["title"] == DRUM
        [entry] = page.ask("recent.request")["entries"]
        assert (entry["stamp"], entry["music"]["title"]) == (result["stamp"], DRUM)
        day = page.ask("day.request")
        assert [entry["stamp"] for entry in day["results"]] == [result["stamp"]]
        assert day["summary"]["plays"] == 1
    # 途中からつなぐと、今の状態と曲が最初に届く
    with client(port) as page:
        first, second = page.read(), page.read()
        assert (first["type"], first["payload"]["state"]) == ("state.changed", "プレイ終了")
        assert (second["type"], second["payload"]["music"]["title"]) == ("result.recorded", DRUM)
    run.stop()
    assert run.of(Failed) == []


def test_songs_that_ocr_cannot_read_are_decided_on_every_screen(out, tmp_path, screens, templates, watched, monkeypatch):  # noqa: F811
    songs = tmp_path / "songs.tsv"
    title = "架空の歌"  # 合成した字の幅に合う字数
    songs.write_text(f"title\tcourse\tstar\n架空の笛\t3\t7\n{title}\t3\t\n", encoding="utf-8")
    # 合成した字は線が細く、画面による差が実物より大きいので、2 つの画面の平均で作る
    masks = [extract_title(screens["曲名"]), IntroTitleCutter().cut(intro_screen("Drum gji")).mask]
    made = write_titles({title: average_cells(title, masks)})
    (tmp_path / "titles.json").write_text(made, encoding="utf-8")
    monkeypatch.setattr("donderfolio.adapters.watch.load_title_features", lambda: load_title_features(tmp_path / "titles.json"))
    source = Source()
    listed = draw_select_song(song_list_screen(), "Drum gji", stars=(3, 5, 7, 8))
    run = watched(FakeDesktop(source), clock=lambda: START, open_ocr=lambda: FakeOcr(""))
    port = start(run, out, templates=templates, songs=songs)
    with client(port) as page:
        source.images += [listed] * 6
        _, selected = page.wait_for("select.changed")
        assert selected["music"]["title"] == title
        source.images += [intro_screen("Drum gji")] * 10 + [screens["演奏"]] * 2
        _, playing = page.wait_for("play.started")
        assert playing["music"]["title"] == title
        source.images += [screens["曲名"]] * 5
        _, result = page.wait_for("result.recorded")
        assert result["music"]["title"] == title
    run.stop()
    assert run.of(Failed) == []
    with contextlib.closing(sqlite3.connect(out / DATABASE)) as db:
        assert db.execute("SELECT star1 FROM music WHERE title=?", (title,)).fetchone() == (5,)  # ★も残る
        assert db.execute("SELECT COUNT(*) FROM title_image").fetchone() == (0,)  # 字の形は覚えない


def test_the_selected_song_reaches_the_page_with_its_bests(out, tmp_path, screens, templates, watched):  # noqa: F811
    songs = tmp_path / "songs.tsv"
    songs.write_text(SONGS, encoding="utf-8")
    source = Source()
    course = FULL.course
    stars = (3, 5, 7, 8)
    listed = draw_select_song(song_list_screen(), "Drum gji", stars=stars, ura=course == 4)
    chosen = draw_select_song(course_select_screen((min(course, 3),)), "Drum gji", stars=stars, ura=course == 4, place=min(course, 3))
    run = watched(FakeDesktop(source), clock=lambda: START, open_ocr=FakeOcr)
    port = start(run, out, templates=templates, songs=songs)
    with client(port) as page:
        source.images += [listed] * 6
        _, first = page.wait_for("select.changed")
        assert (first["music"]["title"], first["music"]["course"], first["record"]) == (DRUM, None, None)
        assert [entry["star"] for entry in first["courses"]] == list(stars)
        source.images += [chosen] * 6
        _, second = page.wait_for("select.changed")
        assert (second["music"]["course"], second["music"]["star"]) == (course, stars[min(course, 3)])
        source.images += [screens["演奏"]] * 2 + [screens["曲名"]] * 5
        _, result = page.wait_for("result.recorded")
        uid = result["music"]["uid"]
        assert uid == second["music"]["uid"] and result["music"]["star"] == stars[min(course, 3)]
        assert result["best_after"]["score"] == FULL.score
        [entry] = page.ask("history.request", uid=uid, course=course)["entries"]
        assert entry["score"] == FULL.score
        source.images += [listed] * 6
        _, last = page.wait_for("select.changed")
        assert {e["course"]: e["record"] and e["record"]["score"] for e in last["courses"]}[course] == FULL.score
    run.stop()
    assert run.of(Failed) == []
    # 外へ出すファイルには、曲の番号を入れない
    assert json.loads((out / "result.json").read_text(encoding="utf-8"))["music"]["uid"] is None


def test_notes_are_counted_when_the_result_appears(out, screens, templates, watched):  # noqa: F811
    source = Source()
    run = watched(FakeDesktop(source), clock=lambda: START)
    port = start(run, out, templates=templates)
    total = FULL.good + FULL.ok + FULL.bad + FULL.renda
    with client(port) as page:
        _, first = page.wait_for("judge.tick")
        assert first["daily"]["total"] == 0
        source.images += [screens["演奏"]] * 2 + [screens["完成"]] * 5
        page.wait_for("result.recorded")
        _, counted = page.wait_for("judge.tick")
        assert counted["current"]["total"] == counted["daily"]["total"] == total
    run.stop()
    run = watched(FakeDesktop(Source()), clock=lambda: START)  # 始め直しても戻らない
    with client(start(run, out)) as page:
        assert page.wait_for("judge.tick")[1]["daily"]["total"] == total


def test_the_log_page_gets_the_lines_without_paths_or_details(out, tmp_path, screens, templates, watched):  # noqa: F811
    songs = tmp_path / "songs.tsv"
    songs.write_text(SONGS, encoding="utf-8")
    source = Source()
    run = watched(FakeDesktop(source), clock=lambda: START, open_ocr=lambda: FakeOcr("読めない字"))
    port = start(run, out, templates=templates, songs=songs)
    source.images += [screens["演奏"]] * 2 + [screens["曲名"]] * 5
    with client(port) as page:
        page.wait_for("result.recorded")
    with client(port) as page:
        _, payload = page.wait_for("log.appended")
    texts = [line["text"] for line in payload["lines"]]
    assert texts[0].startswith("監視開始")
    assert any(text.startswith("状態: プレイ中") for text in texts)
    assert any("楽曲名不明" in text for text in texts)
    assert not any("読めない字" in text for text in texts)  # OCR の読みはログのファイルにだけ残す
    assert any("読めない字" in line for line in log_lines(out))
    assert not any(str(out) in text for text in texts)


def test_the_last_result_is_sent_before_stopping(out, screens, watched):  # noqa: F811
    source = Source(*[screens["演奏"]] * 2, *[screens["完成"]] * 2)
    run = watched(FakeDesktop(source))
    port = start(run, out)
    run.wait_for(StateChanged(ScreenState.RESULT))
    with client(port) as page:
        page.wait_for("play.started")
        run.monitor.stop()
        page.wait_for("result.recorded")
        page.wait_for("state.changed", state="待機")
        run.wait_until_stopped()


def test_the_same_port_can_be_used_again(out, watched):  # noqa: F811
    run = watched(FakeDesktop())
    port = start(run, out)
    for _ in range(2):
        with client(port) as page:
            page.read()
            run.stop()  # ページを開いたまま止める
        assert is_free(port)
        assert start(run, out, port) == port
    run.stop()
    assert is_free(port)


def test_the_port_is_freed_after_an_error(out):
    output = FakeOutput()

    def fail(seconds):
        assert not is_free(port_of(output.of("ログ")))
        raise RuntimeError("わざと")

    with pytest.raises(RuntimeError, match="わざと"):
        watch(WatchSettings(out, TITLE, record=True, stream_port=0), FakeDesktop(), fail, lambda: START, output)
    assert is_free(port_of(output.of("ログ")))


@pytest.mark.parametrize("lan", [False, True])
def test_other_computers_are_let_in_only_when_chosen(out, lan):
    asked = []

    class Asked(NoServer):
        def __init__(self, port, lan, *rest):
            asked.append(lan)
            super().__init__(port, lan, *rest)

    watch(WatchSettings(out, TITLE, record=True, stream_port=0, stream_lan=lan), FakeDesktop(), lambda seconds: None,
          lambda: START, FakeOutput(), should_stop=lambda: bool(asked), open_server=Asked)
    assert asked == [lan]


@pytest.mark.parametrize(("lan", "host"), [(False, "127.0.0.1"), (True, "0.0.0.0")])
def test_where_the_server_listens(lan, host):
    assert open_stream_server(0, lan, lambda text: [], list, print).host == host  # まだ始めない


@pytest.mark.skipif("CI" not in os.environ, reason="Windows のファイアウォールの確認が、使っている人の画面に出る")
def test_the_page_opens_at_the_address_for_other_computers():
    logs = []
    server = open_stream_server(0, True, lambda text: [], lambda: [{"type": "x"}], logs.append)
    server.start()
    try:
        url = server.lan_urls()[0]
        assert not url.startswith("http://127.")
        with urllib.request.urlopen(url + "addresses.json", timeout=10) as response:
            assert url in json.load(response)["lan_urls"]
        with connect(url.replace("http:", "ws:") + "v1", origin=url.rstrip("/")) as page:  # ほかの PC のブラウザの代わり
            assert json.loads(page.recv(timeout=10)) == {"type": "x"}
    finally:
        server.stop()
    assert any("LAN に公開しています" in line for line in logs)


def test_a_new_day_is_told_once(out):
    sent, now = [], [datetime(2026, 1, 2, 5, 59, 59)]

    class Keeping(NoServer):
        def broadcast(self, message):
            sent.append(message["type"])

    waits = []

    def wait(seconds):
        waits.append(seconds)
        now[0] = datetime(2026, 1, 2, 6)

    watch(WatchSettings(out, TITLE, record=True, stream_port=0), FakeDesktop(), wait, lambda: now[0], FakeOutput(),
          should_stop=lambda: len(waits) >= 3, open_server=Keeping)
    assert [name for name in sent if name != "log.appended"] == ["judge.tick", "state.changed", "day.rolled", "judge.tick"]


# ---- 配信の失敗 ----

class NoServer:
    """何もしないサーバ。"""

    def __init__(self, port, lan, on_message, snapshot, log, draw_shot, draw_merged):
        self.stopped = 0

    def start(self):
        pass

    def stop(self):
        self.stopped += 1

    def broadcast(self, message):
        pass


class FakeKeyboard:
    """keyinput.RawKeyboard の代わり。"""

    made: list["FakeKeyboard"] = []

    def __init__(self, vkeys, on_key):
        self.vkeys, self.on_key, self.running = set(vkeys), on_key, False
        self.made.append(self)

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def hit(self, key):
        for pressed in (True, True, False):  # 押したままの繰り返しは 1 打
            self.on_key(ord(key), pressed)


@pytest.fixture
def keyboards(monkeypatch):
    monkeypatch.setattr(FakeKeyboard, "made", [])
    monkeypatch.setattr("donderfolio.infra.keyinput.RawKeyboard", FakeKeyboard)
    return FakeKeyboard.made


def watched_hits(out, keys):
    """選曲画面、演奏中、演奏の後の順に F を叩いたときに、送った打鍵。"""
    sent, output = [], FakeOutput()
    Store(out / DATABASE).close()

    class Keeping(NoServer):
        def broadcast(self, message):
            sent.append(message)

    stream = LiveStream(out / DATABASE, 0, lambda: START, output.log, Keeping, keys=keys)
    stream.start()
    for state in (ScreenState.SELECT, ScreenState.PLAYING, ScreenState.RESULT):
        stream.state_changed(state)
        for keyboard in FakeKeyboard.made:
            keyboard.hit("F")
    stream.close()
    return [m["payload"]["side"] for m in sent if m["type"] == "input.hit"], output.of("ログ")


def test_only_the_hits_while_playing_are_sent(out, keyboards):
    out.mkdir()
    assert watched_hits(out, "DFJK") == (["dl"], [])
    assert (keyboards[0].vkeys, keyboards[0].running) == ({ord(c) for c in "DFJK"}, False)


def test_the_keyboard_is_not_touched_unless_chosen(out, keyboards):
    out.mkdir()
    assert watched_hits(out, None) == ([], [])
    assert keyboards == []


def test_a_keyboard_that_cannot_start_does_not_stop_the_pages(out, keyboards, monkeypatch):
    def fail(self):
        self.running = True
        raise OSError("わざと")

    monkeypatch.setattr(FakeKeyboard, "start", fail)
    out.mkdir()
    sides, logs = watched_hits(out, "DFJK")
    assert logs == ["入力表示を使えません（監視は続けます）: わざと"]
    assert keyboards[0].running is False


def test_watching_passes_the_chosen_keys(out, keyboards):
    watch(WatchSettings(out, TITLE, record=True, stream_port=0, stream_keys="XCNM"), FakeDesktop(), lambda seconds: None,
          lambda: START, FakeOutput(), should_stop=lambda: True, open_server=NoServer)
    assert (keyboards[0].vkeys, keyboards[0].running) == ({ord(c) for c in "XCNM"}, False)
    assert any("入力表示: オン" in line for line in log_lines(out))


class Unsure(Source):
    """前面かを調べると、思いがけない例外が出る。"""

    def is_foreground(self):
        raise RuntimeError("わざと")


class Breaking(Source):
    """画像を出し終わると、取り込みに失敗する。"""

    def latest(self):
        if not self.images:
            raise OSError("取り込めない")
        return super().latest()


class ManyWindows(FakeDesktop):
    """found の後は、同じ名前のウィンドウが 2 つ以上ある。"""

    def find(self):
        if source := super().find():
            return source
        raise OSError("2 個あるため、対象を特定できません")


def hits_while_watching(out, scene, source=None, desktop=None, steps=3, before=lambda step: None):
    """画面を 1 回見るたびに、割り当てていない A と、割り当てた F を 1 打ずつ叩く。何回目の F を送ったかと、出力を返す。"""
    count, hits, output = [0], [], FakeOutput()

    class Keeping(NoServer):
        def broadcast(self, message):
            if message["type"] == "input.hit":
                hits.append(count[0])

    def wait(seconds):
        count[0] += 1
        before(count[0])
        for key in "AF":
            FakeKeyboard.made[-1].hit(key)

    watch(WatchSettings(out, TITLE, record=True, stream_port=0, stream_keys="DFJK", stream_keys_when=scene),
          desktop or FakeDesktop(*([source] if source else [])), wait, lambda: START, output,
          should_stop=lambda: count[0] >= steps, open_server=Keeping)
    assert count[0] == steps  # 監視は続いた
    return hits, output


PLAYING, FRONT, ALWAYS = KeyScene


@pytest.mark.parametrize(("scene", "screen", "front", "expected"), [
    (PLAYING, "演奏", True, [2, 3]), (PLAYING, "選曲", True, []), (PLAYING, "演奏", False, [2, 3]), (PLAYING, None, True, []),
    (FRONT, "演奏", True, [1, 2, 3]), (FRONT, "選曲", True, [1, 2, 3]), (FRONT, "演奏", False, []),
    (FRONT, "選曲", False, []), (FRONT, None, True, []),
    (ALWAYS, "演奏", True, [1, 2, 3]), (ALWAYS, "選曲", True, [1, 2, 3]), (ALWAYS, "選曲", False, [1, 2, 3]),
    (ALWAYS, None, True, [1, 2, 3]),
])
def test_hits_are_sent_only_in_the_chosen_scene(out, screens, keyboards, scene, screen, front, expected):
    source = None
    if screen:
        source = Source(*[screens[screen]] * 3)
        source.front = front
    assert hits_while_watching(out, scene, source)[0] == expected  # 演奏中と分かるのは 2 枚目から


def test_the_first_hit_after_leaving_the_game_is_not_sent(out, screens, keyboards):
    source = Source(*[screens["選曲"]] * 4)

    def switch(step):  # 画面を見た後、叩く直前に切り替える
        source.front = step not in (2, 3)

    assert hits_while_watching(out, FRONT, source, steps=4, before=switch)[0] == [1, 4]


def test_a_failing_check_of_the_front_window_only_stops_the_hits(out, screens, keyboards):
    hits, output = hits_while_watching(out, FRONT, Unsure(*[screens["演奏"]] * 3))
    assert hits == []
    assert ScreenState.PLAYING in output.of("状態")
    assert not any("わざと" in line for line in log_lines(out))


@pytest.mark.parametrize(("scene", "expected"), [(PLAYING, []), (FRONT, ["dl"]), (ALWAYS, ["dl"] * 2)])
def test_the_scene_also_works_on_the_pages_of_the_app(out, screens, keyboards, scene, expected):
    """アプリでは、監視とは別に動いているページにつなぐ。"""
    hits, waits, source = [], [], Source(*[screens["選曲"]] * 2)

    class Keeping(NoServer):
        def broadcast(self, message):
            if message["type"] == "input.hit":
                hits.append(message["payload"]["side"])

    def wait(seconds):
        waits.append(seconds)
        source.front = len(waits) == 1
        keyboards[0].hit("F")

    out.mkdir()
    Store(out / DATABASE).close()
    pages = StreamPages(out / DATABASE, 0, lambda: START, print, Keeping)
    pages.start()
    try:
        watch(WatchSettings(out, TITLE, record=True, stream_port=0, stream_keys="DFJK", stream_keys_when=scene),
              FakeDesktop(source), wait, lambda: START, FakeOutput(), should_stop=lambda: len(waits) >= 2,
              connect_pages=lambda: pages)
    finally:
        pages.close()
    assert hits == expected


def test_a_closed_window_is_not_in_front(out, screens, keyboards):
    assert hits_while_watching(out, FRONT, Source(screens["選曲"], CLOSED))[0] == [1]


def test_nothing_is_sent_when_the_window_cannot_be_decided(out, screens, keyboards):
    # 2 回目は取り込みに失敗しただけで、前面のまま。3 回目からは、探し直しても 1 つに決まらない
    desktop = ManyWindows(Breaking(screens["選曲"]))
    assert hits_while_watching(out, FRONT, desktop=desktop, steps=4)[0] == [1, 2]


class NeverReady(NoServer):
    def start(self):
        raise RuntimeError("WebSocket サーバの起動が終わりません")


class NotSending(NoServer):
    def broadcast(self, message):
        raise ValueError("送れない")


def recorded_with(out, screens, templates, port=0, open_server=open_stream_server):  # noqa: F811
    """1 回のプレイを最後まで見せる。記録が残ったことを確かめ、出たログを返す。"""
    run = Stopping(out, one_play(screens), templates=templates, stream_port=port)
    watch(run.settings, FakeDesktop(run.source), run._wait, run._clock, run.output, FakeOcr,
          lambda: len(run.states) >= run.steps, open_server)
    assert list(run.answers().values()) == [FULL]
    assert run.query("SELECT score FROM play") == [(FULL.score,)]
    assert run.state() == "待機"
    texts = run.output.of("ログ")
    for text in texts:
        assert sum(line.endswith(text) for line in log_lines(out)) == 1
    return texts


def test_a_used_port_does_not_stop_recording(out, screens, templates):  # noqa: F811
    with socket.create_server(("127.0.0.1", 0)) as used:
        port = used.getsockname()[1]
        assert recorded_with(out, screens, templates, port) == [
            f"OBS・スマホ向けページを使えません（監視は続けます）: ポート {port} は使用中です"]


def test_missing_websockets_does_not_stop_recording(out, screens, templates, monkeypatch):  # noqa: F811
    monkeypatch.setitem(sys.modules, "websockets", None)
    [text] = recorded_with(out, screens, templates)
    assert 'pip install -e ".[stream]"' in text


@pytest.mark.parametrize(("server", "reason"), [(NeverReady, "起動が終わりません"), (NotSending, "送れない")])
def test_a_failing_server_does_not_stop_recording(out, screens, templates, server, reason):  # noqa: F811
    made = []

    def open_server(*args):
        made.append(server(*args))
        return made[-1]

    [text] = recorded_with(out, screens, templates, open_server=open_server)
    assert reason in text
    assert [item.stopped for item in made] == [1]


def test_logs_from_the_server_are_written_by_the_watching_thread(out, monkeypatch):
    def broken(self, message):
        raise sqlite3.OperationalError(f"わざと {threading.current_thread().name}")

    monkeypatch.setattr(RequestHandler, "__call__", broken)
    threads = []

    class Output(FakeOutput):
        def log(self, text):
            super().log(text)
            threads.append(threading.current_thread())

    output, stop, asked = Output(), threading.Event(), []

    def wait(seconds):
        if not asked:  # 答えが返った後はもう待たないので、片付けのときに残りが書かれる
            with client(port_of(output.of("ログ"))) as page:
                page.ws.send(json.dumps({"type": "recent.request"}))
                asked.append(page.wait_for("error"))
        stop.set()

    watch(WatchSettings(out, TITLE, record=True, stream_port=0), FakeDesktop(), wait, lambda: START, output,
          should_stop=stop.is_set)
    [failure] = [text for text in output.of("ログ") if "わざと" in text]
    assert "donderfolio-stream" in failure  # 失敗したのはサーバのスレッド
    assert set(threads) == {threading.current_thread()}
    assert sum("わざと" in line for line in log_lines(out)) == 1


# ---- 引数 ----

def test_the_command_streams_only_while_it_runs(out, capsys):
    ports = []

    def wait(seconds):
        ports.append(port_of(capsys.readouterr().err.splitlines()))
        with client(ports[0]) as page:
            assert page.read()["type"] == "state.changed"
        raise KeyboardInterrupt

    assert main(["watch", str(out), "--window", TITLE, "--record", "--stream", "0"], FakeDesktop(), wait) == 0
    assert is_free(ports[0])


def test_the_port_can_be_omitted(out, monkeypatch):
    seen = []
    monkeypatch.setattr("donderfolio.adapters.cli.watch", lambda settings, *rest: seen.append(settings.stream_port))
    command = ["watch", str(out), "--window", TITLE, "--record"]
    for options in ([], ["--stream"], ["--stream", "65535"]):
        assert main([*command, *options], FakeDesktop()) == 0
    assert seen == [None, STREAM_PORT, 65535]
    assert STREAM_PORT == DEFAULT_PORT


@pytest.mark.parametrize("port", ["-1", "65536", "abc", "1.5"])
def test_an_impossible_port_is_refused(out, capsys, port):
    with pytest.raises(SystemExit) as stopped:
        main(["watch", str(out), "--window", TITLE, "--record", f"--stream={port}"], FakeDesktop())
    assert stopped.value.code == 2
    assert "0〜65535" in capsys.readouterr().err


def test_streaming_needs_recording(out, capsys):
    assert main(["watch", str(out), "--window", TITLE, "--stream"], FakeDesktop()) == 2
    assert capsys.readouterr().err == "--stream は --record と一緒に指定してください\n"
    assert not out.exists()
    with pytest.raises(InputError):
        check_settings(WatchSettings(out, TITLE, stream_port=0))


def test_nothing_is_opened_or_loaded_without_the_option(out):
    def refuse(*args):
        raise AssertionError("サーバを作った")

    waits = []
    watch(WatchSettings(out, TITLE, record=True), FakeDesktop(), waits.append, lambda: START, FakeOutput(),
          should_stop=lambda: bool(waits), open_server=refuse)

    code = """
import sys
from datetime import datetime
from pathlib import Path
from donderfolio.adapters.cli import main

class Desktop:
    def finder(self, title):
        return self
    def find(self):
        return None

def wait(seconds):
    raise KeyboardInterrupt

assert main(["watch", sys.argv[1], "--window", "x", "--record"], Desktop(), wait) == 0
sys.exit(any(name.startswith(("donderfolio.infra", "websockets")) for name in sys.modules))
"""
    source = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(source), "PYTHONIOENCODING": "utf-8"}
    assert subprocess.run([sys.executable, "-c", code, str(out)], env=env, timeout=LIMIT).returncode == 0
