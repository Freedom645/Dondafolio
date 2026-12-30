"""記録と画像を、選んだフォルダへ書き出す。スレッドは実際に動かし、待つときは必ず上限を付ける。"""
import json
import shutil
import sqlite3
import threading
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from donderfolio.adapters import backup, store
from donderfolio.adapters.backup import THREAD_NAME, BackupPlan, BackupRunner, back_up, check_target
from donderfolio.adapters.files import PLAYS_COLUMNS, append_play
from donderfolio.adapters.gui.preferences import Form, Preferences
from donderfolio.adapters.gui.presenter import CLOSING, Presenter, SettingsTab
from donderfolio.adapters.gui.records import read_records
from donderfolio.adapters.monitor import BestImported, MonitorStatus, ResultRecorded, StatusChanged
from donderfolio.adapters.recorder import DATABASE, result_payload
from donderfolio.adapters.settings import InputError
from donderfolio.adapters.store import Store, check_snapshot, count_records
from donderfolio.domain.game_best import GameBest
from tests.test_gui import LIMIT, NOW, FakeInstaller, FakeMonitor, FakePages, FakeUpdates, FakeWindow
from tests.test_tweet import record
from tests.test_watch_record import FULL

AT = datetime(2026, 12, 4, 12)


def never():
    return False


def always():
    return True


@pytest.fixture
def folder(tmp_path):
    """履歴 2 件、plays.tsv 2 行、画像 2 枚と、写さないファイルのある保存先。"""
    made = tmp_path / "data"
    fill(made, 2)
    (made / "shots").mkdir()
    for name in ("1.png", "2.png", "3.png.tmp"):
        (made / "shots" / name).write_bytes(name.encode())
    for name in ("state.txt", "result.json", "playing.json", "settings.json"):
        (made / name).write_text("x", encoding="utf-8")
    (made / "logs").mkdir()
    (made / "logs" / "a.log").write_text("x", encoding="utf-8")
    return made


@pytest.fixture
def target(tmp_path):
    made = tmp_path / "backup"
    made.mkdir()
    return made


@pytest.fixture(autouse=True)
def no_threads_are_left():
    yield
    for thread in threading.enumerate():
        if thread.name == THREAD_NAME:
            thread.join(LIMIT)
            assert not thread.is_alive()


def fill(folder, count):
    folder.mkdir(exist_ok=True)
    record(folder, AT, *[FULL] * count)
    for _ in range(count):
        append_play(folder / "plays.tsv", result_payload(FULL, AT))


def contents(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def plan(folder, target, images=True):
    return BackupPlan(folder, target, images)


def test_only_records_and_images_are_written(folder, target):
    before = contents(folder)
    assert back_up(plan(folder, target), never) == "バックアップを保存: 記録 2 件、新しい画像 2 枚"
    assert set(contents(target)) == {DATABASE, "plays.tsv", "shots/1.png", "shots/2.png"}
    assert contents(target)["plays.tsv"] == before["plays.tsv"]
    assert contents(folder) == before
    check_snapshot(target / DATABASE)


def test_images_can_be_left_out(folder, target):
    assert back_up(plan(folder, target, images=False), never) == "バックアップを保存: 記録 2 件"
    assert set(contents(target)) == {DATABASE, "plays.tsv"}


def test_only_new_images_are_written_and_nothing_is_deleted(folder, target, monkeypatch):
    back_up(plan(folder, target), never)
    (folder / "shots" / "1.png").unlink()
    (folder / "shots" / "4.png").write_bytes(b"4")
    (target / "memo.txt").write_text("x", encoding="utf-8")
    written = []
    write = backup.write_bytes_atomic
    monkeypatch.setattr(backup, "write_bytes_atomic", lambda path, *rest: (written.append(path.name), write(path, *rest)))
    assert "新しい画像 1 枚" in back_up(plan(folder, target), never)
    assert written == [DATABASE, "plays.tsv", "4.png"]
    assert set(contents(target)) == {
        DATABASE, "plays.tsv", "memo.txt", "shots/1.png", "shots/2.png", "shots/4.png"}


def test_the_backup_shows_the_same_records(folder, target, tmp_path):
    with closing(Store(folder / DATABASE)) as opened:
        opened.set_shot(1, "shots/1.png")
    back_up(plan(folder, target), never)
    restored = shutil.copytree(target, tmp_path / "new")
    old, new = read_records(folder, 500), read_records(restored, 500)
    assert len(new.plays) == 2 and new.bests and new.shots[-1] == "shots/1.png"
    assert (new.plays, new.bests, new.scores, new.shots) == (old.plays, old.bests, old.scores, old.shots)


def test_a_database_that_is_being_written_is_copied_whole(folder, target):
    ended, failures = threading.Event(), []

    def write():
        try:
            while not ended.is_set():
                record(folder, AT, FULL)
        except Exception as error:
            failures.append(error)

    writer = threading.Thread(target=write)
    writer.start()
    try:
        counts = []
        for _ in range(10):
            back_up(plan(folder, target, images=False), never)
            check_snapshot(target / DATABASE)
            counts.append(count_records((target / DATABASE).read_bytes()).plays)
    finally:
        ended.set()
        writer.join(LIMIT)
    assert not failures and counts == sorted(counts) and counts[0] >= 2


def test_an_uncommitted_change_is_not_copied(folder, target):
    with closing(sqlite3.connect(folder / DATABASE)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("DELETE FROM play")
        back_up(plan(folder, target), never)
        writer.rollback()
    assert count_records((target / DATABASE).read_bytes()).plays == 2


def test_a_locked_database_does_not_wait_forever(folder, target, monkeypatch):
    connect = sqlite3.connect
    with closing(connect(folder / DATABASE)) as writer:
        writer.execute("BEGIN EXCLUSIVE")
        monkeypatch.setattr(store, "COPY_SECONDS", 0)
        monkeypatch.setattr(store.sqlite3, "connect", lambda path: connect(path, timeout=0))
        with pytest.raises(OSError, match="使用中"):
            back_up(plan(folder, target), never)
    assert contents(target) == {}


def broken(folder):
    (folder / DATABASE).write_bytes(b"x" * 5000)


def emptied(folder):
    (folder / DATABASE).unlink()
    Store(folder / DATABASE).close()


def missing(folder):
    (folder / DATABASE).unlink()


def fewer(folder):
    (folder / DATABASE).unlink()
    record(folder, AT, FULL)


@pytest.mark.parametrize(("change", "reason"), [
    (broken, "not a database"), (emptied, "空です"), (missing, "手元に記録がありません"),
    (fewer, "手元の記録がバックアップより少ない.*手元 1 件、バックアップ 2 件")])
def test_worse_records_never_replace_the_backup(folder, target, change, reason):
    back_up(plan(folder, target), never)
    before = contents(target)
    change(folder)
    (folder / "plays.tsv").write_text("x", encoding="utf-8")
    (folder / "shots" / "4.png").write_bytes(b"4")
    with pytest.raises((InputError, OSError, sqlite3.Error), match=reason):
        back_up(plan(folder, target), never)
    assert contents(target) == before


def test_an_empty_folder_is_not_backed_up_the_first_time(tmp_path, target):
    (tmp_path / "data").mkdir()
    with pytest.raises(InputError):
        back_up(plan(tmp_path / "data", target), never)
    assert contents(target) == {} and list((tmp_path / "data").iterdir()) == []


def test_imported_bests_are_records_too(tmp_path, target):
    """プレイが無くても、取り込んだ自己ベストを、始めたばかりの記録で消さない。取り消しただけなら書き出せる。"""
    folders = [tmp_path / name for name in ("old", "new")]
    for folder, scores in zip(folders, ((500000, 600000), (700000,)), strict=True):
        with closing(Store(folder / DATABASE)) as opened:
            for score in scores:
                opened.import_game_best(1, 3, GameBest("通常", score))
    old, new = folders
    back_up(plan(old, target), never)
    before = contents(target)
    with pytest.raises(InputError, match="少ない"):
        back_up(plan(new, target), never)
    assert contents(target) == before
    with closing(Store(old / DATABASE)) as opened:
        opened.forget_game_best(1, 3, "通常", lambda rows: None)
    back_up(plan(old, target), never)
    assert contents(target) != before


def test_an_unreadable_backup_is_kept(folder, target):
    (target / DATABASE).write_bytes(b"x" * 5000)
    before = contents(target)
    with pytest.raises(InputError, match="確かめられない"):
        back_up(plan(folder, target), never)
    assert contents(target) == before


def test_a_shorter_play_file_does_not_replace_the_backup(folder, target):
    back_up(plan(folder, target), never)
    before = contents(target)["plays.tsv"]
    (folder / "plays.tsv").write_text("\t".join(PLAYS_COLUMNS) + "\n", encoding="utf-8")
    assert "plays.tsv は、バックアップより行が少ない" in back_up(plan(folder, target), never)
    assert contents(target)["plays.tsv"] == before
    (folder / "plays.tsv").unlink()
    back_up(plan(folder, target), never)
    assert contents(target)["plays.tsv"] == before


@pytest.mark.parametrize("failing", [DATABASE, "plays.tsv", "4.png"])
@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_a_failure_on_the_way_keeps_the_previous_file(folder, target, monkeypatch, failing, step):
    back_up(plan(folder, target), never)
    before = contents(target)
    fill(folder, 1)
    (folder / "shots" / "4.png").write_bytes(b"4")
    write = backup.write_bytes_atomic

    def fail(*args):
        raise OSError("わざと")

    def write_until(path, *rest):
        with monkeypatch.context() as patch:
            if path.name == failing:
                patch.setattr(f"donderfolio.adapters.files.{'os.fsync' if step == 'fsync' else '_replace'}", fail)
            write(path, *rest)

    monkeypatch.setattr(backup, "write_bytes_atomic", write_until)
    with pytest.raises(OSError, match="わざと"):
        back_up(plan(folder, target), never)
    after = contents(target)
    assert set(after) == set(before) and after.get(failing) == before.get(failing)


def test_a_damaged_copy_does_not_replace_the_backup(folder, target, monkeypatch):
    back_up(plan(folder, target), never)
    before = contents(target)
    snapshot = backup.read_snapshot

    def damaged(path):
        data, counts = snapshot(path)
        return data[:len(data) // 2], counts

    monkeypatch.setattr(backup, "read_snapshot", damaged)
    with pytest.raises(OSError, match="壊れています"):
        back_up(plan(folder, target), never)
    assert contents(target) == before


def test_an_unreadable_image_does_not_stop_the_others(folder, target, monkeypatch):
    read = backup.Path.read_bytes

    def fail(path):
        if path == folder / "shots" / "1.png":
            raise PermissionError("わざと")
        return read(path)

    with monkeypatch.context() as patch:
        patch.setattr(backup.Path, "read_bytes", fail)
        text = back_up(plan(folder, target), never)
    assert "新しい画像 1 枚。読み込めない画像が 1 枚" in text and (target / "shots" / "2.png").exists()


def test_stopping_ends_after_the_current_file(folder, target):
    assert "途中で終了: 記録 2 件。" in back_up(plan(folder, target), always)
    assert set(contents(target)) == {DATABASE}
    answers = iter([False, False, True])
    assert "新しい画像 1 枚。残りは" in back_up(plan(folder, target), lambda: next(answers))
    assert set(contents(target)) == {DATABASE, "plays.tsv", "shots/1.png"}
    assert "新しい画像 1 枚" in back_up(plan(folder, target), never)
    assert (target / "shots" / "2.png").exists()


def test_the_same_folder_and_its_inside_cannot_be_chosen(folder, tmp_path):
    before = contents(folder)
    (folder / "inside").mkdir()
    for place in (folder, folder / "inside", folder / "shots" / ".." / "inside", tmp_path / "x" / ".." / "data"):
        with pytest.raises(ValueError, match="選べません"):
            check_target(folder, place)
        with pytest.raises(InputError, match="選べません"):
            back_up(plan(folder, place), never)
    assert contents(folder) == before
    check_target(folder, tmp_path)
    check_target(folder, tmp_path / "data2")


def test_a_missing_target_is_not_made(folder, tmp_path):
    with pytest.raises(InputError, match="バックアップ先フォルダがありません"):
        back_up(plan(folder, tmp_path / "none"), never)
    assert not (tmp_path / "none").exists()


# ---- 設定 ----

def test_nothing_is_written_with_the_settings_of_the_previous_version(tmp_path):
    preferences = Preferences(tmp_path / "settings.json", Form(str(tmp_path / "data")))
    (tmp_path / "settings.json").write_text(json.dumps({"save_images": False}), encoding="utf-8")
    form = preferences.load()
    assert (form.backup_folder, form.backup_images, form.backup_auto, form.backup()) == ("", True, True, None)
    form = Form(str(tmp_path / "data"), backup_folder=str(tmp_path / "b"), backup_images=False, backup_auto=False)
    preferences.save(form)
    assert preferences.load() == form
    assert form.backup() == BackupPlan(tmp_path / "data", tmp_path / "b", False)


# ---- アプリ ----

class App:
    def __init__(self, form, runner=None):
        self.window, self.monitor = FakeWindow(), FakeMonitor()
        Presenter(self.window, self.monitor, SimpleNamespace(can_share=lambda: False), lambda: NOW,
                  SimpleNamespace(save=lambda form: None), FakeUpdates(), FakeInstaller(), pages=FakePages(),
                  backup=runner).open(form)

    def happen(self, *events):
        self.monitor.events = [StatusChanged(event) if isinstance(event, MonitorStatus) else event for event in events]
        self.window.tick()

    def lines(self):
        return [line for line in self.window.log if "バックアップ" in line]


class FakeRunner:
    def __init__(self):
        self.running, self.result, self.done = False, None, []

    def start(self, asked):
        assert not self.running
        self.running = True
        self.done.append(asked)

    def stop(self):
        self.done.append("stop")

    def take(self):
        result, self.result = self.result, None
        self.running = self.running and result is None
        return result


@pytest.fixture
def form(folder, target):
    return Form(str(folder), updates_asked=True, backup_folder=str(target))


RESULT = ResultRecorded(result_payload(FULL, AT))
RUNNING, STOPPED = MonitorStatus.RUNNING, MonitorStatus.STOPPED


@pytest.mark.parametrize(("event", "changes", "expected"), [
    (RESULT, {}, 1), (BestImported("x"), {}, 1), (None, {}, 0),
    (RESULT, {"backup_auto": False}, 0), (RESULT, {"backup_folder": ""}, 0)])
def test_it_starts_by_itself_only_after_something_was_recorded(form, event, changes, expected):
    form, runner = replace(form, **changes), FakeRunner()
    app = App(form, runner)
    app.happen(RUNNING, *filter(None, [event]))
    assert runner.done == []  # 監視中は書き出さない
    app.happen(STOPPED)
    assert runner.done == [form.backup()] * expected
    runner.result = "終わり"
    app.window.tick()
    app.happen(RUNNING)
    app.happen(STOPPED)
    assert len(runner.done) == expected  # 記録の無い監視の後には、繰り返さない


def test_the_menu_writes_at_any_time_while_stopped(form):
    runner = FakeRunner()
    app = App(replace(form, backup_auto=False), runner)
    app.happen(RUNNING)
    app.window.actions.back_up()
    assert not app.window.controls.backup and runner.done == []
    app.happen(STOPPED)
    app.window.actions.back_up()
    app.window.actions.back_up()  # 書き出している間は、始め直さない
    assert len(runner.done) == 1 and not app.window.controls.backup
    assert app.window.controls.reasons["backup"] == "バックアップしています"
    runner.result = "終わり"
    app.window.tick()
    assert app.window.controls.backup and app.window.log[-1].endswith(" 終わり")


def test_a_folder_that_cannot_be_used_is_refused(form, folder):
    app = App(form, FakeRunner())
    app.window.actions.open_settings()
    app.window.actions.apply_settings(replace(form, backup_folder=str(folder / "shots")))
    assert "選べません" in app.window.message and app.window.tab == SettingsTab.RECORDING
    assert app.window.dialog is not None


@pytest.fixture
def blocked(monkeypatch):
    """SQLite を書く所で止まる。release を set すると進む。"""
    entered, release = threading.Event(), threading.Event()
    write = backup.write_bytes_atomic

    def wait(path, *rest):
        entered.set()
        assert release.wait(LIMIT)
        write(path, *rest)

    monkeypatch.setattr(backup, "write_bytes_atomic", wait)
    yield SimpleNamespace(entered=entered, release=release)
    release.set()


def test_monitoring_starts_at_once_and_the_rest_is_left(form, target, blocked):
    app = App(form)
    app.window.actions.back_up()
    assert blocked.entered.wait(LIMIT)
    app.window.actions.start()  # 書き出しは進めないので、待つ作りなら戻らない
    assert len(app.monitor.started) == 1
    app.happen(RUNNING)
    blocked.release.set()
    app.window.wait_until(app.lines)
    assert set(contents(target)) == {DATABASE}
    assert "途中で終了" in app.lines()[0]


def test_closing_waits_for_the_current_file(form, target, blocked):
    app = App(form)
    app.window.actions.back_up()
    assert blocked.entered.wait(LIMIT)
    app.window.actions.close()
    app.happen(STOPPED)
    assert (app.window.closed, app.window.status) == (0, CLOSING)
    blocked.release.set()
    app.window.wait_until(lambda: app.window.closed)
    assert set(contents(target)) == {DATABASE}


def test_closing_while_monitoring_still_writes_the_records(form, folder, target):
    app = App(form)
    app.happen(RUNNING, RESULT)
    app.window.actions.close()
    app.happen(STOPPED)
    app.window.wait_until(lambda: app.window.closed)
    assert set(contents(target)) == {DATABASE}
    # ウィンドウは閉じたので、結果はファイルでも読める
    assert "途中で終了: 記録 2 件" in (folder / "logs" / f"{NOW:%Y-%m-%d}.log").read_text(encoding="utf-8")


def test_success_and_failure_are_one_line(form, folder, target):
    app = App(form)
    app.window.actions.back_up()
    app.window.wait_until(app.lines)
    assert app.lines() == [f"{NOW:%Y-%m-%d %H:%M:%S} バックアップを保存: 記録 2 件、新しい画像 2 枚"]
    missing(folder)
    app.window.actions.back_up()
    app.window.wait_until(lambda: len(app.lines()) == 2)
    assert app.lines()[1].endswith("バックアップできません: 手元に記録がありません")


def test_an_unexpected_error_does_not_leave_it_running(folder, target, monkeypatch):
    def fail(*args):
        raise RuntimeError("わざと")

    monkeypatch.setattr(backup, "back_up", fail)
    runner = BackupRunner(lambda: NOW)
    runner.start(plan(folder, target))
    [thread] = [thread for thread in threading.enumerate() if thread.name == THREAD_NAME] or [None]
    if thread:
        thread.join(LIMIT)
    assert runner.take() == "バックアップに失敗: RuntimeError: わざと" and not runner.running
