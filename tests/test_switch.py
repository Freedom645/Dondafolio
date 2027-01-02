"""開発者向けの、確認用（preview）への更新と、正式版に戻す操作。入れ替えそのものは test_update_install.py で確かめる。"""
import gc
import json
import shutil
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from donderfolio.adapters import switch_copy
from donderfolio.adapters.files import append_play
from donderfolio.adapters.gui import presenter
from donderfolio.adapters.gui.presenter import PREVIEW_RETRY, SWITCH_TEXTS, SettingsTab, SwitchView
from donderfolio.adapters.gui.records import read_records
from donderfolio.adapters.monitor import MonitorStatus
from donderfolio.adapters.recorder import DATABASE, result_payload
from donderfolio.adapters.switch_copy import COPIES, LIMIT, keep_copies
from donderfolio.adapters.update_install import InstallFailed
from donderfolio.adapters.updates import SwitchFound, SwitchNotFound, SwitchTarget
from donderfolio.domain.release import Release, Version
from tests.test_gui import ALL_OFF, FakeInstaller
from tests.test_gui_updates import NOW, STAMP, App
from tests.test_tweet import record
from tests.test_watch_record import FULL

COMMIT = "0123456789" * 4
PREVIEW = Release(None, True, "", 1, "0" * 64, COMMIT)
OLDER = Release(Version(0, 0, 9), False, "", 1, "0" * 64)
ASKED = {"updates_asked": True, "developer": True}


@pytest.fixture
def user(tmp_path):
    """記録と設定のある、アプリのフォルダ。"""
    root = tmp_path / "架空の アプリ"
    fill(root / "data", 2)
    (root / "settings.json").write_text('{"developer": true}', encoding="utf-8")
    return root


def fill(folder, count):
    folder.mkdir(parents=True, exist_ok=True)
    record(folder, NOW, *[FULL] * count)
    for _ in range(count):
        append_play(folder / "plays.tsv", result_payload(FULL, NOW))


def contents(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def keep(root, now=NOW):
    return keep_copies(root, root / "data", root / "settings.json", now)


def test_records_and_settings_are_copied(user):
    before = contents(user)
    place = keep(user)
    assert place == user / COPIES / "20260102-030405"
    assert set(contents(place)) == {DATABASE, "plays.tsv", "settings.json"}
    assert {name: data for name, data in contents(user).items() if COPIES not in name} == before
    for name in ("plays.tsv", "settings.json"):
        assert (place / name).read_bytes() == before[name if name in before else f"data/{name}"]
    fill(user / "data", 1)  # 更新した後に遊んだ
    assert len(read_records(user / "data", 10).plays) == 3
    for name in (DATABASE, "plays.tsv"):  # 文書に書いた戻し方
        shutil.copy(place / name, user / "data" / name)
    assert len(read_records(user / "data", 10).plays) == 2


def test_files_that_do_not_exist_yet_are_not_needed(tmp_path):
    assert keep(tmp_path) is None and list(tmp_path.iterdir()) == []
    (tmp_path / "settings.json").write_text("{}", encoding="utf-8")
    assert set(contents(keep(tmp_path))) == {"settings.json"}
    assert not (tmp_path / "data").exists()


def break_database(root, monkeypatch):
    (root / "data" / DATABASE).write_bytes(b"x" * 5000)


def break_check(root, monkeypatch):
    def refuse(path):
        raise OSError("壊れています")

    monkeypatch.setattr(switch_copy, "check_snapshot", refuse)


def break_settings(root, monkeypatch):
    (root / "settings.json").unlink()
    (root / "settings.json").mkdir()  # 読めない


@pytest.mark.parametrize("spoil", [break_database, break_check, break_settings])
def test_a_failure_leaves_no_half_copy(user, monkeypatch, spoil):
    first = keep(user)
    before = contents(first)
    spoil(user, monkeypatch)
    with pytest.raises(OSError, match="記録と設定の写しを残せません"):
        keep(user, NOW + timedelta(seconds=1))
    assert [path.name for path in (user / COPIES).iterdir()] == [first.name] and contents(first) == before


def test_a_copy_is_never_overwritten(user):
    before = contents(keep(user))
    with pytest.raises(OSError, match="写しを残せません"):
        keep(user)
    assert contents(user / COPIES / "20260102-030405") == before


def test_only_the_newest_copies_are_left(user):
    (user / COPIES / "メモ").mkdir(parents=True)
    made = [keep(user, NOW + timedelta(days=day)).name for day in range(LIMIT)]
    (user / COPIES / made[0] / "メモ.txt").write_text("利用者のメモ", encoding="utf-8")
    made += [keep(user, NOW + timedelta(days=LIMIT + day)).name for day in range(2)]
    assert contents(user / COPIES / made[0]) == {"メモ.txt": "利用者のメモ".encode()}  # 利用者のファイルは消さない
    assert {path.name for path in (user / COPIES).iterdir()} == {"メモ", made[0], *made[-LIMIT:]}
    early = keep(user, datetime(2020, 1, 1))  # 時計が戻っていても、作ったばかりのものは消さない
    assert set(contents(early)) == {DATABASE, "plays.tsv", "settings.json"}


# ここから下は、ボタンを押してから、入れ替えを始めるまで


@pytest.fixture
def installed(monkeypatch):
    """今のバージョンとコミットを決める。"""
    def install(version, commit):
        monkeypatch.setattr(presenter, "installed_version", lambda: version)
        monkeypatch.setattr(presenter, "build_commit", lambda: commit)

    install("0.1.0", None)
    return install


def opened(tmp_path, target=None, **saved):
    app = App(tmp_path, {**ASKED, **saved})
    app.actions.open_settings()
    if target:
        app.actions.find_switch(target)
    return app


@pytest.mark.parametrize(("commit", "current"), [(None, "正式版"), ("abcdef0", "確認用 abcdef0")])
def test_the_commits_are_shown_before_going_to_the_preview(tmp_path, installed, commit, current):
    installed("0.1.0", commit)
    app = opened(tmp_path)
    assert app.updates.found == [] and app.updates.started == 0  # 開いただけでは通信しない
    app.actions.find_switch(SwitchTarget.PREVIEW)
    assert app.updates.found == [SwitchTarget.PREVIEW] and app.window.message == "確認用（preview）を確認しています…"
    app.receive(SwitchFound(PREVIEW))
    [view] = app.window.switches
    assert view.release == PREVIEW and view.title == "確認用（preview）に更新"
    assert view.versions == f"現在: バージョン 0.1.0（{current}）\n入れ替えた後: 確認用 0123456"
    assert "不具合が含まれる場合" in view.explanation and COPIES in view.explanation
    assert app.installer.done == [] and app.window.updates == [] and app.window.message == ""


def test_the_same_commit_is_not_installed_again(tmp_path, installed):
    installed("0.1.0", COMMIT[:7])
    app = opened(tmp_path, SwitchTarget.PREVIEW)
    app.receive(SwitchFound(PREVIEW))
    assert app.window.switches == [] and app.installer.done == []
    assert app.window.message == "現在のアプリと同じコミット（0123456）のため、入れ替えません"


@pytest.mark.parametrize("version", ["0.1.0", "0.0.9"])  # 小さい番号にも、同じ番号にも戻せる
def test_the_formal_version_is_offered_whatever_its_number(tmp_path, installed, version):
    installed(version, "abcdef0")
    app = opened(tmp_path, SwitchTarget.FORMAL)
    app.receive(SwitchFound(OLDER))
    [view] = app.window.switches
    assert view.versions == f"現在: バージョン {version}（確認用 abcdef0）\n入れ替えた後: バージョン 0.0.9"
    assert "記録を使用できないことがあります" in view.explanation
    app.actions.switch_app(OLDER)
    assert app.installer.done == [OLDER] and app.window.controls == ALL_OFF
    assert app.window.log == [f"{STAMP}バージョン 0.0.9 への更新を開始"]


def test_what_is_used_now_is_copied_before_switching(tmp_path, installed):
    app = opened(tmp_path, SwitchTarget.PREVIEW)
    fill(tmp_path / "documents", 1)
    app.receive(SwitchFound(PREVIEW))
    app.actions.switch_app(PREVIEW)
    place = app.installer.keep(tmp_path / "app")
    assert place.parent == tmp_path / "app" / COPIES
    assert json.loads((place / "settings.json").read_text(encoding="utf-8")) == app.stored() == ASKED
    with closing(sqlite3.connect(place / DATABASE)) as db:
        assert db.execute("SELECT COUNT(*) FROM play").fetchone() == (1,)


def test_the_usual_update_makes_no_copies(tmp_path, installed):
    app = opened(tmp_path)
    app.actions.install_update(OLDER)
    assert app.installer.done == [OLDER] and app.installer.keep is None


@pytest.mark.parametrize(("release", "note"), [(PREVIEW, f"\n{PREVIEW_RETRY}"), (OLDER, "")])
def test_a_failure_says_what_to_do(tmp_path, installed, release, note):
    app = opened(tmp_path)
    app.actions.switch_app(release)
    app.installer.events = [InstallFailed("わざと")]
    app.window.tick()
    assert app.window.failure == f"更新できませんでした。アプリは元のままです。\nわざと{note}"
    assert app.window.controls.start and app.window.closed == 0


def test_a_target_that_is_not_found_is_explained(tmp_path, installed):
    app = opened(tmp_path, SwitchTarget.PREVIEW)
    app.receive(SwitchNotFound(SwitchTarget.PREVIEW, "わざと"))
    assert app.window.message == "確認用（preview）に入れ替えられません: わざと" and app.window.switches == []
    assert app.window.log == [f"{STAMP}{app.window.message}"]


def test_nothing_is_switched_while_monitoring(tmp_path, installed):
    app = opened(tmp_path)
    app.change(MonitorStatus.RUNNING)
    app.actions.find_switch(SwitchTarget.FORMAL)
    assert app.updates.found == [] and app.window.message == "監視中は入れ替えられません"
    app.actions.switch_app(OLDER)
    assert app.installer.done == [] and "監視中は更新できません" in app.window.failure


def test_the_game_is_not_covered_when_monitoring_has_begun(tmp_path, installed):
    for outcome in (SwitchFound(PREVIEW), SwitchNotFound(SwitchTarget.PREVIEW, "わざと")):
        app = opened(tmp_path, SwitchTarget.PREVIEW)
        app.window.dialog = None
        app.change(MonitorStatus.RUNNING)
        app.receive(outcome)
        app.change(MonitorStatus.STOPPED)
        app.window.tick()
        assert app.window.switches == [] and app.window.check is None and len(app.window.log) == 1


def test_only_the_distributed_app_can_be_switched(tmp_path, installed, monkeypatch):
    monkeypatch.setattr("tests.test_gui_updates.FakeInstaller", lambda: FakeInstaller(available=False))
    app = opened(tmp_path, SwitchTarget.PREVIEW)
    assert app.updates.found == [] and app.window.message == "配布版のアプリでのみ使用できます"


def test_the_buttons_are_off_by_default_and_remembered(tmp_path):
    app = App(tmp_path, {"updates_asked": True})
    assert app.preferences.load().developer is False
    app.actions.open_settings()
    app.actions.apply_settings(replace(app.window.dialog, developer=True))
    assert app.preferences.load().developer is True


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_the_real_buttons_and_dialog(tmp_path):
    from donderfolio.adapters.gui.preferences import Form
    from donderfolio.adapters.gui.window import TkWindow

    window, done = TkWindow(), []

    class Pressed:
        def __getattr__(self, name):
            return lambda *arguments: done.append((name, *arguments))

    try:
        window.connect(Pressed())
        window.show_settings(Form(str(tmp_path)))
        settings = window._dialog
        settings.show_tab(SettingsTab.DEVELOPER)
        assert [button.cget("text") for button in settings.switches.values()] == list(SWITCH_TEXTS.values())
        for shown in (False, True, False, True):
            assert settings.form().developer is shown
            assert {button.master.winfo_manager() for button in settings.switches.values()} == {"grid" if shown else ""}
            settings.developer.invoke()
        settings.developer.invoke()
        for button in settings.switches.values():
            button.invoke()
        window.show_switch(SwitchView("題", "今と後", "説明", PREVIEW))
        dialog = window._update
        assert (dialog.versions.cget("text"), dialog.explanation.cget("text")) == ("今と後", "説明")
        dialog.main.invoke()
        window.show_update_progress("途中")
        assert dialog.message.cget("text") == "途中"
        dialog.dismiss()  # 閉じるボタンも、キャンセルとして扱う
        window.show_update_failure("わざと")
        assert dialog.message.cget("text") == "わざと" and dialog.is_open()
        dialog.later.invoke()
        assert not dialog.is_open() and settings.is_open()
        window.show_switch(SwitchView("題", "今と後", "説明", OLDER))
        window.show_update_failure("わざと")
        window._update.main.invoke()
    finally:
        window.close()
        gc.collect()  # Tcl は作ったスレッドで片付ける
    assert done == [
        ("find_switch", SwitchTarget.PREVIEW), ("find_switch", SwitchTarget.FORMAL),
        ("switch_app", PREVIEW), ("cancel_update",), ("open_release", OLDER.version)]
