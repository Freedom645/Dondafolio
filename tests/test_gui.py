"""GUI の動きを、偽のウィンドウと偽の画面で確かめる。監視のスレッドは実際に動かし、待つときは必ず上限を付ける。"""
import gc
import os
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from donderfolio.adapters.cli import main
from donderfolio.adapters.gui import presenter as gui
from donderfolio.adapters.gui.preferences import GAME_TITLE, Form, Preferences
from donderfolio.adapters.gui.presenter import (
    BACKUP_NOTE,
    CLOSING,
    OCR_MISSING,
    SHARING,
    STREAM_LAN_TEXT,
    Controls,
    Presenter,
    SettingsTab,
    SharingView,
    menus,
)
from donderfolio.adapters.gui.records import BEST_COLUMNS, CHART_COLUMNS, PLAY_COLUMNS, ChartView, Records
from donderfolio.adapters.livestream import ShownSong
from donderfolio.adapters.monitor import (
    THREAD_NAME,
    Failed,
    Logged,
    Monitor,
    MonitorStatus,
    PlayStarted,
    SongChanged,
    StateChanged,
    StatusChanged,
)
from donderfolio.adapters.pages import PageSettings
from donderfolio.adapters.recorder import DATABASE
from donderfolio.adapters.settings import STREAM_PORT, WatchSettings
from donderfolio.adapters.songs import BUNDLED_SONGS
from donderfolio.adapters.vision.feature_reader import BUNDLED_FEATURES
from donderfolio.adapters.watch import open_windows_ocr
from donderfolio.application import watching
from donderfolio.domain.keys import KeyScene
from donderfolio.domain.release import Version
from donderfolio.domain.screen import ScreenState
from donderfolio.infra import github
from tests.synthetic import playing_screen, song_list_screen
from tests.test_watch import TITLE, FakeDesktop, Source
from tests.test_watch_record import FULL, completed
from tests.test_watch_songs import FakeOcr
from tests.test_watch_stream import NoServer

LIMIT = 30  # 待つ上限（秒）。ふつうはすぐに終わる
NOW = datetime(2026, 1, 2, 3, 4, 5)
STAMP = "2026-01-02 03:04:05 "
ALL_OFF = Controls(False, False, False)


class FakeWindow:
    """tkinter の代わり。tick で、頼まれた後の呼び出しを 1 回行う。"""

    def __init__(self, on_run=lambda window: None):
        self.on_run = on_run
        self.log = []
        self.titles = []
        self.states = []
        self.status = self.controls = self.later = self.dialog = None
        self.closed = 0
        self.notice = ""
        self.reads = 0  # 一覧を出した回数
        self.questions = 0  # 起動時に更新を確認してよいかを尋ねた回数
        self.updates = []  # 知らせた新しいバージョンと、今のバージョン、入れ替えられるか
        self.switches = []  # 確認用への更新か、正式版に戻す前に見せたもの
        self.progress = []  # 更新のダイアログに出した様子
        self.failure = None  # 更新のダイアログに出した、できなかった理由
        self.updates_closed = 0
        self.check = None  # 更新の確認のダイアログに出している文
        self.checks = []  # そのダイアログに出した文のすべて
        self.about = None  # バージョン情報に出しているもの
        self.sharing = None  # 送る前に見せているデータ
        self.naming = None  # 曲名を入力するダイアログに出しているもの
        self.undo = None  # 取り消してよいか尋ねているもの

    def connect(self, actions):
        self.actions = actions

    def show_settings(self, form):
        self.dialog, self.message, self.tab = form, "", None

    def show_settings_message(self, text, tab=None):
        self.message, self.tab = text, tab

    def is_settings_open(self):
        return self.dialog is not None

    def close_settings(self):
        self.dialog = None

    def show_controls(self, controls):
        self.controls = controls

    def show_status(self, text, color):
        self.status, self.status_color = text, color

    def show_state(self, text, color):
        self.states.append(text)
        self.state_color = color

    def show_song(self, name, level):
        self.song = name, level

    def show_notice(self, text):
        self.notice = text

    def ask_about_updates(self):
        self.questions += 1

    def show_update(self, release, current, installable):
        self.updates.append((release, current, installable))

    def show_switch(self, view):
        self.switches.append(view)

    def show_update_progress(self, text):
        self.progress.append(text)

    def show_update_failure(self, text):
        self.failure = text

    def close_update(self):
        self.updates_closed += 1

    def show_update_check(self, text):
        self.check = text
        self.checks.append(text)

    def close_update_check(self):
        self.check = None

    def show_about(self, view):
        self.about = view

    def show_titles(self, titles):
        self.titles = titles

    def update_log(self, removed, added):
        assert 0 <= removed <= len(self.log)
        self.log = [*self.log[removed:], *added]

    def show_records(self, records, best_note, play_note, intro_note, intro_tab):
        self.reads += 1
        self.intro_tab = intro_tab
        self.records, self.notes = records, (best_note, play_note, intro_note)

    def show_chart_table(self, view):
        self.charts = view

    def show_naming(self, view):
        self.naming, self.choices, self.naming_message = view, view.titles, ""

    def show_sharing(self, view):
        self.sharing = view

    def show_title_choices(self, titles):
        self.choices = titles

    def show_naming_message(self, text):
        self.naming_message = text

    def close_naming(self):
        self.naming = None

    def show_undo(self, view):
        self.undo, self.undo_message = view, ""

    def show_undo_message(self, text):
        self.undo_message = text

    def close_undo(self):
        self.undo = None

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


class FakeUpdates:
    """GitHub に問い合わせず、テストが入れた結果を渡す。"""

    current = Version(0, 1, 0)

    def __init__(self):
        self.started = 0
        self.found = []  # 調べるよう頼まれた、入れ替える先
        self.outcome = None

    def start(self):
        self.started += 1

    def find(self, target):
        self.found.append(target)

    def take(self):
        outcome, self.outcome = self.outcome, None
        return outcome


class FakeInstaller:
    """ダウンロードも入れ替えもせず、テストが入れた知らせを渡す。"""

    def __init__(self, available=True):
        self.available = available
        self.accepts = True  # 入れ替えを頼めるか
        self.events = []
        self.done = []  # 呼ばれたこと

    def start(self, release, keep=None):
        self.done.append(release)
        self.keep = keep  # 入れ替える前に呼ぶもの

    def take_events(self):
        events, self.events = self.events, []
        return events

    def cancel(self):
        self.done.append("cancel")

    def hand_over(self):
        self.done.append("hand_over")
        return self.accepts


class FakePages:
    """サーバを始めず、頼まれた設定だけを覚える。本物は test_gui_pages.py で確かめる。"""

    def __init__(self):
        self.asked = []
        self.logs = []
        self.running = False
        self.stopped = True

    def show(self, settings):
        self.asked.append(settings)

    def close(self):
        self.show(None)

    def take_logs(self):
        logs, self.logs = self.logs, []
        return logs


@pytest.fixture(autouse=True)
def monitoring(monkeypatch):
    """監視を速くし、終わりに監視のスレッドが残らないことを確かめる。"""
    monkeypatch.setattr(watching, "CAPTURE_INTERVAL", 0.001)
    monkeypatch.setattr(github, "fetch_releases", lambda: b"[]")  # どのテストも GitHub には問い合わせない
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


def opened(monitor, form, titles=list, save=lambda form: None, open_language_settings=lambda: None,
           open_manual=lambda: None, open_stream=lambda: None, open_folder=lambda folder: None,
           open_tweet=lambda text: None, can_share=lambda: False, open_sharing_form=lambda text: None, pages=None,
           open_image=lambda path: None, show_in_folder=lambda path: None):
    window = FakeWindow()
    desktop = SimpleNamespace(titles=titles, open_language_settings=open_language_settings, open_manual=open_manual,
                              open_stream=open_stream, open_folder=open_folder, open_tweet=open_tweet,
                              can_share=can_share, open_sharing_form=open_sharing_form, open_image=open_image,
                              show_in_folder=show_in_folder)
    Presenter(window, monitor, desktop, lambda: NOW, SimpleNamespace(save=save), FakeUpdates(),
              FakeInstaller(), pages=pages or FakePages()).open(form)
    return window


def test_start_and_stop(tmp_path, monitoring):
    source = Source(*[song_list_screen()] * 2, *[playing_screen()] * 2)
    window = opened(monitoring(FakeDesktop(source), FakeOcr), Form(str(tmp_path), TITLE))
    assert (window.status, window.states) == ("停止中", ["待機"])
    window.actions.start()
    window.wait_until(lambda: window.states[-1] == "プレイ中")
    assert window.status == "監視中"
    window.actions.stop()
    window.wait_for("停止中")
    assert window.states == ["待機", "待機", "選曲画面", "プレイ中", "待機"]
    assert [line for line in window.log if "状態: " in line] == [f"{STAMP}状態: {state}" for state in window.states[1:]]
    assert (tmp_path / "state.txt").read_text(encoding="utf-8") == "待機"
    assert window.closed == 0


def test_the_color_changes_with_the_word():
    monitor = FakeMonitor()
    window = opened(monitor, Form("live", TITLE))
    assert (window.status, window.status_color) == ("停止中", gui.RED)
    assert (window.states[-1], window.state_color) == ("待機", gui.GRAY)
    for status, color in (("開始中", gui.ORANGE), ("監視中", gui.GREEN), ("停止処理中", gui.ORANGE), ("停止中", gui.RED),
                          ("監視中", gui.GREEN)):
        monitor.events = [StatusChanged(MonitorStatus(status))]
        window.tick()
        assert (window.status, window.status_color) == (status, color)
    for state, color in (("選曲画面", gui.BLUE), ("プレイ中", gui.GREEN), ("プレイ終了", gui.ORANGE), ("待機", gui.GRAY)):
        monitor.events = [StateChanged(ScreenState(state))]
        window.tick()
        assert (window.states[-1], window.state_color) == (state, color)
    window.actions.close()
    assert (window.status, window.status_color) == (CLOSING, gui.ORANGE)


@pytest.mark.parametrize(("song", "texts"), [
    (ShownSong("架空の曲", "架空の副題", 3, 8), ("架空の曲  架空の副題", "おに ★8")),
    (ShownSong("架空の曲"), ("架空の曲", "")),
    (ShownSong("架空の曲", course=2), ("架空の曲", "むずかしい")),
    (ShownSong(course=4, star=10), ("—", "おに(裏) ★10")),
    (ShownSong(), ("—", "")),
])
def test_the_song_is_shown_without_logging(song, texts):
    monitor = FakeMonitor()
    window = opened(monitor, Form("live", TITLE))
    assert window.song == ("—", "")
    log = list(window.log)
    monitor.events = [SongChanged(ShownSong("架空の前の曲", "前の副題", 1, 5)), SongChanged(song)]
    window.tick()
    assert window.song == texts and window.log == log


@pytest.mark.parametrize("status", [MonitorStatus.STOPPED, MonitorStatus.STARTING])
def test_the_song_disappears_when_monitoring_ends_or_starts(status):
    monitor = FakeMonitor()
    window = opened(monitor, Form("live", TITLE))
    shown = SongChanged(ShownSong("架空の曲", None, 3, 8))
    monitor.events = [StatusChanged(MonitorStatus.RUNNING), shown]
    window.tick()
    assert window.song == ("架空の曲", "おに ★8")
    monitor.events = [StatusChanged(MonitorStatus.STOPPING), shown, StatusChanged(status)]  # 止める途中で結果が残った
    window.tick()
    assert window.song == ("—", "")


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_a_long_title_does_not_widen_the_window():
    from donderfolio.adapters.gui.window import TkWindow

    window = TkWindow()
    root, line, part = window._root, window._song, None
    try:
        window.show_status("停止処理中", gui.ORANGE)
        window.show_state("プレイ終了", gui.ORANGE)
        window.show_song("架空の曲", "おに ★8")
        root.update()
        smallest, wanted = root.minsize(), root.winfo_reqwidth()
        assert line.name.cget("text") == "架空の曲"
        window.show_song("架空の長い曲名" * 50, "おに(裏) ★10")
        root.geometry(f"{smallest[0]}x{smallest[1]}")
        root.update()
        assert root.minsize() == smallest and root.winfo_reqwidth() == wanted
        assert line.name.cget("text").startswith("架空の") and line.name.cget("text").endswith("…")
        for part in (window._start, window._stop, window._settings, window._status, window._state, line.name, line.level):
            assert part.winfo_ismapped() and part.winfo_width() >= part.winfo_reqwidth()
            assert part.winfo_x() + part.winfo_width() <= part.master.winfo_width()
            assert part.winfo_height() >= part.winfo_reqheight()
    finally:
        window.close()
        del window, root, line, part
        gc.collect()  # Tcl は作ったスレッドで片付ける


def test_every_word_has_a_readable_color():
    def luminance(color):
        parts = [int(color[at:at + 2], 16) / 255 for at in (1, 3, 5)]
        red, green, blue = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts]
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    assert set(gui.STATUS_COLORS) == {*MonitorStatus, CLOSING}
    assert set(gui.STATE_COLORS) == set(ScreenState)
    for color in (*gui.STATUS_COLORS.values(), *gui.STATE_COLORS.values()):
        assert (luminance("#f0f0f0") + 0.05) / (luminance(color) + 0.05) >= 4.5, color


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_the_window_shows_the_word_in_its_color():
    from donderfolio.adapters.gui.window import TkWindow

    window = TkWindow()
    try:
        for show, label in ((window.show_status, window._status), (window.show_state, window._state)):
            for text, color in (("語 1", gui.RED), ("語 2", gui.BLUE)):
                show(text, color)
                assert (str(label.cget("text")), str(label.cget("foreground"))) == (text, color)
    finally:
        window.close()
        del window, show, label
        gc.collect()  # Tcl は作ったスレッドで片付ける


def test_a_result_is_logged_in_one_line(tmp_path, monitoring):
    images = [*[playing_screen()] * 2, *[completed(FULL)] * 5, *[song_list_screen()] * 2]
    window = opened(monitoring(FakeDesktop(Source(*images)), FakeOcr), Form(str(tmp_path), TITLE))
    window.actions.start()
    window.wait_until(lambda: window.states[-1] == "選曲画面")
    window.actions.stop()
    window.wait_for("停止中")
    [line] = [line for line in window.log if "スコア " in line]
    [shot] = (tmp_path / "shots").iterdir()
    assert line.startswith(f"{STAMP}{shot.stem}  曲名 不明  スコア 不明  ")
    assert any("曲名が不明" in line for line in window.log)  # 監視のログ


@pytest.mark.parametrize(("status", "start", "stop"), [
    ("停止中", True, False), ("開始中", False, True), ("監視中", False, True), ("停止処理中", False, False)])
def test_what_can_be_pressed(status, start, stop):
    monitor = FakeMonitor()
    window = opened(monitor, Form("live", TITLE))
    monitor.events = [StatusChanged(MonitorStatus(status))]
    window.tick()
    assert window.status == status
    assert window.controls == Controls(start, stop, settings=start)
    window.actions.open_settings()
    assert (window.dialog is not None) == start


def test_the_dialog_changes_the_settings(tmp_path):
    monitor, saved = FakeMonitor(), []
    first, second = Form(str(tmp_path / "a")), Form(str(tmp_path / "b"), TITLE, False, "", str(tmp_path / "s.tsv"))
    window = opened(monitor, first, save=saved.append)
    window.actions.open_settings()
    assert window.dialog == first
    window.actions.apply_settings(second)
    assert window.dialog is None and saved == [second] and window.log == [f"{STAMP}設定を保存"]
    window.actions.open_settings()
    assert window.dialog == second
    window.actions.start()
    assert monitor.started == [second.settings()]


def test_the_folder_is_required():
    monitor, saved = FakeMonitor(), []
    form = Form(str(Path("live").absolute()))
    window = opened(monitor, form, save=saved.append)
    window.actions.open_settings()
    window.actions.apply_settings(Form(" "))
    assert window.dialog == form and window.message == "保存先フォルダを指定してください"
    assert window.tab == SettingsTab.RECORDING
    window.actions.start()
    assert saved == [] and monitor.started == [form.settings()]


def test_settings_do_not_change_while_monitoring():
    monitor, saved = FakeMonitor(), []
    window = opened(monitor, Form("live"), save=saved.append)
    window.actions.open_settings()
    monitor.events = [StatusChanged(MonitorStatus.RUNNING)]
    window.tick()
    window.actions.apply_settings(Form("other"))
    assert saved == [] and window.dialog and "変更できません" in window.message


def test_settings_that_cannot_be_saved_are_used_until_the_end(tmp_path):
    def fail(form):
        raise OSError("わざと")

    monitor, form = FakeMonitor(), Form(str(tmp_path))
    window = opened(monitor, Form("live"), save=fail)
    window.actions.apply_settings(form)
    assert window.log == [f"{STAMP}設定を保存できません（終了するまでは有効）: わざと"]
    window.actions.start()
    assert monitor.started == [form.settings()]


@pytest.mark.parametrize(("form", "settings"), [
    (Form("live"), WatchSettings(Path("live"), GAME_TITLE, True, BUNDLED_FEATURES, BUNDLED_SONGS, True, False)),
    (Form("live", f" {TITLE}", False, "a.npz", "a.tsv"),
     WatchSettings(Path("live"), f" {TITLE}", True, Path("a.npz"), Path("a.tsv"), False, False)),
    (Form("live", stream=True), WatchSettings(
        Path("live"), GAME_TITLE, True, BUNDLED_FEATURES, BUNDLED_SONGS, True, False, stream_port=STREAM_PORT)),
    (Form("live", stream=True, stream_lan=True), WatchSettings(
        Path("live"), GAME_TITLE, True, BUNDLED_FEATURES, BUNDLED_SONGS, True, False, STREAM_PORT, True)),
    (Form("live", stream_lan=True), WatchSettings(
        Path("live"), GAME_TITLE, True, BUNDLED_FEATURES, BUNDLED_SONGS, True, False)),
])
def test_values_become_settings(form, settings):
    monitor = FakeMonitor()
    opened(monitor, form).actions.start()
    assert monitor.started == [settings]


def test_unusable_keys_are_explained_and_not_saved(tmp_path):
    saved = []
    window = opened(FakeMonitor(), Form(str(tmp_path)), save=saved.append)
    window.actions.open_settings()
    window.actions.apply_settings(Form(str(tmp_path), stream=True, stream_keys=True, key_layout="DDJK"))
    assert "同じキー" in window.message
    assert window.dialog and window.tab == SettingsTab.STREAM
    assert saved == []
    window.actions.apply_settings(Form(str(tmp_path), stream=True, stream_keys=False, key_layout="DDJK"))
    assert [form.stream for form in saved] == [True]


def test_a_condition_for_images_without_any_choice_is_explained_and_not_saved(tmp_path):
    saved = []
    window = opened(FakeMonitor(), Form(str(tmp_path)), save=saved.append)
    window.actions.open_settings()
    form = Form(str(tmp_path), save_images_updated=True, save_images_best=False, save_images_crown=False)
    window.actions.apply_settings(form)
    assert "「ベストスコア」か「王冠」" in window.message
    assert window.dialog and window.tab == SettingsTab.RECORDING
    assert saved == []
    window.actions.apply_settings(replace(form, save_images_crown=True))
    assert [form.save_images_crown for form in saved] == [True]


def test_monitoring_starts_without_ocr(tmp_path, monitoring):
    installed = []

    def open_ocr():
        if not installed:
            raise OSError("日本語の OCR がありません")
        return FakeOcr()

    window = opened(monitoring(FakeDesktop(), open_ocr), Form(str(tmp_path), TITLE))
    window.actions.start()
    window.wait_for("監視中")
    window.wait_until(lambda: any("曲名を認識できません" in line for line in window.log))
    assert any("日本語の OCR がありません" in line for line in window.log)
    assert window.notice == OCR_MISSING
    window.actions.stop()
    window.wait_for("停止中")
    assert window.notice == OCR_MISSING  # 止めても残る
    installed.append(True)
    window.actions.start()
    window.wait_for("監視中")
    assert window.notice == ""


def test_language_settings_are_opened_only_when_pressed():
    pressed = []
    window = opened(FakeMonitor(), Form("live"), open_language_settings=lambda: pressed.append(True))
    assert pressed == []
    window.actions.open_language_settings()
    assert pressed == [True] and window.log == []


def test_the_manual_is_opened_only_when_pressed():
    pressed = []
    window = opened(FakeMonitor(), Form("live"), open_manual=lambda: pressed.append(True))
    assert pressed == []
    window.actions.open_manual()
    assert pressed == [True] and window.log == []


def test_a_manual_that_cannot_open_is_explained():
    def fail():
        raise OSError("わざと")

    window = opened(FakeMonitor(), Form("live"), open_manual=fail)
    window.actions.open_manual()
    assert window.log == [f"{STAMP}使い方のページを開けません: わざと"]


@pytest.mark.parametrize("status", ["停止中", "開始中", "監視中", "停止処理中"])
def test_the_stream_page_can_be_opened_while_the_server_runs(status):
    monitor, pages = FakeMonitor(), FakePages()
    window = opened(monitor, Form("live", stream=True), pages=pages)
    monitor.events = [StatusChanged(MonitorStatus(status))]
    for running in (False, True, False):
        pages.running = running
        window.tick()
        assert item(window, "OBS・スマホ向けページを開く").enabled is running  # 動いていないときも、項目は出る


def test_the_stream_page_cannot_be_opened_while_closing():
    monitor, pages = FakeMonitor(), FakePages()
    window = opened(monitor, Form("live", stream=True), pages=pages)
    pages.running = True
    monitor.events = [StatusChanged(MonitorStatus.RUNNING)]
    window.tick()
    assert window.controls.stream is True
    window.actions.close()
    assert window.controls.stream is False


def test_how_long_other_computers_can_look_is_explained():
    for words in ("同一ネットワークからのアクセスを許可", "アプリを開いている間", "監視していなくても", "誰でもプレイ履歴とログを閲覧できます"):
        assert words in STREAM_LAN_TEXT


def item(window, text):
    """メニューの、その文字の項目。無ければ失敗する。"""
    [found] = [item for _, items in menus(window.controls, window.actions) for item in items if item.text == text]
    return found


def test_the_stream_page_needs_the_setting(tmp_path):
    pages = FakePages()
    window = opened(FakeMonitor(), Form(str(tmp_path)), pages=pages)
    shown = PageSettings(tmp_path / DATABASE, STREAM_PORT, False)
    for stream in (False, True, False):
        window.actions.apply_settings(Form(str(tmp_path), stream=stream))
        assert pages.asked[-1] == (shown if stream else None)


@pytest.mark.parametrize(("status", "text", "enabled", "started", "stopped"), [
    ("停止中", "監視を開始", True, 1, 0), ("開始中", "監視を停止", True, 0, 1),
    ("監視中", "監視を停止", True, 0, 1), ("停止処理中", "監視を開始", False, 0, 0)])
def test_one_item_starts_or_stops_monitoring(status, text, enabled, started, stopped):
    monitor = FakeMonitor()
    window = opened(monitor, Form("live", TITLE))
    monitor.events = [StatusChanged(MonitorStatus(status))]
    window.tick()
    assert item(window, text).enabled is enabled
    item(window, text).act()
    assert (len(monitor.started), monitor.stopped) == (started, stopped)
    window.actions.close()
    assert not menus(window.controls, window.actions)[0][1][0].enabled


def test_the_menus():
    """無くしたボタンの動きが、すべて入っている。"""
    called = []

    class Pressed:
        def __getattr__(self, name):
            return lambda: called.append(name)

    shown = menus(ALL_OFF, Pressed())
    assert [(name, [each.text for each in items]) for name, items in shown] == [
        ("ファイル", ["監視を開始", "データフォルダを開く", "記録を読み直す", "今すぐバックアップ", "設定", "終了"]),
        ("ツール", ["OBS・スマホ向けページを開く", "成果をツイート", "曲名認識の改善に協力する…"]),
        ("ヘルプ", ["使い方", "不具合を報告", "更新を確認", "バージョン情報"])]
    items = [each for _, items in shown for each in items]
    for each in items:
        each.act()
    assert called == [
        "toggle_monitoring", "open_folder", "reload_records", "back_up", "open_settings", "close",
        "open_stream", "open_tweet", "open_sharing", "open_manual",
        "open_report_form", "check_updates", "open_about"]
    assert [each.text for each in items if each.enabled] == [
        "データフォルダを開く", "記録を読み直す", "終了", "使い方", "不具合を報告", "更新を確認", "バージョン情報"]
    assert [each.text for each in items if each.browser] == [
        "OBS・スマホ向けページを開く", "成果をツイート", "使い方", "不具合を報告"]
    assert [(each.text, each.key) for each in items if each.key] == [("記録を読み直す", "F5")]
    everything = Controls(True, False, True, tweet=True, share=True, stream=True, backup=True)
    assert all(each.enabled for _, items in menus(everything, Pressed()) for each in items)


def test_the_folder_is_opened_but_never_made(tmp_path):
    folder, pressed = tmp_path / "live", []
    window = opened(FakeMonitor(), Form(str(folder)), open_folder=pressed.append)
    window.actions.open_folder()
    assert pressed == [] and list(tmp_path.iterdir()) == []
    [line] = window.log
    assert "データフォルダはまだありません" in line
    folder.mkdir()
    window.actions.open_folder()
    assert pressed == [folder] and window.log == [line] and list(folder.iterdir()) == []


def test_a_folder_that_cannot_open_is_explained(tmp_path):
    def fail(folder):
        raise OSError("わざと")

    window = opened(FakeMonitor(), Form(str(tmp_path)), open_folder=fail)
    window.actions.open_folder()
    assert window.log == [f"{STAMP}データフォルダを開けません: わざと"]


def test_records_can_be_read_again_while_monitoring():
    monitor = FakeMonitor()
    window = opened(monitor, Form("live"))
    monitor.events = [StatusChanged(MonitorStatus.RUNNING)]
    window.tick()
    before = window.reads
    item(window, "記録を読み直す").act()
    assert window.reads == before + 1


def test_helping_is_explained_as_optional():
    for words in ("ほかの利用者", "協力は任意", "送らない場合も", "アプリのバージョン、曲名、曲名の文字を粗い数値に変換したデータのみ",
                  "画像、プレイヤー名、スコアは送られません", "次のバージョンのアプリに含めて公開", "取り消しはできません"):
        assert words in SHARING


def test_the_mark_is_drawn_by_code():
    pytest.importorskip("tkinter")
    from donderfolio.adapters.gui.browser_mark import SHAPE, xbm

    assert len({len(row) for row in SHAPE}) == 1
    assert xbm(("#........#", ".#......#.")) == (
        "#define mark_width 10\n#define mark_height 2\nstatic char mark_bits[] = { 0x01, 0x02, 0x02, 0x01 };")


def test_the_stream_page_is_opened_only_when_pressed():
    pressed = []
    window = opened(FakeMonitor(), Form("live", stream=True), open_stream=lambda: pressed.append(True))
    assert pressed == []
    window.actions.open_stream()
    assert pressed == [True] and window.log == []


def test_a_stream_page_that_cannot_open_is_explained():
    def fail():
        raise OSError("わざと")

    window = opened(FakeMonitor(), Form("live", stream=True), open_stream=fail)
    window.actions.open_stream()
    assert window.log == [f"{STAMP}OBS・スマホ向けページを開けません: わざと"]


def test_language_settings_that_cannot_open_are_explained():
    def fail():
        raise OSError("わざと")

    window = opened(FakeMonitor(), Form("live"), open_language_settings=fail)
    window.actions.open_language_settings()
    assert window.log == [f"{STAMP}Windows の設定を開けません: わざと"]


def test_broken_templates_are_explained_and_can_be_fixed(tmp_path, monitoring):
    broken = tmp_path / "broken.npz"
    broken.write_text("x", encoding="utf-8")
    out = tmp_path / "out"
    window = opened(monitoring(FakeDesktop(), FakeOcr), Form(str(out), TITLE, templates=str(broken)))
    window.actions.start()
    window.wait_until(lambda: window.log)
    window.wait_for("停止中")
    assert window.log[0].startswith(f"{STAMP}監視を開始できません: 使用できない認識用データです")
    assert window.controls.start and window.controls.settings
    window.actions.apply_settings(Form(str(out), TITLE))
    window.actions.start()
    window.wait_for("監視中")


def test_closing_waits_for_the_end(tmp_path, monitoring):
    entered, release = threading.Event(), threading.Event()

    class Slow(FakeDesktop):
        def find(self):
            entered.set()
            assert release.wait(LIMIT)

    window = opened(monitoring(Slow(), FakeOcr), Form(str(tmp_path), TITLE))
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
    window = opened(monitoring(FakeDesktop()), Form("live"))
    window.actions.close()
    window.actions.close()
    assert window.closed == 1


def test_old_log_lines_are_removed(monkeypatch):
    monkeypatch.setattr(gui, "LOG_LINES", 3)
    monitor = FakeMonitor()
    window = opened(monitor, Form("live"))
    for texts, expected in [("ab", "ab"), ("cd", "bcd"), (["e\nf"], "def"), (["g\nh\ni\nj"], "hij")]:
        monitor.events = [Logged(text) for text in texts]
        window.tick()
        assert window.log == [f"{STAMP}{line}" for line in expected]


def test_other_events_are_logged():
    monitor = FakeMonitor()
    window = opened(monitor, Form("live"))
    monitor.events = [
        PlayStarted({"music": {"title": None}}), PlayStarted({"music": {"title": "架空の曲"}}),
        StatusChanged(MonitorStatus.RUNNING), Failed("わざと"),
    ]
    window.tick()
    assert window.log == [f"{STAMP}曲名 架空の曲", f"{STAMP}監視が停止: わざと"]


def test_titles_are_listed_but_never_chosen():
    window = opened(FakeMonitor(), Form("live"), lambda: ["架空のウィンドウ", "別のウィンドウ", "架空のウィンドウ"])
    window.actions.open_settings()
    assert window.titles == []
    window.actions.refresh_titles()
    assert window.titles == ["架空のウィンドウ", "別のウィンドウ"]
    assert window.dialog.title == GAME_TITLE and window.message == "ウィンドウの一覧を取得: 2 件"
    assert window.tab is None  # 知らせるだけなら、見ているタブを変えない


def test_unavailable_titles_are_explained():
    def fail():
        raise OSError("わざと")

    window = opened(FakeMonitor(), Form("live"), fail)
    window.actions.open_settings()
    window.actions.refresh_titles()
    assert window.message == "ウィンドウの一覧を取得できません: わざと"


@pytest.fixture
def preferences(tmp_path):
    return Preferences(tmp_path / "app" / "settings.json", Form(str(tmp_path / "documents")))


def shown(preferences, *arguments):
    """コマンドで開いたときの、設定の値、監視の様子、ログ。"""
    seen = []

    def look(window):
        for _ in range(3):
            window.tick()
        window.actions.open_settings()
        seen.extend([window.dialog, window.status, window.log])

    desktop = FakeDesktop()
    code = main(["gui", *arguments], desktop, open_window=lambda: FakeWindow(look), open_preferences=lambda: preferences)
    assert code == 0 and desktop.asked == []
    return seen


def test_the_first_time_only_needs_the_start_button(tmp_path, preferences):
    form, status, log = shown(preferences)
    assert form == Form(str(tmp_path / "documents"), "Taiko no Tatsujin: Rhythm Festival", True, "", "")
    assert (status, log) == ("停止中", [])
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("arguments", "changes"), [
    (["live"], {"folder": "live"}),
    (["--window", TITLE], {"title": TITLE}),
    (["--record", "--songs"], {"songs": ""}),
    (["live", "--window", TITLE, "--record", "--templates", "a.npz", "--songs", "a.tsv"],
     {"folder": "live", "title": TITLE, "templates": "a.npz", "songs": "a.tsv"}),
])
def test_arguments_are_used_before_the_saved_settings(tmp_path, monkeypatch, preferences, arguments, changes):
    monkeypatch.chdir(tmp_path)
    saved = Form(str(tmp_path / "saved"), "保存したタイトル", False, str(tmp_path / "b.npz"), str(tmp_path / "b.tsv"))
    preferences.save(saved)
    paths = {name: str(tmp_path / value) if value and name != "title" else value for name, value in changes.items()}
    assert shown(preferences, *arguments)[0] == replace(saved, **paths)
    assert preferences.load() == saved


def test_broken_settings_are_explained(preferences):
    preferences.save(preferences.default)
    preferences._path.write_text("x", encoding="utf-8")
    form, _, [line] = shown(preferences)
    assert form == preferences.default and "設定を読み込めません（初期値を使用）" in line


def test_an_unknown_place_for_settings_is_explained(capsys):
    def fail():
        raise OSError("わざと")

    window = FakeWindow()
    assert main(["gui"], FakeDesktop(), open_window=lambda: window, open_preferences=fail) == 2
    assert capsys.readouterr().err == "わざと\n" and window.closed == 1


def test_an_interrupted_window_does_not_leave_the_monitor(tmp_path, preferences):
    def interrupt(window):
        window.actions.start()
        raise KeyboardInterrupt

    window = FakeWindow(interrupt)
    arguments = ["gui", str(tmp_path), "--window", TITLE]
    assert main(arguments, FakeDesktop(), open_ocr=FakeOcr, open_window=lambda: window,
                open_preferences=lambda: preferences) == 0  # スレッドは fixture が確かめる
    assert window.closed == 1


def test_without_tkinter(monkeypatch, capsys):
    monkeypatch.delitem(sys.modules, "donderfolio.adapters.gui.window", raising=False)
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
    code = ("import sys\nfrom donderfolio.adapters.cli import main\n"
            "assert main(['check-images', 'none', 'none.tsv']) == 2\n"
            "sys.exit('tkinter' in sys.modules)")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
    assert subprocess.run([sys.executable, "-c", code], env=env, capture_output=True).returncode == 0


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_real_window(tmp_path, preferences):
    from donderfolio.adapters.gui.window import TkWindow

    songs, charts = tmp_path / "a.tsv", tmp_path / "b.tsv"
    songs.write_text("title\tsubtitle\n架空の曲\t\n", encoding="utf-8")
    charts.write_text("rank\ttitle\tcourse\n上位\t架空の曲\t3\n", encoding="utf-8")
    preferences.save(form := Form(
        str(tmp_path / "out"), TITLE, False, str(tmp_path / "a.npz"), str(songs), chart_table=str(charts),
        updates_asked=True))  # 途中で、更新についての問いを出さない
    filled = Records([("架空の {曲}", *[""] * (len(BEST_COLUMNS) - 1))], [("－",) * len(PLAY_COLUMNS)] * 2)
    seen, counts, notes, streams, tabs, looks, labels, marks, logs = ([] for _ in range(9))

    def open_window():
        window = TkWindow()

        def count():
            counts.append([len(table.table.rows) for table in (window._bests, window._plays, window._charts)])

        def press_f5():
            window._root.update()
            window._root.focus_force()  # キーは、フォーカスのあるウィンドウに届く
            window._root.event_generate("<F5>")

        def use():
            try:
                window.show_records(filled, "1", "2", "3", "4")
                window.show_chart_table(ChartView([("架空の {区分}",) * len(CHART_COLUMNS)] * 3, "4"))
                count()
                file, tools, manual = window._menus
                file.invoke(2)  # 記録を読み直す。保存先に記録は無い
                count()
                window.show_records(filled, "1", "2", "3", "4")
                press_f5()
                count()
                notes.extend(table.note.cget("text") for table in (window._bests, window._charts))
                window.update_log(0, ["1", "2"])
                window.update_log(2, ["3"])
                seen.append(window._log.get("1.0", "end").split())
                window.show_controls(ALL_OFF)
                seen.append(window._settings.instate(["disabled"]))
                window.show_controls(Controls(True, True, True))
                seen.append(window._settings.instate(["disabled"]))

                bar = window._root.nametowidget(window._root.cget("menu"))
                labels.extend([menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
                              for menu in (bar, *window._menus))
                labels.append(file.entrycget(2, "accelerator"))
                for pressable in (False, True):
                    window.show_controls(Controls(not pressable, pressable, True, stream=pressable))
                    labels.append(file.entrycget(0, "label"))
                    marks.append(str(tools.entrycget(0, "image")) == str(window._mark.normal))
                    streams.append(tools.entrycget(0, "state"))
                    tools.invoke(0)  # 押せないときは、何も起きない
                marks.extend(bool(str(menu.entrycget(index, "image"))) for menu, index in (
                    (tools, 1), (tools, 2), (manual, 0), (manual, 1), (manual, 2), (manual, 3)))

                file.invoke(1)  # データフォルダを開く。まだ無い
                logs.append(window._log.get("1.0", "end"))
                window.show_sharing(SharingView("1", "2", "3"))
                [sharing] = [child for child in window._root.winfo_children()
                             if child.winfo_class() == "Toplevel" and child.title() == "曲名認識の改善に協力する"]
                sharing.event_generate("<F5>")
                window.show_records(filled, "1", "2", "3", "4")
                press_f5()  # ダイアログを開いている間
                count()
                sharing.destroy()

                for text in ("知らせ", ""):
                    window.show_notice(text)
                    seen.append(bool(window._notice.winfo_manager()))
                window._open_language.invoke()
                manual.invoke(0)

                window._settings.invoke()
                dialog = window._dialog
                window._settings.invoke()  # 2 つは開かない
                seen.append(window._dialog is dialog)
                seen.append(dialog.form())
                tabs.append([dialog.tabs.tab(page, "text") for page in dialog.tabs.tabs()])
                tabs.append(dialog.tabs.tab("current", "text"))
                for page in dialog.pages.values():
                    dialog.tabs.select(page)
                    deadline = time.monotonic() + LIMIT
                    window._root.update()
                    while not (page.winfo_ismapped() and dialog.save.winfo_ismapped()) and time.monotonic() < deadline:
                        time.sleep(0.002)  # 混んでいると、出るまでに間がある
                        window._root.update()
                    looks.append((
                        page.winfo_ismapped(), dialog.save.winfo_ismapped(),
                        dialog.window.winfo_width(), dialog.window.winfo_height()))
                dialog.check.invoke()
                dialog.refresh.invoke()
                seen.append(window._root.tk.splitlist(dialog.titles.cget("values")))
                dialog._folder.set("")
                dialog.save.invoke()
                seen.append(dialog.is_open() and dialog.message.cget("text"))
                tabs.append(dialog.tabs.tab("current", "text"))
                dialog.cancel.invoke()
                seen.append(dialog.is_open())
                window._settings.invoke()  # 取り消した値は残らない
                seen.append(window._dialog.form())
                window._dialog._save_images.set(True)
                window._dialog._import_bests.set(False)
                dialog = window._dialog
                for _ in range(2):  # 入れて、公開を選んで、外す
                    dialog.stream.invoke()
                    streams.append((dialog.lan.instate(["!disabled"]), dialog.form().stream_lan))
                    dialog._stream_lan.set(True)
                dialog.stream.invoke()
                streams.append((dialog.lan.instate(["!disabled"]), dialog.form().stream_lan))
                dialog.lan.invoke()
                dialog.keys.invoke()
                dialog._key_layout.set("DDJK")
                dialog.show_tab(SettingsTab.UPDATES)
                dialog.save.invoke()
                tabs.extend([dialog.is_open(), dialog.tabs.tab("current", "text")])
                dialog._key_layout.set("XCNM")
                dialog.show_tab(SettingsTab.UPDATES)  # 開いていないタブの値も保存される
                window._dialog.save.invoke()
                seen.append(window._dialog.is_open())
            finally:  # tkinter は呼び出しの中の例外を外へ出さないので、必ず閉じ、値は外で確かめる
                window._root.tk.call(window._root.protocol("WM_DELETE_WINDOW"))

        window.call_later(1, use)
        return window

    desktop = FakeDesktop(titles=["架空のウィンドウ", "別のウィンドウ 2"])
    assert main(["gui"], desktop, open_window=open_window, open_preferences=lambda: preferences, open_server=NoServer) == 0
    gc.collect()  # Tcl は作ったスレッドで片付ける。後のテストの監視のスレッドに任せると落ちることがある
    assert counts == [[1, 2, 3], *[[0, 0, 1]] * 3]
    assert labels == [
        ["ファイル", "ツール", "ヘルプ"],
        ["監視を停止", "データフォルダを開く", "記録を読み直す", "今すぐバックアップ", "設定", "終了"],
        ["OBS・スマホ向けページを開く", "成果をツイート", "曲名認識の改善に協力する…"],
        ["使い方", "不具合を報告", "更新を確認", "バージョン情報"],
        "F5", "監視を開始", "監視を停止"]
    assert marks == [True, True, True, False, True, True, False, False]
    assert "データフォルダはまだありません" in logs[0]
    assert desktop.folders == [] and not (tmp_path / "out").exists()
    assert notes == ["自己ベストなし", "1 件。スコアの種類: 通常"]
    assert seen[0][-1] == "3" and "1" not in seen[0]
    assert seen[1:] == [
        True, False, True, False, True, form, ("架空のウィンドウ", "別のウィンドウ 2"), "保存先フォルダを指定してください", False,
        form, False]
    assert (desktop.language_settings, desktop.manuals, desktop.streams) == (1, 1, 1)
    assert streams == ["disabled", "normal", (True, False), (False, False), (True, True)]
    assert tabs == [["記録", "OBS・スマホ表示", "更新と通信", "開発者向け"], "記録", "記録", True, "OBS・スマホ表示"]
    assert looks == [(True, True, *looks[0][2:])] * 4  # どのタブでも「保存」が見え、大きさは変わらない
    assert preferences.load() == replace(
        form, save_images=True, import_bests=False, stream=True, stream_lan=False, stream_keys=True, key_layout="XCNM")


def texts(widget):
    """widget の中のラベルやボタンの文字。"""
    found = [str(widget.cget("text"))] if "text" in widget.keys() else []
    return found + [text for child in widget.winfo_children() for text in texts(child)]


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_the_window_is_settled_before_a_dialog_can_open():
    """表示の知らせが残ったままダイアログを開くと、Tk がダイアログを隠したままにすることがある。"""
    from donderfolio.adapters.gui.window import TkWindow

    window = TkWindow()
    try:
        late = []
        for name in ("<Map>", "<Visibility>"):
            window._root.bind(name, lambda event, name=name: str(event.widget) == "." and late.append(name))
        window._root.update()
        assert window._root.winfo_ismapped() and late == []
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_empty_fields_show_hints_that_are_not_values(tmp_path, preferences):
    from donderfolio.adapters.gui.hint_entry import HintEntry
    from donderfolio.adapters.gui.window import TkWindow

    window = TkWindow()
    try:
        presenter = Presenter(window, FakeMonitor(), FakeDesktop(), lambda: NOW, preferences,
                              FakeUpdates(), FakeInstaller())
        form = replace(preferences.default, updates_asked=True)
        presenter.open(form)
        window._settings.invoke()
        window._root.update()
        dialog = window._dialog
        assert {
            "リザルトを画像保存", "選曲画面から自己ベストを自動で取り込む", "OBS・スマホ向けの表示ページを使う", "入力表示を使用する",
            STREAM_LAN_TEXT,
            "起動時に更新をチェック", "監視対象のウィンドウ名", "一覧を取得", "難易度表", "楽曲リスト", "認識用データ",
            "バックアップ先フォルダ", "リザルト画像も含める", "監視を止めたときに自動で書き出す", BACKUP_NOTE,
        } <= set(texts(dialog.window))
        charts, backup, songs, templates = entries = [
            entry for page in dialog.pages.values() for entry in page.winfo_children()
            if isinstance(entry, HintEntry)]
        assert [entry.hint.cget("text") for entry in entries] == [
            "使わない", "使わない", "標準の楽曲リスト", "標準の認識用データ"]
        for entry, tab in zip(entries, [SettingsTab.RECORDING] * 2 + [SettingsTab.DEVELOPER] * 2, strict=True):
            dialog.show_tab(tab)
            window._root.update()
            assert entry.hint.winfo_ismapped() and entry.get() == ""
        assert dialog.form() == form

        dialog.window.focus_force()
        songs.hint.event_generate("<Button-1>")
        window._root.update()
        assert str(window._root.tk.call("focus", "-lastfor", dialog.window)) == str(songs)  # そのまま入力できる
        songs.insert(0, "a")
        assert songs.hint.winfo_manager() == "" and dialog.form().songs == "a"
        songs.delete(0, "end")
        assert songs.hint.winfo_manager() == "place"
        dialog._chart_table.set("b")  # 「参照…」で選んだとき
        assert charts.hint.winfo_manager() == "" and templates.hint.winfo_manager() == "place"
        dialog._chart_table.set("")

        backup.insert(0, form.folder)  # 保存先と同じ
        dialog.show_tab(SettingsTab.UPDATES)
        dialog.save.invoke()
        assert dialog.is_open() and "選べません" in dialog.message.cget("text")
        assert dialog.tabs.tab("current", "text") == SettingsTab.RECORDING
        backup.delete(0, "end")

        dialog.save.invoke()
        assert not dialog.is_open()
        saved = preferences.load()
        assert (saved.chart_table, saved.songs, saved.templates, saved.backup_folder) == ("", "", "", "")
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_the_condition_for_images_is_chosen_only_when_used(tmp_path, preferences):
    from donderfolio.adapters.gui.window import TkWindow

    window = TkWindow()
    try:
        presenter = Presenter(window, FakeMonitor(), FakeDesktop(), lambda: NOW, preferences,
                              FakeUpdates(), FakeInstaller())
        presenter.open(replace(preferences.default, updates_asked=True))
        window._settings.invoke()
        dialog = window._dialog
        assert {"毎回", "更新したときだけ", "ベストスコア", "王冠"} <= set(texts(dialog.pages[SettingsTab.RECORDING]))

        def usable():
            return [part.instate(["!disabled"]) for part in (
                dialog.save_always, dialog.save_updated, dialog.save_best, dialog.save_crown)]

        assert usable() == [True, True, False, False]
        dialog.save_updated.invoke()
        assert usable() == [True] * 4
        assert dialog.save_best.instate(["selected"]) and dialog.save_crown.instate(["selected"])
        dialog.save_images.invoke()
        assert usable() == [False] * 4
        dialog.save_images.invoke()
        dialog.save_best.invoke()
        dialog.save_crown.invoke()
        dialog.save.invoke()
        assert dialog.is_open() and "「ベストスコア」か「王冠」" in dialog.message.cget("text")
        dialog.save_crown.invoke()
        dialog.save.invoke()
        assert not dialog.is_open()
        saved = preferences.load()
        assert (saved.save_images, saved.save_images_updated, saved.save_images_best, saved.save_images_crown) == (
            True, True, False, True)
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_the_scene_for_keys_is_chosen_only_when_used(tmp_path, preferences):
    from donderfolio.adapters.gui.window import TkWindow

    window = TkWindow()
    try:
        # 表示ページをオンにして保存するので、FakePages を渡す。省くと本物のサーバのスレッドが残り、pytest が終わらない
        presenter = Presenter(window, FakeMonitor(), FakeDesktop(), lambda: NOW, preferences,
                              FakeUpdates(), FakeInstaller(), pages=FakePages())
        presenter.open(replace(preferences.default, updates_asked=True))
        window._settings.invoke()
        dialog = window._dialog

        def usable():
            return [part.instate(["!disabled"]) for part in dialog.scenes.values()]

        assert usable() == [False] * 3
        dialog.stream.invoke()
        assert usable() == [False] * 3
        dialog.keys.invoke()
        assert usable() == [True] * 3 and dialog.form().stream_keys_when == KeyScene.PLAYING
        dialog.scenes[KeyScene.ALWAYS].invoke()
        assert dialog.form().stream_keys_when == KeyScene.ALWAYS
        dialog.keys.invoke()  # 外すと「プレイ中だけ」に戻る
        assert usable() == [False] * 3 and dialog.form().stream_keys_when == KeyScene.PLAYING
        dialog.keys.invoke()
        dialog.scenes[KeyScene.FRONT].invoke()
        dialog.save.invoke()
        assert not dialog.is_open()
        assert preferences.load().settings().stream_keys_when is KeyScene.FRONT
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_the_screenshot_key_and_sound_are_chosen_only_when_used(tmp_path, preferences):
    from donderfolio.adapters.gui.window import TkWindow

    window = TkWindow()
    try:
        presenter = Presenter(window, FakeMonitor(), FakeDesktop(), lambda: NOW, preferences,
                              FakeUpdates(), FakeInstaller())
        presenter.open(replace(preferences.default, updates_asked=True))
        window._settings.invoke()
        dialog = window._dialog
        assert {"キーを押したときにスクリーンショットを保存", "保存したときに音を鳴らす（配信に音が入る場合があります）"} <= set(
            texts(dialog.pages[SettingsTab.RECORDING]))
        assert window._root.tk.splitlist(dialog.screenshot_key.cget("values")) == tuple(f"F{number}" for number in range(1, 12))
        choices = (dialog.screenshot_key, dialog.screenshot_sound)
        for used in (False, True, False, True):
            assert dialog.form().screenshot is used
            assert [choice.instate(["!disabled"]) for choice in choices] == [used, used]
            assert dialog.screenshot_key.instate(["readonly"])
            dialog.screenshot.invoke()
        dialog.screenshot.invoke()
        dialog.screenshot_key.set("F9")
        dialog.screenshot_sound.invoke()
        dialog.save.invoke()
        assert not dialog.is_open()
        saved = preferences.load()
        assert (saved.screenshot, saved.screenshot_key, saved.screenshot_sound) == (True, "F9", False)
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
@pytest.mark.parametrize("version, shown",[("1.2.3", "バージョン 1.2.3"), (None, "バージョン 不明")])
def test_the_version_is_shown_without_monitoring(monkeypatch, version, shown):
    from donderfolio.adapters.gui import dialog
    from donderfolio.adapters.gui.window import TkWindow

    monkeypatch.setattr(dialog, "installed_version", lambda: version)
    window = TkWindow()
    try:
        presenter = Presenter(window, FakeMonitor(), FakeDesktop(), lambda: NOW, SimpleNamespace(),
                              FakeUpdates(), FakeInstaller())
        presenter.open(Form("out", updates_asked=True))
        window._settings.invoke()
        label, save = window._dialog.version, window._dialog.save
        deadline = time.monotonic() + LIMIT
        window._root.update()
        while not label.winfo_ismapped() and time.monotonic() < deadline:  # 混んでいると、出るまでに間がある
            time.sleep(0.002)
            window._root.update()
        assert label.cget("text") == shown and label.winfo_ismapped()
        assert label.winfo_rootx() + label.winfo_width() <= save.winfo_rootx()  # ボタンに重ならない
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける
