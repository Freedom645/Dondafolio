"""記録と画像の写しを、利用者が選んだフォルダに書き出す。使い方は docs/gui.md。

バックアップ先のファイルは消さない。通信もしない（同期フォルダを選ぶと、送るのは同期ソフト）。
"""
import contextlib
import os
import queue
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .files import write_bytes_atomic
from .logfile import DailyLog
from .recorder import DATABASE, SHOTS
from .settings import InputError
from .store import check_snapshot, count_records, read_snapshot

THREAD_NAME = "donderfolio-backup"
PLAYS = "plays.tsv"


@dataclass(frozen=True)
class BackupPlan:
    folder: Path  # 保存先
    target: Path  # バックアップ先
    images: bool  # リザルト画像も写す


def check_target(folder: Path, target: Path) -> None:
    """target が保存先 folder と同じか、その中なら ValueError。"""
    source, place = (Path(os.path.normcase(os.path.realpath(path))) for path in (folder, target))
    if place.is_relative_to(source):
        raise ValueError("バックアップ先フォルダには、保存先フォルダとその中のフォルダを選べません")


def back_up(plan: BackupPlan, stopped: Callable[[], bool]) -> str:
    """写して、結果の文を返す。stopped が真になったら、写しているファイルを終えてやめる。始めの 1 つは必ず写す。

    できなければ InputError、OSError、sqlite3.Error のどれか。どのファイルも、写せなければ前のバックアップのまま。
    """
    try:
        check_target(plan.folder, plan.target)
    except ValueError as error:
        raise InputError(str(error)) from error
    if not plan.target.is_dir():  # 作ると、同期フォルダを移した後などに、同期されない所へ書き続けてしまう
        raise InputError("バックアップ先フォルダがありません")
    plays = f"記録 {_copy_database(plan)} 件"
    if stopped():
        return _unfinished(plays)
    notes = [] if _copy_plays(plan) else [f"{PLAYS} は、バックアップより行が少ないため上書きしませんでした"]
    added = unreadable = 0
    for name in _new_images(plan) if plan.images else []:
        if stopped():
            return _unfinished(f"{plays}、新しい画像 {added} 枚")
        try:
            data = (plan.folder / SHOTS / name).read_bytes()
        except OSError:  # 1 枚のために、後の画像を写せなくならないようにする
            unreadable += 1
            continue
        write_verified(plan.target / SHOTS / name, data)
        added += 1
    if unreadable:
        notes.append(f"読み込めない画像が {unreadable} 枚あります")
    done = f"{plays}、新しい画像 {added} 枚" if plan.images else plays
    return "。".join([f"バックアップを保存: {done}", *notes])


def _unfinished(done: str) -> str:
    return f"バックアップを途中で終了: {done}。残りは次のバックアップで写します"


def _copy_database(plan: BackupPlan) -> int:
    """写した履歴の件数を返す。空か、前のバックアップより少なければ InputError。"""
    source, target = plan.folder / DATABASE, plan.target / DATABASE
    if not source.is_file():
        raise InputError("手元に記録がありません")
    data, counts = read_snapshot(source)
    if counts.empty:
        raise InputError("手元の記録が空です")
    if target.exists():
        try:
            before = count_records(target.read_bytes())
        except (OSError, sqlite3.Error) as error:
            raise InputError(f"前のバックアップの {DATABASE} を確かめられないため、上書きしませんでした") from error
        if counts.is_less_than(before):
            raise InputError(
                f"手元の記録がバックアップより少ないため、上書きしませんでした（履歴は手元 {counts.plays} 件、"
                f"バックアップ {before.plays} 件）。バックアップから元に戻すか、別のフォルダを選んでください")
    write_bytes_atomic(target, data, check_snapshot)
    return counts.plays


def _copy_plays(plan: BackupPlan) -> bool:
    """前のバックアップより行が少なければ、写さずに False。"""
    try:
        data = (plan.folder / PLAYS).read_bytes()
    except FileNotFoundError:
        return True
    target = plan.target / PLAYS
    if target.exists() and data.count(b"\n") < target.read_bytes().count(b"\n"):
        return False
    write_verified(target, data)
    return True


def _new_images(plan: BackupPlan) -> list[str]:
    """バックアップにまだ無い画像の名前。古い順。"""
    return sorted(_images(plan.folder / SHOTS) - _images(plan.target / SHOTS))


def _images(folder: Path) -> set[str]:
    try:
        with os.scandir(folder) as entries:
            return {entry.name for entry in entries if entry.name.endswith(".png") and entry.is_file()}
    except FileNotFoundError:
        return set()


def write_verified(path: Path, data: bytes) -> None:
    """一時ファイルに書き、読み直して確かめてから置き換える。できなければ OSError。"""
    def check(tmp: str) -> None:
        if Path(tmp).read_bytes() != data:
            raise OSError(f"{path.name} を正しく書き込めませんでした")

    write_bytes_atomic(path, data, check)


class BackupRunner:
    """back_up を、優先度を下げた別のスレッドで行う。どのメソッドも GUI のスレッドだけで呼び、どれも待たない。"""

    def __init__(self, clock: Callable[[], datetime]) -> None:
        """clock はローカル時刻で、別のスレッドから呼ばれる。"""
        self._clock = clock
        self._results: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._stop = threading.Event()  # 1 回ごとに作り直す
        self.running = False  # 始めてから、take で結果を渡すまで

    def start(self, plan: BackupPlan) -> None:
        """始める。running の間は呼ばない。"""
        self.running = True
        self._stop = threading.Event()
        try:
            # 書き込みの途中で切れないよう、daemon にしない
            threading.Thread(target=self._run, args=(plan, self._stop), name=THREAD_NAME, daemon=False).start()
        except RuntimeError as error:
            self._results.put(f"バックアップできません: {error}")

    def stop(self) -> None:
        """写しているファイルを終えたらやめる合図を出す。何度呼んでもよい。"""
        self._stop.set()

    def take(self) -> str | None:
        """終わったら、結果の 1 行。まだなら None。"""
        try:
            text = self._results.get_nowait()
        except queue.Empty:
            return None
        self.running = False
        return text

    def _run(self, plan: BackupPlan, stop: threading.Event) -> None:
        text = "バックアップできません"
        try:
            from ..infra.threads import lower_priority

            lower_priority()
            text = back_up(plan, stop.is_set)
        except InputError as error:
            text = f"バックアップできません: {error}"
        except (OSError, sqlite3.Error) as error:
            text = f"バックアップに失敗: {getattr(error, 'strerror', None) or error}"
        except Exception as error:
            text = f"バックアップに失敗: {type(error).__name__}: {error}"
        finally:  # 結果を必ず渡さないと、アプリを閉じられない
            with contextlib.suppress(OSError):  # アプリを閉じるときの結果は、ウィンドウでは読めない
                if plan.folder.is_dir():
                    DailyLog(plan.folder, self._clock).write(text)
            self._results.put(text)
