"""利用者が教えた曲名を、曲名を見分けるための数値にして、開発者へ送る文にする。送るのは利用者。使い方は docs/gui.md。

画像も、字の形も入れない。数値は標準の曲名データと同じ粗さで、元の字の形には戻せない。
"""
import sqlite3
from collections.abc import Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from .program import installed_version
from .recorder import DATABASE
from .songs import BUNDLED_SONGS, load_songs
from .store import Store
from .vision.feature_reader import FeatureFileError
from .vision.title_features import FORMAT_VERSION, encode_cells, load_title_features

# 文を URL に入れたときの長さの上限。Windows が開ける URL は 2,083 字までで、残りはフォームの場所に使う
QUOTED_MAX = 1700


@dataclass(frozen=True)
class TaughtTitle:
    title: str
    cells: str  # 1 升 1 字の 16 進
    opened: bool  # この曲を、今の形式で入れたフォームを開いたことがあるか。送信したかは分からない


def pick_titles(store: Store) -> list[TaughtTitle]:
    """送れる曲。新しく教えた順。

    利用者が楽曲リストに足した、標準のリストに無い曲名は、外へ出さない。標準の曲名データで決まる曲も、送る意味が無い。
    """
    rows = store.taught_titles()
    if not rows:
        return []
    listed = {music.title for music in load_songs(BUNDLED_SONGS).songs}
    try:
        features = load_title_features()
    except (OSError, FeatureFileError):
        features = None
    picked: dict[str, TaughtTitle] = {}
    for title, mask, form in rows:
        if title not in listed or title in picked or (features and title in features.near_titles(mask)):
            continue
        picked[title] = TaughtTitle(title, encode_cells(mask, title), form >= FORMAT_VERSION)
    return list(picked.values())


def next_batch(titles: Sequence[TaughtTitle]) -> list[TaughtTitle]:
    """1 回のフォームに入る分。まだ開いていない曲を先にし、無ければ、開いたことのある曲をもう一度入れる。"""
    batch: list[TaughtTitle] = []
    for taught in [taught for taught in titles if not taught.opened] or titles:
        if batch and len(quote(sharing_text([*batch, taught]), safe="")) > QUOTED_MAX:
            break
        batch.append(taught)
    return batch


def sharing_text(titles: Iterable[TaughtTitle]) -> str:
    """フォームに入れる文。1 行目は形式とアプリの版、2 行目からは 1 曲ずつ。"""
    return "\n".join([f"Donderfolio {FORMAT_VERSION} {installed_version() or '-'}",
                      *(f"{taught.cells} {taught.title}" for taught in titles)])


def mark_opened(folder: Path, titles: Iterable[TaughtTitle]) -> None:
    """フォームを開いたことを残す。できなければ OSError。"""
    try:
        with closing(Store(folder / DATABASE, existing=True)) as store:
            store.mark_shared([taught.title for taught in titles], FORMAT_VERSION)
    except sqlite3.Error as error:
        raise OSError(str(error)) from error
