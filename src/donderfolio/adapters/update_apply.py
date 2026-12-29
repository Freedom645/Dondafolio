"""アプリの部品を新しいバージョンに入れ替える。順番と約束は docs/release.md。

前のアプリが閉じた後に、新しいバージョンの Donderfolio-cli.exe（0.7.0 までの版からは Dondafolio-cli.exe）が run_updater で行う。
前のバージョンとやり取りするので、フォルダとファイルの名前、ready と go の合図は、後のバージョンでも変えない。
"""
import contextlib
import os
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, TextIO

from .program import GUI_EXE, OLD_GUI_EXE

WORK = "_update"  # アプリのフォルダの中の、更新の間だけ使うフォルダ
UPDATER = "updater"  # 新しいバージョン。入れ替えを行うプログラムとして動かす
READY = "ready"  # 新しいバージョン。アプリのフォルダへ移す
OLD = "old"  # 前のバージョンの部品
FAILED = "failed"  # 元に戻すときに外した、新しいバージョンの部品
PACKAGE_FILE = "package.zip"
RESULT = "result.txt"  # 次に開いたアプリがログに出す文
STARTING = "starting"  # 入れ替えた後、アプリが開いたら消すファイル
LOCK = "lock"  # 使っている間は開いたままにする。Windows では、その間は消せない
CONTENTS = (UPDATER, READY, OLD, FAILED, PACKAGE_FILE, RESULT, STARTING)

CORE = "_internal"  # アプリが動いている間は動かせない
MANIFEST = f"{CORE}/files.txt"  # 配布した部品の一覧。release/build.py が作る

RENAMED = f"。アプリの名前が {GUI_EXE} に変わりました。ショートカットは作り直してください"

MOVE_LIMIT = 20  # 前のアプリの終わりや、ウイルス対策ソフトの検査を待つ上限（秒）
START_LIMIT = 120  # 新しいアプリが開くのを待つ上限（秒）
CLEAN_LIMIT = 60  # 入れ替えを行ったプログラムの終わりを待つ上限（秒）
PAUSE = 0.1


class StartedApp(Protocol):
    def poll(self) -> int | None: ...

    def kill(self) -> None: ...

    def wait(self) -> int: ...


class CannotRestoreError(Exception):
    """前のバージョンに戻せなかった。"""


def own_parts(folder: Path) -> set[str]:
    """folder の直下にある、配布した部品の名前。

    部品のフォルダに、配布していないファイル（利用者が置いたものなど）が混ざっていれば OSError。入れ替えで失わせないため。
    """
    try:
        files = set((folder / MANIFEST).read_text(encoding="utf-8").splitlines())
    except FileNotFoundError as error:
        raise OSError(f"アプリの部品の一覧がありません: {folder / MANIFEST}") from error
    parts = {file.split("/")[0] for file in files}
    if not parts or any(name in ("", ".", "..") or set(name) & set('\\:') for name in parts) or WORK in parts:
        raise OSError(f"アプリの部品の一覧が正しくありません: {folder / MANIFEST}")
    for name in sorted(parts):
        for path in (folder / name).rglob("*"):
            if not path.is_dir() and (file := path.relative_to(folder).as_posix()) not in files:
                raise OSError(f"アプリの部品のフォルダに、ほかのファイルがあります。別の場所へ移してください: {file}")
    return parts


def run_updater(
    root: Path, version: str, orders: TextIO, answers: TextIO, launch: Callable[[], StartedApp],
    show_error: Callable[[str], None],
) -> int:
    """前のアプリに動けることを伝え、閉じるのを待って入れ替える。終了コードを返す。

    orders に go が届かずに終われば、取りやめられたので何も変えない。
    """
    with (root / WORK / LOCK).open("a"):
        print(f"ready {version}", file=answers, flush=True)
        if orders.readline().strip() != "go":
            return 2
        orders.read()  # 前のアプリが終わると、向こうの端が閉じる
        try:
            return 0 if apply_update(root, version, launch) else 1
        except CannotRestoreError as error:
            show_error(str(error))
        except OSError as error:  # 前のバージョンに戻したが、開けなかった
            show_error(f"更新できなかったため、前のバージョンに戻しました。自分で開き直してください。\n\n{error.strerror or error}")
        return 1


def apply_update(root: Path, version: str, launch: Callable[[], StartedApp]) -> bool:
    """入れ替えて開く。できなければ、前のバージョンに戻して開き、False。戻せなければ CannotRestoreError。"""
    work = root / WORK
    removed: list[str] = []
    added: list[str] = []
    try:
        old, new = own_parts(root), own_parts(work / READY)
        if taken := sorted(name for name in new - old if (root / name).exists()):
            raise OSError(f"新しい部品と同じ名前のファイルがあります。別の場所へ移してください: {taken[0]}")
        # CORE を最初に動かす。ほかの Donderfolio が開いていれば、何も変えないうちに失敗する
        for name in sorted(old, key=lambda name: (name != CORE, name)):
            if (root / name).exists():
                _move(root / name, work / OLD / name)
                removed.append(name)
        for name in sorted(new):
            _move(work / READY / name, root / name)
            added.append(name)
        _tell(work, f"バージョン {version} に更新しました{RENAMED if OLD_GUI_EXE in removed else ''}")
        _start(work, launch)
    except OSError as error:
        reason = _explain(error, untouched=not removed)
        _restore(root, removed, added, reason)
        _tell(work, f"更新できなかったため、前のバージョンのまま起動しました: {reason}")
        launch()
        return False
    return True


def _explain(error: OSError, *, untouched: bool) -> str:
    if untouched and isinstance(error, PermissionError):
        return "アプリの部品が使用中です。ほかの Donderfolio を閉じてください"
    return error.strerror or str(error)


def _restore(root: Path, removed: list[str], added: list[str], reason: str) -> None:
    work = root / WORK
    try:
        for name in added:
            _move(root / name, work / FAILED / name)
        for name in removed:
            _move(work / OLD / name, root / name)
    except OSError as error:
        raise CannotRestoreError(
            f"更新に失敗し、前のバージョンに戻せませんでした。\n\n{work / OLD} の中身を、{root} へ移すと元に戻ります。"
            f"記録と設定は残っています。\n\n理由: {reason}\n戻せない理由: {error.strerror or error}") from error


def _start(work: Path, launch: Callable[[], StartedApp]) -> None:
    """開いて、ウィンドウが出るまで待つ。出なければ終わらせて OSError。"""
    mark = work / STARTING
    mark.touch()
    app = launch()
    deadline = time.monotonic() + START_LIMIT
    while mark.exists():
        ended = app.poll() is not None
        if ended and not mark.exists():  # 開いた後、すぐに閉じられた
            return
        if ended or time.monotonic() > deadline:
            if not ended:
                app.kill()
                app.wait()
            mark.unlink(missing_ok=True)
            raise OSError("新しいバージョンが起動しませんでした")
        time.sleep(PAUSE)


def _move(source: Path, target: Path) -> None:
    """名前を変えて移す。使用中なら、しばらく待ってやり直す。"""
    target.parent.mkdir(exist_ok=True)
    deadline = time.monotonic() + MOVE_LIMIT
    while True:
        try:
            os.rename(source, target)
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
        time.sleep(PAUSE)


def _tell(work: Path, text: str) -> None:
    with contextlib.suppress(OSError):  # 知らせる文を書けなくても、入れ替えの結果は変えない
        (work / RESULT).write_text(text, encoding="utf-8")


def take_result(root: Path) -> str:
    """前の更新の結果。一度読んだら消す。無ければ空。"""
    path = root / WORK / RESULT
    try:
        text = path.read_text(encoding="utf-8")
        path.unlink()
    except (OSError, ValueError):
        return ""
    return text


def finish_update(root: Path) -> None:
    """アプリが開いたことを入れ替えのプログラムに伝え、更新で使ったものを片付け始める。待たない。"""
    work = root / WORK
    if work.is_dir():
        with contextlib.suppress(OSError):
            (work / STARTING).unlink(missing_ok=True)
        threading.Thread(target=clean, args=(work, CLEAN_LIMIT), name="donderfolio-clean", daemon=True).start()


def clean(work: Path, limit: float) -> bool:
    """work を片付ける。使用中なら、limit 秒まで待つ。更新で作ったものだけを消し、ほかのファイルは残す。"""
    deadline = time.monotonic() + limit
    while True:
        try:
            (work / LOCK).unlink(missing_ok=True)  # 更新の途中なら、ここで失敗する
            for name in CONTENTS:
                path = work / name
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
        except OSError:
            if time.monotonic() > deadline:
                return False
            time.sleep(PAUSE)
            continue
        with contextlib.suppress(OSError):
            work.rmdir()
        return True
