"""新しいバージョンの確認で、いつ問い合わせ、いつ知らせるか。"""
import gc
import json
import sys
from dataclasses import replace
from datetime import datetime

import pytest

from donderfolio.adapters import program
from donderfolio.adapters.cli import main
from donderfolio.adapters.gui import presenter
from donderfolio.adapters.gui.preferences import Form, Preferences
from donderfolio.adapters.gui.presenter import AboutView, Presenter
from donderfolio.adapters.monitor import MonitorStatus, StatusChanged
from donderfolio.adapters.update_install import (
    Downloading,
    InstallCancelled,
    InstallFailed,
    Preparing,
    ReadyToClose,
    UpdateInstaller,
)
from donderfolio.adapters.updates import CheckFailed, NoUpdate, UpdateFound
from donderfolio.domain.release import Release, Version
from tests.test_gui import ALL_OFF, FakeInstaller, FakeMonitor, FakeUpdates, FakeWindow
from tests.test_watch import FakeDesktop

NOW = datetime(2026, 1, 2, 3, 4, 5)
STAMP = "2026-01-02 03:04:05 "
NEW = Release(Version(0, 2, 0), True, "- 変更 1\r\n- 変更 2")
SHOWN = (NEW, FakeUpdates.current, True)


class App:
    """saved の設定で開いた GUI。given は、コマンドの引数で渡されて、保存していない値。"""

    def __init__(self, place, saved=None, **given):
        self.preferences = Preferences(place / "app" / "settings.json", Form(str(place / "documents")))
        if saved:
            self.preferences.save(replace(self.preferences.default, **saved))
        self.window, self.monitor, self.updates, self.desktop = FakeWindow(), FakeMonitor(), FakeUpdates(), FakeDesktop()
        self.installer = FakeInstaller()
        Presenter(
            self.window, self.monitor, self.desktop, lambda: NOW, self.preferences, self.updates, self.installer,
        ).open(replace(self.preferences.load(), **given))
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
    assert app.window.updates == [(newer, FakeUpdates.current, True)]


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


@pytest.mark.parametrize(("outcome", "message"), [
    (NoUpdate(), "新しいバージョンはありません（現在のバージョン: 0.1.0）"), (CheckFailed("わざと"), "更新を確認できません: わざと")])
@pytest.mark.parametrize("status", [MonitorStatus.STOPPED, MonitorStatus.RUNNING])
@pytest.mark.parametrize("saved", [{"updates_asked": True}, AGREED])  # 起動時の確認が終わる前に押しても、答える
def test_the_menu_answers_once_in_a_dialog(tmp_path, outcome, message, status, saved):
    app = App(tmp_path, saved)
    app.change(status)
    app.actions.check_updates()
    assert app.window.check == "更新を確認中…"
    app.receive(outcome)
    app.window.tick()
    assert app.window.check == message and app.window.checks == ["更新を確認中…", message]
    assert app.window.updates == []


def test_the_menu_shows_only_the_update_when_found(tmp_path):
    app = App(tmp_path, {"updates_asked": True, "skipped_version": "0.2.0"})
    app.actions.check_updates()
    app.receive(UpdateFound(NEW))
    app.window.tick()
    assert app.window.updates == [SHOWN]
    assert app.window.check is None and app.window.checks == ["更新を確認中…"]


def test_an_update_found_from_the_menu_waits_for_the_end_of_monitoring(tmp_path):
    app = App(tmp_path, {"updates_asked": True})
    app.change(MonitorStatus.RUNNING)
    app.actions.check_updates()
    app.receive(UpdateFound(NEW))
    assert app.window.check is None and app.window.updates == []
    assert app.window.log == [f"{STAMP}新しいバージョンがあります: 0.2.0"]
    app.change(MonitorStatus.STOPPED)
    app.window.tick()
    assert app.window.updates == [SHOWN]


def test_the_answer_appears_where_the_user_is_now(tmp_path):
    message = "新しいバージョンはありません（現在のバージョン: 0.1.0）"
    app = App(tmp_path, {"updates_asked": True})
    app.actions.open_settings()
    app.actions.check_updates()
    assert app.window.checks == []
    app.window.dialog = None  # 結果が出る前に、設定を閉じた
    app.receive(NoUpdate())
    assert app.window.checks == [message]

    app = App(tmp_path, {"updates_asked": True})
    app.actions.check_updates()
    app.actions.open_settings()
    app.receive(NoUpdate())
    assert app.window.message == message and app.window.check is None and app.window.checks == ["更新を確認中…"]


def test_updates_are_not_checked_while_installing_or_closing(tmp_path):
    app = installing(tmp_path)
    started = app.updates.started
    app.actions.check_updates()
    app.actions.close()
    app.actions.check_updates()
    assert app.window.checks == [] and app.updates.started == started


@pytest.mark.parametrize("version", ["0.1.0", None])
def test_the_report_form_gets_only_the_version(tmp_path, monkeypatch, version):
    monkeypatch.setattr(presenter, "installed_version", lambda: version)
    app = App(tmp_path, {"updates_asked": True})
    assert app.desktop.reports == []
    app.actions.open_report_form()
    assert app.desktop.reports == [version] and app.window.log == []


def test_pages_that_cannot_open_are_explained(tmp_path, monkeypatch):
    def fail(version):
        raise OSError("わざと")

    monkeypatch.setattr(presenter, "installed_version", lambda: "0.1.0")
    app = App(tmp_path, {"updates_asked": True})
    app.desktop.open_report_form = app.desktop.open_release = fail
    app.actions.open_report_form()
    app.actions.open_release_notes()
    assert app.window.log == [f"{STAMP}不具合を報告するフォームを開けません: わざと", f"{STAMP}リリースノートを開けません: わざと"]


@pytest.mark.parametrize(("version", "released", "view"), [
    ("0.1.0", "2026-01-02", AboutView(("Donderfolio", "バージョン 0.1.0", "リリース日 2026-01-02"), True)),
    ("0.1.0", None, AboutView(("Donderfolio", "バージョン 0.1.0"), True)),
    (None, None, AboutView(("Donderfolio", "バージョン 不明"), False))])
def test_the_version_and_its_date_are_shown(tmp_path, monkeypatch, version, released, view):
    monkeypatch.setattr(presenter, "installed_version", lambda: version)
    monkeypatch.setattr(presenter, "release_date", lambda: released)
    app = App(tmp_path, {"updates_asked": True})
    app.actions.open_about()
    assert app.window.about == view and app.updates.started == 0
    app.actions.open_release_notes()
    assert app.desktop.releases == ([version] if version else [])


def test_a_trial_build_shows_its_commit_instead_of_the_date(tmp_path, monkeypatch):
    monkeypatch.setattr(program, "__file__", str(tmp_path / "adapters" / "program.py"))
    (tmp_path / program.BUILD_COMMIT).write_text("0123456789abcdef\n", encoding="utf-8")
    assert program.build_commit() is None  # Python から動かしている
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(presenter, "installed_version", lambda: "0.1.0")
    monkeypatch.setattr(presenter, "release_date", lambda: "2026-01-02")
    app = App(tmp_path, {"updates_asked": True})
    app.actions.open_about()
    assert app.window.about.lines == ("Donderfolio", "バージョン 0.1.0", "公開前の確認用 0123456")
    (tmp_path / program.BUILD_COMMIT).unlink()
    assert program.build_commit() is None


@pytest.mark.parametrize(("text", "shown"), [
    ("2026-01-02\n", "2026-01-02"), ("", None), ("未公開\n", None), ("2026-13-02\n", None), (None, None)])
def test_the_date_is_read_only_from_the_distributed_app(tmp_path, monkeypatch, text, shown):
    monkeypatch.setattr(program, "__file__", str(tmp_path / "adapters" / "program.py"))
    if text is not None:
        (tmp_path / program.RELEASE_DATE).write_text(text, encoding="utf-8")
    assert program.release_date() is None  # Python から動かしている
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert program.release_date() == shown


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


def installing(tmp_path):
    app = App(tmp_path, AGREED)
    app.receive(UpdateFound(NEW))
    app.window.log.clear()
    app.actions.install_update(NEW)
    return app


def advance(app, *events):
    app.installer.events = list(events)
    app.window.tick()


def test_the_app_closes_only_after_the_new_version_is_ready(tmp_path):
    app = installing(tmp_path)
    assert app.installer.done == [NEW] and app.window.controls == ALL_OFF
    app.actions.start()
    app.actions.open_settings()
    assert app.monitor.started == [] and app.window.dialog is None  # 更新の途中で監視を始めない
    advance(app, Downloading(0, 58 * 2**20), Downloading(23 * 2**20, 58 * 2**20), Preparing())
    assert app.window.progress == ["ダウンロード中… 0 / 58 MB", "ダウンロード中… 23 / 58 MB", "更新の準備中…"]
    assert app.window.closed == 0
    advance(app, ReadyToClose())
    assert app.installer.done == [NEW, "hand_over"] and app.window.closed == 1


def test_a_failed_update_leaves_the_app_usable(tmp_path):
    app = installing(tmp_path)
    advance(app, InstallFailed("わざと"))
    assert app.window.failure == "更新できませんでした。アプリは元のままです。\nわざと"
    assert app.window.log[-1] == f"{STAMP}更新に失敗: わざと" and app.window.controls.start
    app.actions.install_update(NEW)
    assert app.installer.done == [NEW, NEW]


def test_an_update_can_be_cancelled(tmp_path):
    app = installing(tmp_path)
    app.actions.cancel_update()
    assert app.installer.done == [NEW, "cancel"] and app.window.controls == ALL_OFF  # 片付くまで待つ
    advance(app, InstallCancelled())
    assert app.window.updates_closed == 1 and app.window.controls.start and app.window.closed == 0


def test_the_app_stays_open_when_cancelled_at_the_last_moment(tmp_path):
    app = installing(tmp_path)
    app.installer.accepts = False
    app.actions.cancel_update()
    advance(app, ReadyToClose(), InstallCancelled())
    assert app.window.closed == 0 and app.window.controls.start


def test_closing_the_app_cancels_the_update(tmp_path):
    app = installing(tmp_path)
    app.actions.close()
    app.change(MonitorStatus.STOPPED)
    assert app.installer.done == [NEW, "cancel"] and app.window.closed == 1


def test_an_update_does_not_start_while_monitoring(tmp_path):
    app = App(tmp_path, AGREED)
    app.change(MonitorStatus.RUNNING)
    app.actions.install_update(NEW)
    assert app.installer.done == [] and "監視中は更新できません" in app.window.failure


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_real_update_dialog():
    from donderfolio.adapters.gui.window import TkWindow

    window, done = TkWindow(), []

    class Pressed:
        def __getattr__(self, name):
            return lambda *arguments: done.append((name, *arguments))

    try:
        window.connect(Pressed())
        window.show_update_progress("まだ開いていない")
        window.show_update(NEW, FakeUpdates.current, True)
        dialog = window._update
        assert [button.cget("text") for button in (dialog.later, dialog.skip, dialog.main)] == ["キャンセル", "スキップ", "更新"]
        assert len({button.cget("style") for button in (dialog.later, dialog.skip, dialog.main)}) == 3  # 色で見分ける
        dialog.main.invoke()
        window.show_update_progress("途中")
        assert dialog.message.cget("text") == "途中"
        dialog.dismiss()  # 閉じるボタンも、キャンセルとして扱う
        assert dialog.is_open() and dialog.cancel.instate(["disabled"])
        window.show_update_failure("わざと")
        assert dialog.message.cget("text") == "わざと" and dialog.main.cget("text") == "ダウンロードページを開く"
        assert dialog.main.cget("image")  # ブラウザを開く印
        dialog.main.invoke()
        assert not dialog.is_open()
        window.show_update(NEW, FakeUpdates.current, True)
        window.close_update()
        assert not window._update.is_open()
    finally:
        window.close()
        gc.collect()
    assert done == [("install_update", NEW), ("cancel_update",), ("open_release", NEW.version)]


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_real_check_and_about_dialogs():
    from donderfolio.adapters.gui.window import TkWindow

    window, done = TkWindow(), []

    class Pressed:
        def __getattr__(self, name):
            return lambda *arguments: done.append((name, *arguments))

    def abouts():
        return [child for child in window._root.winfo_children()
                if child.winfo_class() == "Toplevel" and child.title() == "バージョン情報"]

    def widgets(parent, kind):
        return [found for child in parent.winfo_children()
                for found in ([child] if child.winfo_class() == kind else widgets(child, kind))]

    try:
        window.connect(Pressed())
        assert not window.is_settings_open()
        window.close_update_check()  # まだ開いていない
        window.show_update_check("途中")
        dialog = window._check
        window.show_update_check("結果")
        assert window._check is dialog and dialog.message.cget("text") == "結果"
        dialog.done.invoke()
        assert not dialog.is_open()
        window.show_update_check("次の結果")  # 閉じた後でも、結果は出る
        assert window._check.is_open() and window._check.message.cget("text") == "次の結果"
        window.close_update_check()
        assert not window._check.is_open()

        for lines, notes in ((("名前", "版", "日付"), True), (("名前", "版"), False)):
            window.show_about(AboutView(lines, notes))
            [about] = abouts()
            assert [label.cget("text") for label in widgets(about, "TLabel")] == list(lines)
            button, close = widgets(about, "TButton")
            assert button.instate(["!disabled"]) is notes and button.cget("image")  # ブラウザを開く印
            button.invoke()  # 押せないときは、何も起きない
            if not notes:
                close.invoke()
            assert abouts() == []
    finally:
        window.close()
        gc.collect()
    assert done == [("open_release_notes",)]


def test_only_the_distributed_app_can_replace_itself():
    assert not UpdateInstaller(None, print).available


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_real_dialogs(tmp_path):
    from donderfolio.adapters.gui.window import TkWindow

    preferences = Preferences(tmp_path / "settings.json", Form(str(tmp_path / "out")))
    body = json.dumps([{"tag_name": "v99.0.0", "draft": False, "prerelease": True, "body": NEW.notes,
                        "assets": [{"name": "Donderfolio.zip", "state": "uploaded", "size": 1}]}]).encode()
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
            dialog.main.invoke()
            seen.append(str(window._root.grab_current()) == str(settings.window))  # 設定をまた操作できる
            close()

        step(lambda: wait_for("yes", answer))
        return window

    desktop = FakeDesktop()
    assert main(["gui"], desktop, open_window=open_window, open_preferences=lambda: preferences, fetch_releases=fetch) == 0
    gc.collect()  # Tcl は作ったスレッドで片付ける
    assert failures == []
    assert seen == [0, (True, ["• 変更 1", "• 変更 2"]), False, True, True]
    assert desktop.releases == ["99.0.0"] and len(asked) == 2
    assert preferences.load() == replace(preferences.default, **AGREED, skipped_version="99.0.0")
