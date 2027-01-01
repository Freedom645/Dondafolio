"""アプリの入れ替えを、一時フォルダの小さな偽のアプリで確かめる。本物の exe での確認は release/smoke.py。"""
import hashlib
import io
import subprocess
import sys
import threading
import time
import zipfile

import pytest

from donderfolio.adapters import update_apply
from donderfolio.adapters.program import separate_environment
from donderfolio.adapters.update_apply import (
    LOCK,
    MANIFEST,
    OLD,
    READY,
    RESULT,
    STARTING,
    UPDATER,
    WORK,
    CannotRestoreError,
    apply_update,
    clean,
    finish_update,
    own_parts,
    run_updater,
    take_result,
)
from donderfolio.adapters.update_install import (
    Downloading,
    InstallCancelled,
    InstallFailed,
    Preparing,
    ReadyToClose,
    UpdateInstaller,
)
from donderfolio.domain.release import Release, Version

LIMIT = 30  # 待つ上限（秒）
USER = {"data/plays.tsv": "記録", "settings.json": "{}", "records/plays.tsv": "別の保存先", "メモ.txt": "利用者のメモ"}


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(update_apply, "MOVE_LIMIT", 0.05)
    monkeypatch.setattr(update_apply, "PAUSE", 0.002)


def write(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")


def app_files(version, *extra):
    files = {name: version for name in ("Donderfolio.exe", "_internal/a.dll", "_internal/sub/b.dll", "README.txt", *extra)}
    return {**files, MANIFEST: "\n".join([*files, MANIFEST]) + "\n"}


def read(folder):
    """更新で使うフォルダのほかの、すべてのファイルの中身。"""
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in folder.rglob("*") if path.is_file() and WORK not in path.parts}


OLD_APP, NEW_APP = app_files("1", "licenses/old.txt"), app_files("2", "docs/new.txt")


@pytest.fixture
def root(tmp_path):
    """前のバージョンのアプリに、利用者のファイルがあり、新しいバージョンを展開したところ。"""
    root = tmp_path / "架空の アプリ"
    write(root, {**OLD_APP, **USER})
    write(root / WORK / READY, NEW_APP)
    return root


class App:
    """開いたアプリの代わり。opens なら、ウィンドウが開いたことを伝える。"""

    def __init__(self, root, opens=True, code=None):
        self.code, self.killed = code, False
        if opens:
            (root / WORK / STARTING).unlink(missing_ok=True)

    def poll(self):
        return self.code

    def kill(self):
        self.killed, self.code = True, 1

    def wait(self):
        return self.code


def test_only_the_parts_are_replaced(root):
    started = []
    assert apply_update(root, "2.0.0", lambda: started.append(read(root)) or App(root))
    assert started == [{**NEW_APP, **USER}] and read(root) == {**NEW_APP, **USER}
    assert take_result(root) == "バージョン 2.0.0 に更新しました"
    assert take_result(root) == ""


@pytest.mark.parametrize("code", [0, 1])
def test_a_version_that_does_not_open_is_undone(root, code):
    apps = [App(root, opens=False, code=code), App(root)]
    assert not apply_update(root, "2.0.0", lambda: apps.pop(0))
    assert apps == [] and read(root) == {**OLD_APP, **USER}
    assert take_result(root) == (
        "更新できなかったため、前のバージョンのまま起動しました: 新しいバージョンが起動しませんでした")


def test_a_version_that_hangs_is_ended_and_undone(root, monkeypatch):
    monkeypatch.setattr(update_apply, "START_LIMIT", 0.02)
    apps = [hanging := App(root, opens=False), App(root)]
    assert not apply_update(root, "2.0.0", lambda: apps.pop(0))
    assert hanging.killed and read(root) == {**OLD_APP, **USER}


def fail_to_move(monkeypatch, *names, error=PermissionError):
    """names の名前を持つものを、行き先が何であれ動かせなくする。"""
    rename = update_apply.os.rename

    def refuse(source, target):
        if any((source.parent.name, source.name) == name for name in names):
            raise error(13, "わざと")
        rename(source, target)

    monkeypatch.setattr(update_apply.os, "rename", refuse)


def test_nothing_changes_while_another_window_is_open(root, monkeypatch):
    fail_to_move(monkeypatch, (root.name, "_internal"))
    seen = []
    assert not apply_update(root, "2.0.0", lambda: seen.append(read(root)) or App(root))
    assert seen == [{**OLD_APP, **USER}] and "ほかの Donderfolio を閉じてください" in take_result(root)


@pytest.mark.parametrize("name", [(None, "README.txt"), (READY, "README.txt"), (READY, "docs"), (READY, "_internal")])
def test_a_failure_on_the_way_is_undone(root, monkeypatch, name):
    fail_to_move(monkeypatch, (name[0] or root.name, name[1]))
    assert not apply_update(root, "2.0.0", lambda: App(root))
    assert read(root) == {**OLD_APP, **USER} and "わざと" in take_result(root)


def test_a_part_in_use_for_a_moment_is_waited_for(root, monkeypatch):
    monkeypatch.setattr(update_apply, "MOVE_LIMIT", LIMIT)
    rename, failures = update_apply.os.rename, [PermissionError(13, "わざと")] * 3

    def sometimes(source, target):
        if failures:
            raise failures.pop()
        rename(source, target)

    monkeypatch.setattr(update_apply.os, "rename", sometimes)
    assert apply_update(root, "2.0.0", lambda: App(root)) and read(root) == {**NEW_APP, **USER}


def test_what_to_do_is_told_when_it_cannot_be_undone(root, monkeypatch):
    fail_to_move(monkeypatch, (READY, "README.txt"), (OLD, "_internal"))
    with pytest.raises(CannotRestoreError, match="移すと元に戻ります"):
        apply_update(root, "2.0.0", lambda: App(root))
    assert (root / WORK / OLD / "_internal/a.dll").read_text(encoding="utf-8") == "1"
    assert USER.items() <= read(root).items()


@pytest.mark.parametrize("name", ["_internal/plays.tsv", "licenses/records/shots/1.png"])
def test_files_of_the_user_among_the_parts_stop_the_update(root, name):
    write(root, {name: "記録"})
    assert not apply_update(root, "2.0.0", lambda: App(root))
    assert read(root) == {**OLD_APP, **USER, name: "記録"} and name in take_result(root)


def test_a_file_of_the_user_is_not_replaced_by_a_new_part(root):
    write(root, {"docs/new.txt": "利用者のファイル"})
    assert not apply_update(root, "2.0.0", lambda: App(root))
    assert read(root) == {**OLD_APP, **USER, "docs/new.txt": "利用者のファイル"}


@pytest.mark.parametrize("text", ["", "\n", "../x\n", "a\\b\n", "C:x\n", f"{WORK}/x\n"])
def test_a_wrong_list_of_parts_is_refused(tmp_path, text):
    write(tmp_path, {MANIFEST: text})
    with pytest.raises(OSError, match="正しくありません"):
        own_parts(tmp_path)


def test_a_missing_list_of_parts_is_refused(tmp_path):
    with pytest.raises(OSError, match="一覧がありません"):
        own_parts(tmp_path)


@pytest.mark.parametrize("orders", ["", "stop\n"])
def test_nothing_happens_without_the_order(root, orders):
    answers = io.StringIO()
    assert run_updater(root, "2.0.0", io.StringIO(orders), answers, pytest.fail, pytest.fail) == 2
    assert answers.getvalue() == "ready 2.0.0\n" and read(root) == {**OLD_APP, **USER}


def test_the_updater_waits_for_the_app_to_close(root):
    class Orders(io.StringIO):
        def read(self):
            assert read(root) == {**OLD_APP, **USER}  # まだ何も変えていない
            return super().read()

    assert run_updater(root, "2.0.0", Orders("go\n"), io.StringIO(), lambda: App(root), pytest.fail) == 0
    assert read(root) == {**NEW_APP, **USER}


def test_an_app_that_cannot_be_opened_again_is_told(root):
    def launch():
        raise OSError("わざと")

    told = []
    assert run_updater(root, "2.0.0", io.StringIO("go\n"), io.StringIO(), launch, told.append) == 1
    assert "自分で開き直してください" in told[0] and read(root) == {**OLD_APP, **USER}


def wait_until(done):
    deadline = time.monotonic() + LIMIT
    while not done():
        assert time.monotonic() < deadline
        time.sleep(0.002)


def test_the_new_app_cleans_up_what_the_update_used(root):
    write(root / WORK, {STARTING: "", RESULT: "x", f"{OLD}/README.txt": "1"})
    finish_update(root)
    wait_until(lambda: not (root / WORK).exists())
    assert read(root) == {**OLD_APP, **USER}
    finish_update(root)  # 更新していなければ何もしない


def test_unknown_files_are_not_cleaned_up(root):
    write(root / WORK, {"メモ.txt": "x"})
    assert clean(root / WORK, 0)
    assert [path.name for path in (root / WORK).iterdir()] == ["メモ.txt"]


@pytest.mark.skipif(sys.platform != "win32", reason="開いているファイルを消せないのは Windows だけ")
def test_an_update_on_the_way_is_not_cleaned_up(root):
    with (root / WORK / LOCK).open("a"):
        assert not clean(root / WORK, 0)
        assert (root / WORK / READY / "README.txt").exists()
    assert clean(root / WORK, 0)


# ここから下は、ダウンロードから、入れ替えを頼むまで。入れ替えるプログラムは小さな Python で代わりをする

ANSWER = "import sys; print({!r}, flush=True); sys.stdin.readline() == 'go\\n' and open({!r}, 'w').close()"


class Installing:
    def __init__(self, root, files=NEW_APP, answer="ready 2.0.0", download=None, keep=None, **changes):
        (root / WORK).exists() and clean(root / WORK, 0)
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as package:
            for name, text in files.items():
                package.writestr(name, text)
        self.body = packed.getvalue()
        self.root, self.answer, self.asked, self.ordered = root, answer, [], root.parent / "ordered"
        self.release = Release(Version(2, 0, 0), False, "", len(self.body), hashlib.sha256(self.body).hexdigest())
        for name, value in changes.items():
            object.__setattr__(self.release, name, value)
        self.events, self.updaters = [], []
        self.installer = UpdateInstaller(root, download or self.download, self.start_updater)
        self.installer.start(self.release, keep)

    def download(self, tag, size_limit, write_part):
        self.asked.append((tag, size_limit))
        for start in range(0, len(self.body), 500):
            write_part(self.body[start:start + 500])

    def start_updater(self, root):
        assert (root / WORK / UPDATER / "Donderfolio.exe").read_text(encoding="utf-8") == "2"
        self.updaters.append(subprocess.Popen(
            [sys.executable, "-c", ANSWER.format(self.answer, str(self.ordered))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
        return self.updaters[-1]

    def wait_for(self, kind):
        def arrived():
            self.events += self.installer.take_events()
            return any(isinstance(event, kind) for event in self.events)

        wait_until(arrived)
        return self.events[-1]


def test_a_new_version_is_prepared_and_handed_over(root):
    run = Installing(root)
    run.wait_for(ReadyToClose)
    size = len(run.body)
    assert run.asked == [("v2.0.0", size)]
    assert run.events[0] == Downloading(0, size) and run.events[-3:] == [Downloading(size, size), Preparing(), ReadyToClose()]
    assert read(root) == {**OLD_APP, **USER} and not run.ordered.exists()
    assert run.installer.hand_over()
    assert run.updaters[0].wait(LIMIT) == 0 and run.ordered.exists()
    run.updaters[0].communicate()
    assert {path.name for path in (root / WORK).iterdir()} == {UPDATER, READY, LOCK}


def refuse(version, size_limit, write_part):
    raise OSError("わざと")


@pytest.mark.parametrize(("changes", "reason"), [
    ({"sha256": "0" * 64}, "壊れています"),
    ({"sha256": ""}, "確かめるための情報がありません"),
    ({"size": 0}, "確かめるための情報がありません"),
    ({"size": 10**12}, "確かめるための情報がありません"),
    ({"size": 3}, "壊れています"),
    ({"download": refuse}, "わざと"),
    ({"answer": "ready 1.0.0"}, "動作しませんでした"),
    ({"answer": ""}, "動作しませんでした"),
    ({"files": {"Donderfolio.exe": "2"}}, "一覧がありません"),
    ({"files": {**NEW_APP, "data/plays.tsv": "x"}}, "中身が正しくありません"),
])
def test_a_wrong_package_changes_nothing(root, changes, reason):
    run = Installing(root, **changes)
    failure = run.wait_for(InstallFailed)
    assert reason in failure.reason
    assert read(root) == {**OLD_APP, **USER} and not (root / WORK).exists() and not run.ordered.exists()
    assert all(updater.poll() is not None for updater in run.updaters)


def test_a_file_that_is_not_a_zip_changes_nothing(root):
    body = b"x" * 100
    run = Installing(root, download=lambda version, limit, write_part: write_part(body), size=100,
                     sha256=hashlib.sha256(body).hexdigest())
    assert "展開できません" in run.wait_for(InstallFailed).reason
    assert not (root / WORK).exists()


def test_files_of_the_user_are_found_before_downloading(root):
    write(root, {"_internal/plays.tsv": "記録"})
    run = Installing(root)
    assert "_internal/plays.tsv" in run.wait_for(InstallFailed).reason and run.asked == []


@pytest.mark.skipif(sys.platform != "win32", reason="開いているファイルを消せないのは Windows だけ")
def test_two_updates_do_not_run_at_once(root):
    clean(root / WORK, 0)
    (root / WORK).mkdir()
    with (root / WORK / LOCK).open("a"):
        run = Installing(root)
        assert "ほかの更新の途中" in run.wait_for(InstallFailed).reason and run.asked == []


def test_a_download_can_be_cancelled(root):
    started, resume = threading.Event(), threading.Event()

    def slow(version, size_limit, write_part):
        started.set()
        assert resume.wait(LIMIT)
        write_part(b"x")
        pytest.fail("止まらなかった")

    run = Installing(root, download=slow)
    assert started.wait(LIMIT)
    run.installer.cancel()
    resume.set()
    run.wait_for(InstallCancelled)
    assert read(root) == {**OLD_APP, **USER} and not (root / WORK).exists()


def test_cancelling_at_the_last_moment_does_not_replace(root):
    run = Installing(root)
    run.wait_for(ReadyToClose)
    run.installer.cancel()
    assert not run.installer.hand_over()
    run.wait_for(InstallCancelled)
    assert run.updaters[0].poll() is not None and not run.ordered.exists() and not (root / WORK).exists()


# ここから下は、開発者向けの、確認用への更新と、正式版に戻す入れ替え

COMMIT, OTHER = "0123456789" * 4, "abcdef0123" * 4
COMMIT_FILE = "_internal/donderfolio/build-commit.txt"


def trial_files(commit):
    """番号が同じでも、コミットの違うアプリ。"""
    return {**app_files("2", COMMIT_FILE), COMMIT_FILE: f"{commit}\n"}


@pytest.mark.parametrize("version", ["1.0.0", "2.0.0"])  # 番号は、動かすまで分からない。今と同じこともある
def test_a_preview_is_told_by_its_commit(root, version):
    write(root, trial_files(OTHER))
    (root / MANIFEST).write_text("\n".join({*trial_files(OTHER), *OLD_APP}), encoding="utf-8")
    run = Installing(root, trial_files(COMMIT), f"ready {version}", version=None, commit=COMMIT)
    run.wait_for(ReadyToClose)
    assert run.asked == [("preview", len(run.body))] and run.installer.hand_over()
    run.updaters[0].communicate(timeout=LIMIT)
    assert apply_update(root, version, lambda: App(root))
    assert read(root) == {**trial_files(COMMIT), **USER}


@pytest.mark.parametrize(("files", "answer", "reason"), [
    (trial_files(OTHER), "ready 2.0.0", "コミットが、GitHub の示すものと違います"),  # 調べた後に差し替わった
    (NEW_APP, "ready 2.0.0", "コミットが、GitHub の示すものと違います"),
    (trial_files(COMMIT), "ready ", "動作しませんでした"),
    (trial_files(COMMIT), "2.0.0", "動作しませんでした"),
])
def test_a_wrong_preview_changes_nothing(root, files, answer, reason):
    run = Installing(root, files, answer, version=None, commit=COMMIT)
    assert reason in run.wait_for(InstallFailed).reason
    assert read(root) == {**OLD_APP, **USER} and not (root / WORK).exists()


def test_a_smaller_number_can_be_installed(root):
    run = Installing(root, answer="ready 0.9.0", version=Version(0, 9, 0))
    run.wait_for(ReadyToClose)
    assert run.asked[0][0] == "v0.9.0" and run.installer.hand_over()
    run.updaters[0].communicate(timeout=LIMIT)
    assert apply_update(root, "0.9.0", lambda: App(root))
    assert read(root) == {**NEW_APP, **USER} and take_result(root) == "バージョン 0.9.0 に更新しました"


def test_copies_are_kept_before_handing_over(root):
    kept = []
    run = Installing(root, keep=lambda place: kept.append((place, read(place))))
    run.wait_for(ReadyToClose)
    assert kept == [(root, {**OLD_APP, **USER})] and not run.ordered.exists()
    run.installer.cancel()
    run.wait_for(InstallCancelled)


def test_nothing_is_replaced_without_copies(root):
    def fail(place):
        raise OSError("写せない")

    run = Installing(root, keep=fail)
    assert run.wait_for(InstallFailed).reason == "写せない" and ReadyToClose() not in run.events
    assert read(root) == {**OLD_APP, **USER} and not (root / WORK).exists() and not run.ordered.exists()
    assert run.updaters[0].poll() is not None


def test_the_places_of_the_old_parts_are_not_passed_on(monkeypatch):
    for name in ("_PYI_ARCHIVE_FILE", "_MEIPASS2", "TCL_LIBRARY", "TK_LIBRARY"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("KEPT", "x")
    environment = separate_environment()
    assert environment["KEPT"] == "x" and environment["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert not any(name.startswith(("_PYI", "_MEI", "TCL_", "TK_")) for name in environment)
