"""読めなかった曲名を、撮ってあるリザルトの画像から覚える。使い方は docs/watch.md。"""
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..domain.song_match import same_titles
from .recorder import DATABASE, SHOTS
from .samples import ImageFileError, read_image
from .settings import InputError, read_songs
from .songs import BUNDLED_SONGS
from .store import Store
from .vision.title_ocr import ResultTitleCutter

STAMP = re.compile(r"[0-9]{8}-[0-9]{6}")  # recorder.result_payload が付ける形


@dataclass(frozen=True)
class Taught:
    title: str  # 曲リストの書き方
    added: bool  # 新しく覚えたか。すでに同じ曲名で覚えていれば False
    replaced: list[str]  # 同じ形で覚えていて、消した別の曲名


def teach_title(folder: Path, stamp: str, text: str, songs: Path, *, overwrite: bool) -> Taught:
    """`shots/<stamp>.png` の曲名の形を、text と同じ曲リストの曲名で覚える。

    できなければ InputError。そのときは何も変えず、何も作らない。
    """
    # 決まった形だけを受け付けるので、shots の外は指せない
    if not STAMP.fullmatch(stamp):
        raise InputError(f"stamp の形が違う。20260102-030405 のように、拡張子を付けずに書く: {stamp}")
    title = _decide_title(text, songs)
    mask = _read_mask(folder / SHOTS / f"{stamp}.png")
    database = folder / DATABASE
    try:
        with closing(Store(database, existing=True)) as store:
            added, others = store.teach_title(title, mask, overwrite=overwrite)
    except (OSError, sqlite3.Error) as error:
        raise InputError(f"曲名を覚えられない: {database}: {error}") from error
    if others and not overwrite:
        raise InputError(
            f"同じ形を、すでに別の曲名で覚えている: {quoted(others)}\n"
            f"「{title}」に置き換えるなら --overwrite を付ける")
    return Taught(title, added, others)


def teaching_hint(folder: Path, songs: Path) -> str:
    """曲が分からなかったときのログに足す案内。songs は監視で使っている曲リスト。"""
    option = "" if songs == BUNDLED_SONGS else f' --songs "{songs}"'
    return f'曲名を教えるには: python -m dondafolio teach-title "{folder}" <stamp> "<曲名>"{option}'


def quoted(titles: list[str]) -> str:
    return "".join(f"「{title}」" for title in titles)


def _decide_title(text: str, songs: Path) -> str:
    found = same_titles(text, read_songs(songs).songs)
    if text in found:  # 全角と半角などだけが違う曲名がほかにあっても、リストのとおりに書けば選べる
        return text
    if not found:
        raise InputError(f"曲リストに同じ曲名が無い: {text}")
    if len(found) > 1:
        raise InputError(f"当てはまる曲名が 2 つ以上ある。どれかをこのとおりに書く: {quoted(found)}")
    return found[0]


def _read_mask(shot: Path) -> np.ndarray:
    try:
        cut = ResultTitleCutter().cut(read_image(shot))
    except ImageFileError as error:
        raise InputError(str(error)) from error
    except OSError as error:
        raise InputError(f"画像を読めない: {shot}: {error.strerror or error}") from error
    except ValueError as error:
        raise InputError(f"画像を使えない: {shot}: {error}") from error
    if cut is None:
        raise InputError(f"画像に曲名の字が見つからない: {shot}")
    return cut.mask
