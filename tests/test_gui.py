"""GUI の動きを、偽のウィンドウと偽の画面で確かめる。監視のスレッドは実際に動かし、待つときは必ず上限を付ける。"""
import gc
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from dondafolio.adapters.cli import main
from dondafolio.adapters.gui import presenter as gui
from dondafolio.adapters.gui.presenter import CLOSING, Controls, Form, Presenter, SongChoice
from dondafolio.adapters.gui.records import BEST_COLUMNS, PLAY_COLUMNS, Records
from dondafolio.adapters.monitor import (
    THREAD_NAME,
    Failed,
    Logged,
    Monitor,
    MonitorStatus,
    PlayStarted,
    StatusChanged,
)
from dondafolio.adapters.settings import WatchSettings
from dondafolio.adapters.songs import BUNDLED_SONGS
from dondafolio.adapters.watch import open_windows_ocr
from dondafolio.application import watching
from tests.synthetic import playing_screen, song_list_screen
from tests.test_watch import TITLE, FakeDesktop, Source
from tests.test_watch_record import FULL, completed

LIMIT = 30  # 待つ上限（秒）。ふつうはすぐに終わる
NOW = datetime(2026, 1, 2, 3, 4, 5)
STAMP = "2026-01-02 03:04:05 "
ALL_OFF = Controls(False, False, False, False, False)


class FakeWindow:
    """tkinter の代わり。tick で、頼まれた後の呼び出しを 1 回行う。"""

    def __init__(self, on_run=lambda window: None):
        self.on_run = on_run
        self.log = []
        self.titles = []
        self.states = []
        self.status = self.controls = self.later = None
        self.closed = 0
        self.reads = 0  # 一覧を出した回数

    def connect(self, actions):
        self.actions = actions

    def form(self):
        return self.values

    def show_form(self, form):
        self.values = form

    def show_controls(self, controls):
        self.controls = controls

    def show_status(self, text):
        self.status = text

    def show_state(self, text):
        self.states.append(text)

    def show_titles(self, titles):
        self.titles = titles

    def update_log(self, removed, added):
        assert 0 <= removed <= len(self.log)
        self.log = [*self.log[removed:], *added]

    def show_records(self, records, best_note, play_note):
        self.reads += 1
        self.records, self.notes = records, (best_note, play_note)

    def call_later(self, milliseconds, callback):
        assert milliseconds > 0 and self.later is None and not self.closed
        self.later = callback

    def run(self):
        self.on_run(self)

    def close(self):
        self.closed += 1

    def tick(self):
        callback, self.later = self.later, None
        callback()

    def wait_until(self, done):
        deadline = time.monotonic() + LIMIT
        while not done():
            assert time.monotonic() < deadline, (self.status, self.log)
            self.tick()
            time.sleep(0.002)

    def wait_for(self, status):
        self.wait_until(lambda: self.status == status)


class FakeMonitor:
    """監視を始めず、テストが入れた知らせを渡す。"""

    def __init__(self):
        self.events = []
        self.started = []
        self.stopped = 0

    def start(self, settings):
        self.started.append(settings)
        return True

    def stop(self):
        self.stopped += 1

    def take_events(self):
        events, self.events = self.events, []
        return events


@pytest.fixture(autouse=True)
def monitoring(monkeypatch):
    """監視を速くし、終わりに監視のスレッドが残らないことを確かめる。"""
    monkeypatch.setattr(watching, "CAPTURE_INTERVAL", 0.001)
    made = []

    def make(desktop, open_ocr=open_windows_ocr):
        made.append(Monitor(desktop, open_ocr=open_ocr))
        return made[-1]

    yield make
    for monitor in made:
        monitor.stop()
    threads = [thread for thread in threading.enumerate() if thread.name == THREAD_NAME]
    for thread in threads:
        thread.join(LIMIT)
    assert not any(thread.is_alive() for thread in threads)


def opened(monitor, form, titles=list):
    window = FakeWindow()
    Presenter(window, monitor, titles, lambda: NOW).open(form)
    return window


def test_start_and_stop(tmp_path, monitoring):
    source = Source(*[song_list_screen()] * 2, *[playing_screen()] * 2)
    window = opened(monitoring(FakeDesktop(source)), Form(str(tmp_path), TITLE))
    assert (window.status, window.states) == ("停止中", ["待機"])
    window.actions.start()
    window.wait_until(lambda: window.states[-1] == "プレイ中")
    assert window.status == "監視中"
    window.actions.stop()
    window.wait_for("停止中")
    assert window.states == ["待機", "待機", "選曲画面", "プレイ中", "待機"]
    assert window.log == [f"{STAMP}状態: {state}" for state in window.states[1:]]
    assert (tmp_path / "state.txt").read_text(encoding="utf-8") == "待機"
    assert window.closed == 0


def test_a_result_is_logged_in_one_line(tmp_path, monitoring):
    images = [*[playing_screen()] * 2, *[completed(FULL)] * 5, *[song_list_screen()] * 2]
    window = opened(monitoring(FakeDesktop(Source(*images))), Form(str(tmp_path), TITLE, record=True))
    window.actions.start()
    window.wait_until(lambda: window.states[-1] == "選曲画面")
    window.actions.stop()
    window.wait_for("停止中")
    [line] = [line for line in window.log if "スコア " in line]
    [shot] = (tmp_path / "shots").iterdir()
    assert line.startswith(f"{STAMP}{shot.stem}  スコア 不明  ")
    assert any("認識用データなし" in line for line in window.log)  # 監視のログ


@pytest.mark.parametrize(("status", "start", "stop"), [
    ("停止中", True, False), ("開始中", False, True), ("監視中", False, True), ("停止処理中", False, False)])
def test_what_can_be_pressed(status, start, stop):
    monitor = FakeMonitor()
    window = opened(monitor, Form("live", TITLE))
    monitor.events = [StatusChanged(MonitorStatus(status))]
    window.tick()
    assert window.status == status
    for record, choice in [(False, SongChoice.FILE), (True, SongChoice.BUNDLED), (True, SongChoice.FILE)]:
        window.values = Form("live", TITLE, record, song_choice=choice)
        window.actions.form_changed()
        assert window.controls == Controls(
            start, stop, start, start and record, start and record and choice == SongChoice.FILE)


@pytest.mark.parametrize(("form", "missing"), [
    (Form(), "保存先フォルダ、ウィンドウタイトル"),
    (Form(title=TITLE), "保存先フォルダ"),
    (Form("live"), "ウィンドウタイトル"),
    (Form("live", " "), "ウィンドウタイトル"),
    (Form("live", TITLE, True, song_choice=SongChoice.FILE), "楽曲リストのファイル"),
])
def test_missing_values_are_told(form, missing):
    monitor = FakeMonitor()
    window = opened(monitor, form)
    window.actions.start()
    assert monitor.started == []
    assert window.log == [f"{STAMP}監視を開始できません。未設定: {missing}"]
    assert window.controls.start


@pytest.mark.parametrize(("form", "settings"), [
    (Form("live", f" {TITLE}", False, "a.npz", SongChoice.FILE, "a.tsv"), WatchSettings(Path("live"), f" {TITLE}")),
    (Form("live", TITLE, True), WatchSettings(Path("live"), TITLE, True)),
    (Form("live", TITLE, True, "a.npz", SongChoice.BUNDLED, "a.tsv"),
     WatchSettings(Path("live"), TITLE, True, Path("a.npz"), BUNDLED_SONGS)),
    (Form("live", TITLE, True, "", SongChoice.FILE, "a.tsv"),
     WatchSettings(Path("live"), TITLE, True, None, Path("a.tsv"))),
])
def test_values_become_settings(form, settings):
    monitor = FakeMonitor()
    opened(monitor, form).actions.start()
    assert monitor.started == [settings]


def test_broken_templates_are_explained_and_can_be_fixed(tmp_path, monitoring):
    broken = tmp_path / "broken.npz"
    broken.write_text("x", encoding="utf-8")
    out = tmp_path / "out"
    window = opened(monitoring(FakeDesktop()), Form(str(out), TITLE, True, str(broken)))
    window.actions.start()
    window.wait_until(lambda: window.log)
    window.wait_for("停止中")
    assert window.log[0].startswith(f"{STAMP}監視を開始できません: 使用できない認識用データです")
    assert window.controls.start and window.controls.record_settings
    window.values = Form(str(out), TITLE, True)
    window.actions.start()
    window.wait_for("監視中")


def test_closing_waits_for_the_end(tmp_path, monitoring):
    entered, release = threading.Event(), threading.Event()

    class Slow(FakeDesktop):
        def find(self):
            entered.set()
            assert release.wait(LIMIT)

    window = opened(monitoring(Slow()), Form(str(tmp_path), TITLE))
    try:
        window.actions.start()
        assert entered.wait(LIMIT)
        for _ in range(3):  # 監視のスレッドはまだ進めないので、待つ作りなら戻らない
            window.actions.close()
            window.tick()
            assert (window.closed, window.status, window.controls) == (0, CLOSING, ALL_OFF)
        window.actions.start()
        assert window.status == CLOSING
    finally:
        release.set()
    window.wait_until(lambda: window.closed)
    assert (tmp_path / "state.txt").read_text(encoding="utf-8") == "待機"
    assert window.later is None  # 閉じたウィンドウに、次の呼び出しを頼まない
    window.actions.close()
    assert window.closed == 1


def test_closing_after_pressing_stop():
    monitor = FakeMonitor()
    window = opened(monitor, Form("live", TITLE))
    monitor.events = [StatusChanged(MonitorStatus.STOPPING)]
    window.tick()
    window.actions.close()
    assert (window.closed, window.status) == (0, CLOSING)
    monitor.events = [StatusChanged(MonitorStatus.STOPPED)]
    window.tick()
    assert window.closed == 1


def test_closing_while_stopped_is_immediate(monitoring):
    window = opened(monitoring(FakeDesktop()), Form())
    window.actions.close()
    window.actions.close()
    assert window.closed == 1


def test_old_log_lines_are_removed(monkeypatch):
    monkeypatch.setattr(gui, "LOG_LINES", 3)
    monitor = FakeMonitor()
    window = opened(monitor, Form())
    for texts, expected in [("ab", "ab"), ("cd", "bcd"), (["e\nf"], "def"), (["g\nh\ni\nj"], "hij")]:
        monitor.events = [Logged(text) for text in texts]
        window.tick()
        assert window.log == [f"{STAMP}{line}" for line in expected]


def test_other_events_are_logged():
    monitor = FakeMonitor()
    window = opened(monitor, Form())
    monitor.events = [
        PlayStarted({"music": {"title": None}}), PlayStarted({"music": {"title": "架空の曲"}}),
        StatusChanged(MonitorStatus.RUNNING), Failed("わざと"),
    ]
    window.tick()
    assert window.log == [f"{STAMP}曲名 架空の曲", f"{STAMP}監視が停止: わざと"]


def test_titles_are_listed_but_never_chosen():
    window = opened(FakeMonitor(), Form(), lambda: ["架空のウィンドウ", "別のウィンドウ", "架空のウィンドウ"])
    assert window.titles == []
    window.actions.refresh_titles()
    assert window.titles == ["架空のウィンドウ", "別のウィンドウ"]
    assert window.values.title == ""


def test_unavailable_titles_are_explained():
    def fail():
        raise OSError("わざと")

    window = opened(FakeMonitor(), Form(), fail)
    window.actions.refresh_titles()
    assert window.log == [f"{STAMP}ウィンドウの一覧を取得できません: わざと"]


@pytest.mark.parametrize(("arguments", "form"), [
    ([], Form()),
    (["live", "--window", TITLE], Form("live", TITLE)),
    (["live", "--record", "--songs"], Form("live", record=True, song_choice=SongChoice.BUNDLED)),
    (["live", "--window", TITLE, "--record", "--templates", "a.npz", "--songs", "a.tsv"],
     Form("live", TITLE, True, "a.npz", SongChoice.FILE, "a.tsv")),
])
def test_arguments_are_the_first_values(tmp_path, monkeypatch, arguments, form):
    monkeypatch.chdir(tmp_path)
    desktop, seen = FakeDesktop(), []

    def look(window):
        for _ in range(3):
            window.tick()
        seen.append((window.values, window.status))

    assert main(["gui", *arguments], desktop, open_window=lambda: FakeWindow(look)) == 0
    assert seen == [(form, "停止中")]
    assert desktop.asked == [] and list(tmp_path.iterdir()) == []


def test_arguments_refused_by_watch_are_refused(capsys):
    assert main(["gui", "--songs"], FakeDesktop(), open_window=FakeWindow) == 2
    assert "--record" in capsys.readouterr().err


def test_an_interrupted_window_does_not_leave_the_monitor(tmp_path):
    def interrupt(window):
        window.actions.start()
        raise KeyboardInterrupt

    window = FakeWindow(interrupt)
    arguments = ["gui", str(tmp_path), "--window", TITLE]
    assert main(arguments, FakeDesktop(), open_window=lambda: window) == 0  # スレッドは fixture が確かめる
    assert window.closed == 1


def test_without_tkinter(monkeypatch, capsys):
    monkeypatch.delitem(sys.modules, "dondafolio.adapters.gui.window", raising=False)
    monkeypatch.setitem(sys.modules, "tkinter", None)
    assert main(["gui"], FakeDesktop()) == 2
    printed = capsys.readouterr()
    assert printed.out == "" and "tkinter が使えない" in printed.err


def test_a_window_that_cannot_open_is_explained(monkeypatch, capsys):
    tkinter = pytest.importorskip("tkinter")

    def fail():
        raise tkinter.TclError("わざと")

    monkeypatch.setattr(tkinter, "Tk", fail)
    assert main(["gui"], FakeDesktop()) == 2
    assert capsys.readouterr().err == "ウィンドウを開けません: わざと\n"


def test_tkinter_is_not_loaded_by_other_commands():
    code = ("import sys\nfrom dondafolio.adapters.cli import main\n"
            "assert main(['check-images', 'none', 'none.tsv']) == 2\n"
            "sys.exit('tkinter' in sys.modules)")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
    assert subprocess.run([sys.executable, "-c", code], env=env, capture_output=True).returncode == 0


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_real_window(tmp_path):
    from dondafolio.adapters.gui.window import FOLDER_WAIT_MS, TkWindow

    form = Form(str(tmp_path / "out"), TITLE, True, "a.npz", SongChoice.FILE, "a.tsv")
    filled = Records([("架空の {曲}", *[""] * (len(BEST_COLUMNS) - 1))], [("－",) * len(PLAY_COLUMNS)] * 2)
    seen, counts, notes = [], [], []

    def open_window():
        window = TkWindow()

        def count():
            counts.append([len(table.rows.get_children()) for table in (window._bests, window._plays)])

        def finish():
            try:
                count()
                notes.append(window._bests.note.cget("text"))
            finally:
                window._root.tk.call(window._root.protocol("WM_DELETE_WINDOW"))

        def use():
            try:
                seen.append(window.form())
                window.show_records(filled, "1", "2")
                count()
                window._plays.reload.invoke()  # 保存先に記録は無い
                count()
                window.show_records(filled, "1", "2")
                window._folder.set(str(tmp_path / "other"))  # 少し待つと、自動で読み直す
                window._refresh_titles.invoke()
                window.update_log(0, ["1", "2"])
                window.update_log(2, ["3"])
                seen.append(window._root.tk.splitlist(window._titles.cget("values")))
                seen.append(window._log.get("1.0", "end").split())
                window.show_controls(ALL_OFF)
                seen.append(window._start.instate(["disabled"]))
                window.show_controls(Controls(True, True, True, True, True))
                seen.append(window._start.instate(["disabled"]))
                window._recording.invoke()  # 記録しないようにすると、認識用データを選べない
                seen.append(window._record_parts[0].instate(["disabled"]))
            finally:  # tkinter は呼び出しの中の例外を外へ出さないので、必ず閉じ、値は外で確かめる
                window.call_later(FOLDER_WAIT_MS * 2, finish)

        window.call_later(1, use)
        return window

    arguments = ["gui", form.folder, "--window", TITLE, "--record", "--templates", "a.npz", "--songs", "a.tsv"]
    assert main(arguments, FakeDesktop(titles=["架空のウィンドウ", "別のウィンドウ 2"]), open_window=open_window) == 0
    gc.collect()  # Tcl は作ったスレッドで片付ける。後のテストの監視のスレッドに任せると落ちることがある
    assert counts == [[1, 2], [0, 0], [0, 0]]
    assert notes == ["自己ベストなし"]
    assert seen[0] == form
    assert seen[1] == ("架空のウィンドウ", "別のウィンドウ 2")
    assert seen[2][-1] == "3" and "1" not in seen[2]
    assert seen[3:] == [True, False, True]
