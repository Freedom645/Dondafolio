"""新しいバージョンの確認で、いつ問い合わせ、いつ知らせるか。"""
import gc
import json
import sys
from dataclasses import replace
from datetime import datetime

import pytest

from dondafolio.adapters.cli import main
from dondafolio.adapters.gui.preferences import Form, Preferences
from dondafolio.adapters.gui.presenter import Presenter
from dondafolio.adapters.monitor import MonitorStatus, StatusChanged
from dondafolio.adapters.updates import CheckFailed, NoUpdate, UpdateFound
from dondafolio.domain.release import Release, Version
from tests.test_gui import FakeMonitor, FakeUpdates, FakeWindow
from tests.test_watch import FakeDesktop

NOW = datetime(2026, 1, 2, 3, 4, 5)
STAMP = "2026-01-02 03:04:05 "
NEW = Release(Version(0, 2, 0), True, "- 変更 1\r\n- 変更 2")
SHOWN = (NEW, FakeUpdates.current)


class App:
    """saved の設定で開いた GUI。given は、コマンドの引数で渡されて、保存していない値。"""

    def __init__(self, place, saved=None, **given):
        self.preferences = Preferences(place / "app" / "settings.json", Form(str(place / "documents")))
        if saved:
            self.preferences.save(replace(self.preferences.default, **saved))
        self.window, self.monitor, self.updates, self.desktop = FakeWindow(), FakeMonitor(), FakeUpdates(), FakeDesktop()
        Presenter(self.window, self.monitor, self.desktop, lambda: NOW, self.preferences, self.updates).open(
            replace(self.preferences.load(), **given))
        self.actions = self.window.actions

    def receive(self, outcome):
        self.updates.outcome = outcome
        self.window.tick()

    def change(self, status):
        self.monitor.events = [StatusChanged(status)]
        self.window.tick()

    def stored(self):
        return json.loads(self.preferences._path.read_text(encoding="utf-8"))


def test_nothing_is_sent_until_the_user_agrees(tmp_path):
    app = App(tmp_path)
    app.window.tick()
    assert (app.window.questions, app.updates.started) == (1, 0)
    assert not app.preferences._path.exists()  # 答えずに閉じたら、次に起動したときにまた尋ねる
    app.actions.answer_about_updates(True)
    assert app.updates.started == 1
    assert app.stored() == {"check_updates": True, "updates_asked": True}
    again = App(tmp_path)
    assert (again.window.questions, again.updates.started) == (0, 1)


def test_refusing_is_remembered(tmp_path):
    App(tmp_path).actions.answer_about_updates(False)
    again = App(tmp_path)
    assert (again.window.questions, again.updates.started) == (0, 0)
    assert again.preferences.load().check_updates is False


def test_an_answer_does_not_save_the_arguments(tmp_path):
    app = App(tmp_path, {"save_images": False}, folder="live", title="架空")
    app.actions.answer_about_updates(True)
    assert app.stored() == {"save_images": False, "check_updates": True, "updates_asked": True}


def test_an_answer_that_cannot_be_saved_is_used_until_the_end(tmp_path):
    app = App(tmp_path)
    app.preferences._path.parent.mkdir()
    app.preferences._path.write_text("x", encoding="utf-8")
    app.actions.answer_about_updates(True)
    assert app.updates.started == 1 and "設定を保存できません（終了するまでは有効）" in app.window.log[0]
    assert app.preferences._path.read_text(encoding="utf-8") == "x"  # 読めないファイルを上書きしない


AGREED = {"check_updates": True, "updates_asked": True}


def test_a_new_version_is_shown_at_the_start(tmp_path):
    app = App(tmp_path, AGREED)
    app.receive(UpdateFound(NEW))
    app.window.tick()
    assert app.window.updates == [SHOWN]
    assert app.window.log == [f"{STAMP}新しいバージョンがあります: 0.2.0"]


def test_no_new_version_is_not_mentioned_at_the_start(tmp_path):
    app = App(tmp_path, AGREED)
    app.receive(NoUpdate())
    assert app.window.updates == [] and app.window.log == []


def test_a_failure_at_the_start_is_only_logged(tmp_path):
    app = App(tmp_path, AGREED)
    app.receive(CheckFailed("わざと"))
    assert app.window.updates == [] and app.window.log == [f"{STAMP}更新を確認できません: わざと"]


@pytest.mark.parametrize("status", [MonitorStatus.STARTING, MonitorStatus.RUNNING, MonitorStatus.STOPPING])
def test_the_game_is_not_covered_while_monitoring(tmp_path, status):
    app = App(tmp_path, AGREED)
    app.change(status)
    app.receive(UpdateFound(NEW))
    assert app.window.updates == [] and len(app.window.log) == 1
    app.change(MonitorStatus.STOPPED)
    app.window.tick()
    assert app.window.updates == [SHOWN]


def test_nothing_is_shown_while_closing(tmp_path):
    app = App(tmp_path, AGREED)
    app.change(MonitorStatus.RUNNING)
    app.actions.close()
    app.receive(UpdateFound(NEW))
    app.change(MonitorStatus.STOPPED)
    assert app.window.updates == [] and app.window.closed == 1


def test_a_skipped_version_is_not_shown_until_a_newer_one(tmp_path):
    App(tmp_path, AGREED).actions.skip_update(NEW.version)
    app = App(tmp_path)
    app.receive(UpdateFound(NEW))
    app.receive(UpdateFound(replace(NEW, version=Version(0, 1, 5))))  # 公開が取りやめになり、古いほうが最新になった
    assert app.window.updates == [] and app.window.log == []
    newer = replace(NEW, version=Version(0, 2, 1))
    app.receive(UpdateFound(newer))
    assert app.window.updates == [(newer, FakeUpdates.current)]


def test_the_button_also_shows_a_skipped_version(tmp_path):
    app = App(tmp_path, {"updates_asked": True, "skipped_version": "0.2.0"})
    app.actions.open_settings()
    app.actions.check_updates()
    assert app.updates.started == 1 and app.window.message == "更新を確認中…"
    app.receive(UpdateFound(NEW))
    assert app.window.updates == [SHOWN] and app.window.message == "新しいバージョンがあります: 0.2.0"


@pytest.mark.parametrize(("outcome", "message"), [
    (NoUpdate(), "新しいバージョンはありません（現在のバージョン: 0.1.0）"), (CheckFailed("わざと"), "更新を確認できません: わざと")])
def test_the_button_always_answers(tmp_path, outcome, message):
    app = App(tmp_path, {"updates_asked": True})
    app.actions.open_settings()
    app.actions.check_updates()
    app.receive(outcome)
    assert app.window.message == message and app.window.updates == []


def test_saving_the_settings_keeps_what_the_dialog_does_not_have(tmp_path):
    app = App(tmp_path)
    app.actions.open_settings()
    form = app.window.dialog
    app.actions.skip_update(NEW.version)  # ダイアログを開いている間に、確認してスキップした
    app.actions.apply_settings(replace(form, check_updates=True))
    assert app.preferences.load() == replace(form, check_updates=True, updates_asked=True, skipped_version="0.2.0")
    assert app.updates.started == 0


def test_the_download_page_is_opened_when_pressed(tmp_path):
    app = App(tmp_path, AGREED)
    app.receive(UpdateFound(NEW))
    assert app.desktop.releases == []
    app.actions.open_release(NEW.version)
    assert app.desktop.releases == ["0.2.0"]


def test_a_download_page_that_cannot_open_is_explained(tmp_path):
    def fail(version):
        raise OSError("わざと")

    app = App(tmp_path, AGREED)
    app.desktop.open_release = fail
    app.actions.open_release(NEW.version)
    assert app.window.log == [f"{STAMP}ダウンロードページを開けません: わざと"]


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_real_dialogs(tmp_path):
    from dondafolio.adapters.gui.window import TkWindow

    preferences = Preferences(tmp_path / "settings.json", Form(str(tmp_path / "out")))
    body = json.dumps([{"tag_name": "v99.0.0", "draft": False, "prerelease": True, "body": NEW.notes,
                        "assets": [{"name": "Dondafolio.zip", "state": "uploaded"}]}]).encode()
    asked, seen, failures = [], [], []

    def fetch():
        asked.append(True)
        return body

    def open_window():
        window = TkWindow()

        def close():
            window._root.tk.call(window._root.protocol("WM_DELETE_WINDOW"))

        def step(act):
            """tkinter は呼び出しの中の例外を外へ出さないので、残しておき、必ず閉じる。"""
            def run():
                try:
                    act()
                except Exception as error:
                    failures.append(error)
                    close()
            window.call_later(10, run)

        def wait_for(button, then, tries=500):
            dialog = window._update
            if hasattr(dialog, button) and dialog.is_open():
                then(dialog)
            else:
                assert tries
                step(lambda: wait_for(button, then, tries - 1))

        def answer(dialog):
            seen.append(len(asked))
            dialog.yes.invoke()
            wait_for("skip", first)

        def first(dialog):
            seen.append((dialog.heading.cget("text").startswith("新しいバージョン 99.0.0（試用版）"),
                         dialog.notes.get("1.0", "end").split("\n")[:2]))
            dialog.skip.invoke()
            seen.append(dialog.is_open())
            window._settings.invoke()
            window._dialog.check.invoke()
            wait_for("skip", second)

        def second(dialog):
            settings = window._dialog
            seen.append(str(window._root.grab_current()) == str(dialog.window))
            dialog.download.invoke()
            seen.append(str(window._root.grab_current()) == str(settings.window))  # 設定をまた操作できる
            close()

        step(lambda: wait_for("yes", answer))
        return window

    desktop = FakeDesktop()
    assert main(["gui"], desktop, open_window=open_window, open_preferences=lambda: preferences, fetch_releases=fetch) == 0
    gc.collect()  # Tcl は作ったスレッドで片付ける
    assert failures == []
    assert seen == [0, (True, ["- 変更 1", "- 変更 2"]), False, True, True]
    assert desktop.releases == ["99.0.0"] and len(asked) == 2
    assert preferences.load() == replace(preferences.default, **AGREED, skipped_version="99.0.0")
