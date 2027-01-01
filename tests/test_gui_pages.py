"""アプリを開いている間の表示ページ。いつサーバを始め、いつ止めるか。待つときは必ず上限を付ける。"""
import errno
import os
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.presenter import CLOSING, Presenter
from donderfolio.adapters.livestream import open_stream_server
from donderfolio.adapters.monitor import Monitor
from donderfolio.adapters.pages import THREAD_NAME, PageKeeper
from donderfolio.adapters.settings import STREAM_PORT
from donderfolio.adapters.update_install import InstallCancelled, InstallFailed, ReadyToClose
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_gui import LIMIT, FakeInstaller, FakeUpdates, FakeWindow, monitoring  # noqa: F401
from tests.test_gui_updates import NEW
from tests.test_watch import TITLE, FakeDesktop, Source
from tests.test_watch_record import FULL, START, templates  # noqa: F401
from tests.test_watch_songs import DRUM, SONGS, FakeOcr
from tests.test_watch_stream import client, is_free, port_of

STARTED = ["作る", "始める"]


class App:
    """偽のサーバと、本物の PageKeeper と Monitor で開いた GUI。"""

    def __init__(self, form, open_server=None, desktop=None, ocr=FakeOcr):
        self.calls = []  # サーバに起きたこと
        self.lans = []
        self.sent = []
        self.failures = []  # 始めるたびに 1 つ取り出し、例外なら投げる
        self.may_start, self.may_stop = threading.Event(), threading.Event()
        self.may_start.set()
        self.may_stop.set()
        self.form = form
        self.window, self.installer = FakeWindow(), FakeInstaller()
        self.installer.hand_over = self._hand_over
        self.keeper = PageKeeper(lambda: START, open_server or self._open)
        self.monitor = Monitor(desktop or FakeDesktop(), lambda: START, ocr, self.keeper.connect)
        Presenter(
            self.window, self.monitor, SimpleNamespace(can_share=lambda: False), lambda: START,
            SimpleNamespace(save=lambda form: None), FakeUpdates(), self.installer, pages=self.keeper).open(form)
        self.actions = self.window.actions

    def _hand_over(self):
        self.calls.append("入れ替え")
        return self.installer.accepts

    def _open(self, port, lan, on_message, snapshot, log, draw_shot, draw_merged):
        app = self
        assert port == STREAM_PORT
        self.calls.append("作る")
        self.lans.append(lan)

        class Server:
            def start(self):
                app.calls.append("始める")
                assert app.may_start.wait(LIMIT)
                if app.failures and (error := app.failures.pop(0)):
                    raise error

            def stop(self):
                assert app.may_stop.wait(LIMIT)
                app.calls.append("止める")

            def broadcast(self, message):
                app.sent.append(message)

        return Server()

    def wait_until_shown(self):
        self.window.wait_until(lambda: self.window.controls.stream)

    def change(self, **values):
        """設定を変えて保存し、頼んだことが終わるまで待つ。"""
        self.form = replace(self.form, **values)
        self.actions.apply_settings(self.form)
        self.window.wait_until(self.keeper._settled)
        self.window.tick()

    def watch_once(self):
        self.actions.start()
        self.window.wait_for("監視中")
        self.actions.stop()
        self.window.wait_for("停止中")

    def close(self):
        self.actions.close()
        self.window.wait_until(lambda: self.window.closed)


@pytest.fixture
def make(monitoring):  # noqa: F811
    """App を作る関数。終わりに、サーバのスレッドが残らないことを確かめる。"""
    made = []

    def make_app(*arguments, **options):
        made.append(App(*arguments, **options))
        return made[-1]

    yield make_app
    for app in made:
        app.may_start.set()
        app.may_stop.set()
        app.monitor.stop()
        app.keeper.close()
    for thread in threading.enumerate():
        if thread.name == THREAD_NAME:
            thread.join(LIMIT)
            assert not thread.is_alive()


@pytest.fixture
def form(tmp_path):
    return Form(str(tmp_path / "out"), TITLE, stream=True)


def types(messages):
    return [message["type"] for message in messages]


def test_the_server_runs_from_opening_to_closing(make, form):
    app = make(form)
    app.wait_until_shown()
    assert app.calls == STARTED and app.window.status == "停止中"
    for _ in range(2):
        app.sent.clear()
        app.watch_once()
        states = [message["payload"]["state"] for message in app.sent if message["type"] == "state.changed"]
        assert states == ["待機"] or states == []  # 前から `待機` なら送らない
        assert "log.appended" in types(app.sent)
        assert app.calls == STARTED and app.window.controls.stream
    app.close()
    assert app.calls == [*STARTED, "止める"]


def test_the_window_closes_after_the_server(make, form):
    app = make(form)
    app.wait_until_shown()
    app.actions.start()
    app.window.wait_for("監視中")
    app.may_stop.clear()
    app.actions.close()
    app.window.wait_until(lambda: app.monitor.status == "停止中")
    for _ in range(3):  # 待つ作りなら戻らない
        app.window.tick()
        assert (app.window.closed, app.window.status, app.window.controls.stream) == (0, CLOSING, False)
    app.may_stop.set()
    app.window.wait_until(lambda: app.window.closed)
    assert app.calls == [*STARTED, "止める"] and app.keeper.stopped


def test_only_the_settings_of_the_pages_restart_the_server(make, form, tmp_path):
    app = make(form)
    app.wait_until_shown()
    app.change()
    app.change(save_images=False, title="別の窓", import_bests=False, stream_keys=True, key_layout="XCNM")
    assert app.calls == STARTED  # つながっているページを切らない
    again = ["止める", *STARTED]
    expected = list(STARTED)
    for values, added in [
        ({"stream_lan": True}, again), ({"folder": str(tmp_path / "other")}, again), ({"stream_lan": False}, again),
        ({"stream": False, "stream_keys": False}, ["止める"]), ({"save_images": True}, []), ({"stream": True}, STARTED),
    ]:
        app.change(**values)
        expected += added
        assert app.calls == expected, values
        assert app.window.controls.stream is app.form.stream
    assert app.lans == [False, True, True, False, False]
    app.close()
    assert app.calls == [*expected, "止める"]


def test_showing_the_result_images_takes_effect_when_saved(make, form):
    app = make(form)
    app.wait_until_shown()
    expected = list(STARTED)
    for values in ({"stream_shots": True}, {"stream_hide_name": False}, {"stream_shots": False}):
        app.change(**values)
        expected += ["止める", *STARTED]
        assert app.calls == expected, values


def test_a_server_that_cannot_start_is_tried_again_by_watching(make, form):
    app = make(form)
    app.wait_until_shown()
    app.failures = [OSError(errno.EADDRINUSE, "わざと")] * 2
    app.calls.clear()
    app.change(stream_lan=True)

    def reasons():
        return sum(f"ポート {STREAM_PORT} は使用中です" in line for line in app.window.log)

    for _ in range(3):
        app.window.tick()
    assert reasons() == 1 and not app.window.controls.stream
    app.actions.reload_records()  # ほかのタブは使える
    app.change(save_images=False)
    assert app.calls == ["止める", *STARTED, "止める"]  # 監視を始めるまでは、試さない

    app.watch_once()  # まだ使用中でも、監視はできる
    assert reasons() == 2 and not app.window.controls.stream
    app.actions.start()
    app.window.wait_for("監視中")
    app.wait_until_shown()
    assert reasons() == 2
    app.window.wait_until(lambda: "log.appended" in types(app.sent))  # 始められた監視から、つながる
    assert app.calls == ["止める", *STARTED, "止める", *STARTED, "止める", *STARTED]


def test_nothing_waits_for_a_slow_server(make, form):
    app = make(replace(form, stream=False))
    app.may_start.clear()
    app.actions.apply_settings(form)  # 待つ作りなら戻らない
    app.actions.start()
    for _ in range(3):
        app.window.tick()
        assert app.window.status == "開始中" and not app.window.controls.stream
    app.may_start.set()
    app.window.wait_for("監視中")
    app.wait_until_shown()
    assert app.calls == STARTED  # 始めている途中なら、もう一度始めない
    app.window.wait_until(lambda: "log.appended" in types(app.sent))


def test_the_files_are_replaced_after_the_server(make, form):
    app = make(form)
    app.wait_until_shown()
    app.actions.install_update(NEW)
    app.window.tick()
    assert app.window.controls.stream  # ダウンロードの間は、まだ見られる
    app.may_stop.clear()
    app.installer.events = [ReadyToClose()]
    for _ in range(3):
        app.window.tick()
        assert app.calls == STARTED and app.window.closed == 0
    app.may_stop.set()
    app.window.wait_until(lambda: app.window.closed)
    assert app.calls == [*STARTED, "止める", "入れ替え"]


@pytest.mark.parametrize("event", [InstallCancelled(), InstallFailed("わざと")])
def test_the_server_comes_back_when_the_files_are_not_replaced(make, form, event):
    app = make(form)
    app.wait_until_shown()
    app.installer.accepts = False
    app.actions.install_update(NEW)
    app.installer.events = [ReadyToClose()]
    app.window.wait_until(lambda: "入れ替え" in app.calls)
    app.installer.events = [event]
    app.window.tick()
    app.wait_until_shown()
    assert app.calls == [*STARTED, "止める", "入れ替え", *STARTED] and app.window.closed == 0


def test_closing_during_an_update_does_not_replace_the_files(make, form):
    app = make(form)
    app.wait_until_shown()
    app.actions.install_update(NEW)
    app.may_stop.clear()
    app.installer.events = [ReadyToClose()]
    app.window.tick()
    app.actions.close()
    app.may_stop.set()
    app.window.wait_until(lambda: app.window.closed)
    assert app.calls == [*STARTED, "止める"] and "cancel" in app.installer.done


def test_records_and_new_titles_are_shown_after_watching(make, form, tmp_path, templates):  # noqa: F811
    songs = tmp_path / "songs.tsv"
    songs.write_text(SONGS, encoding="utf-8")
    result = result_screen(FULL, balloon="normal", title="Drum gji")
    source = Source(*[playing_screen()] * 2, *[result] * 5, *[song_list_screen()] * 2)
    app = make(
        replace(form, songs=str(songs), templates=str(templates)), desktop=FakeDesktop(source),
        open_server=lambda port, *rest: open_stream_server(0, *rest), ocr=lambda: FakeOcr("読めない字"))
    app.wait_until_shown()
    port = port_of(app.window.log)
    app.actions.start()
    app.window.wait_until(lambda: app.window.states[-1] == "選曲画面")
    app.actions.stop()
    app.window.wait_for("停止中")
    with client(port) as page:
        assert page.wait_for("result.recorded")[1]["music"]["title"] is None
        assert page.ask("bests.request", played="played")["entries"] == []
        assert page.ask("day.request")["summary"]["plays"] == 1

    app.actions.select_play(0)
    app.actions.open_naming()
    app.actions.name_play(DRUM)
    app.window.wait_until(lambda: app.window.naming is None)
    with client(port) as page:
        _, shown = page.wait_for("result.recorded")
        assert shown["music"]["title"] == DRUM and shown["best_after"]["score"] == FULL.score
        assert [entry["music"]["title"] for entry in page.ask("recent.request")["entries"]] == [DRUM]
        assert [entry["score"] for entry in page.ask("bests.request", played="played")["entries"]] == [FULL.score]
        app.close()  # ページを開いたまま閉じる
    assert is_free(port)


def test_nothing_is_loaded_when_the_pages_are_not_used(tmp_path):
    code = """
import sys, time
from datetime import datetime
from pathlib import Path
from donderfolio.adapters.cli import main
from donderfolio.adapters.gui.preferences import Form, Preferences

class Desktop:
    def finder(self, title):
        return self
    def find(self):
        return None
    def can_share(self):
        return False

class Window:
    status = None
    def __getattr__(self, name):
        return lambda *arguments: None
    def connect(self, actions):
        self.actions = actions
    def show_status(self, text, color):
        self.status = text
    def call_later(self, milliseconds, callback):
        self.later = callback
    def wait_for(self, status):
        deadline = time.monotonic() + 20
        while self.status != status:
            assert time.monotonic() < deadline
            self.later()
            time.sleep(0.002)
    def run(self):
        self.actions.start()
        self.wait_for("監視中")
        self.actions.stop()
        self.wait_for("停止中")
        self.actions.close()

def refuse(*arguments):
    raise OSError("使わない")

folder = Path(sys.argv[1])
preferences = Preferences(folder / "settings.json", Form(str(folder / "out"), updates_asked=True))
assert main(["gui"], Desktop(), open_ocr=refuse, open_window=Window, open_preferences=lambda: preferences,
            open_server=refuse) == 0
sys.exit(any(name.startswith(("donderfolio.infra", "websockets")) for name in sys.modules))
"""
    source = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(source), "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path)], env=env, timeout=LIMIT * 2, capture_output=True)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
