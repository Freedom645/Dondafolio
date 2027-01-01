"""開発者向けの入れ替えの前に、記録と設定の写しを、アプリのフォルダに残す。戻し方は docs/release.md。

更新した後に遊んだ記録を消さないよう、自動では元に戻さない。
"""
import contextlib
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from .backup import PLAYS, write_verified
from .files import write_bytes_atomic
from .gui.preferences import SETTINGS
from .recorder import DATABASE
from .store import check_snapshot, read_snapshot

COPIES = "update-backups"  # アプリのフォルダの中の、写しを置くフォルダ
LIMIT = 5  # 残す写しの数。超えたら古いものから消す
STAMP = "%Y%m%d-%H%M%S"
NAME = re.compile(r"[0-9]{8}-[0-9]{6}")


def keep_copies(root: Path, folder: Path, settings: Path, now: datetime) -> Path | None:
    """保存先 folder の記録と設定ファイルを写し、写したフォルダを返す。まだ無いファイルは写さない。どれも無ければ None。

    写せなければ OSError。そのときは、作りかけの写しを片付け、前の写しは消さない。
    """
    place = root / COPIES / now.strftime(STAMP)
    made = False
    try:
        place.mkdir(parents=True)
        made = True
        copied = [
            _copy_database(folder / DATABASE, place / DATABASE),
            _copy(folder / PLAYS, place / PLAYS),
            _copy(settings, place / SETTINGS),
        ]
    except (OSError, sqlite3.Error) as error:
        if made:
            _remove(place)
        reason = getattr(error, "strerror", None) or error
        raise OSError(f"記録と設定の写しを残せません: {reason}") from error
    if not any(copied):
        _remove(place)
        return None
    _remove_old(place)
    return place


def _copy_database(source: Path, target: Path) -> bool:
    try:
        source.stat()  # 無いまま開くと、空のファイルができる
    except FileNotFoundError:
        return False
    data, _ = read_snapshot(source)
    write_bytes_atomic(target, data, check_snapshot)
    return True


def _copy(source: Path, target: Path) -> bool:
    try:
        data = source.read_bytes()
    except FileNotFoundError:
        return False
    write_verified(target, data)
    return True


def _remove_old(newest: Path) -> None:
    """newest と、ほかの新しいものを合わせて LIMIT 個だけ残す。消せなくても、入れ替えは続ける。"""
    with contextlib.suppress(OSError):
        others = [path for path in newest.parent.iterdir() if NAME.fullmatch(path.name) and path != newest]
        for path in sorted(others, reverse=True)[LIMIT - 1:]:
            _remove(path)


def _remove(place: Path) -> None:
    """写したファイルだけを消す。利用者が置いたファイルがあれば、フォルダは残る。"""
    with contextlib.suppress(OSError):
        for name in (DATABASE, PLAYS, SETTINGS):
            for path in (place / name, place / f"{name}.tmp"):
                path.unlink(missing_ok=True)
        place.rmdir()
        if not any(place.parent.iterdir()):
            place.parent.rmdir()
