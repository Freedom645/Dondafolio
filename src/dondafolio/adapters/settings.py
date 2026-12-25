"""監視を始める設定と、利用者が渡す見本・曲リストの読み込み。コマンドの引数には頼らない。"""
from dataclasses import dataclass
from pathlib import Path

from .songs import SongList, SongListError, load_songs
from .vision.result_reader import find_missing
from .vision.templates import Templates, load_templates


class InputError(Exception):
    """渡された設定・ファイル・フォルダが使えない。文面は利用者に見せる。"""


@dataclass(frozen=True)
class WatchSettings:
    folder: Path  # 出力先
    title: str  # 窓の題名。完全に一致させる
    record: bool = False  # リザルトも記録する
    templates: Path | None = None  # 見本のファイル。無ければ、見本の要らない項目だけを読む
    songs: Path | None = None  # 曲リストのファイル。あれば曲名も残す


def check_settings(settings: WatchSettings) -> None:
    """組み合わせだけを確かめる。使えなければ InputError。ファイルは読まない。"""
    if settings.templates is not None and not settings.record:
        raise InputError("--templates は --record と一緒に使う")
    if settings.songs is not None and not settings.record:
        raise InputError("--songs は --record と一緒に使う")


def load_inputs(settings: WatchSettings) -> tuple[Templates | None, SongList | None]:
    """組み合わせを確かめ、見本と曲リストを読む。使えなければ InputError。

    見本は、記録しないなら None、記録するのにファイルが無い設定なら空。
    """
    check_settings(settings)
    templates: Templates | None = None
    if settings.record:
        templates = {} if settings.templates is None else read_templates(settings.templates)
    return templates, None if settings.songs is None else read_songs(settings.songs)


def read_templates(path: Path) -> Templates:
    """使えなければ InputError。"""
    try:
        templates = load_templates(path)
        find_missing(templates)  # 形の違う見本を、画像を読む前に見つける
    except OSError as error:
        raise InputError(f"見本のファイルを読めない: {path}: {error.strerror}") from error
    except ValueError as error:
        raise InputError(f"見本を使えない: {error}") from error
    return templates


def read_songs(path: Path) -> SongList:
    """使えなければ InputError。"""
    try:
        return load_songs(path)
    except OSError as error:
        raise InputError(f"曲リストを読めない: {path}: {error.strerror}") from error
    except SongListError as error:
        raise InputError(f"曲リストを使えない: {error}") from error
