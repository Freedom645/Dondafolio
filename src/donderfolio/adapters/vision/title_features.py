"""標準の曲名データ。OCR で決まらないことのある曲を、曲名の字の粗い濃さで見分ける。

入っているのは、曲ごとに 2 枚以上の画像を平均し、1 字あたり 4×4 升（1 字の曲名は 4×6 升）と 16 段に丸めた数値だけ。元の字の形には戻せない。
作り方と、同梱してよい理由は docs/check-images.md の「標準の曲名データ」。
"""
import json
import math
from collections.abc import Iterable, Mapping
from pathlib import Path

import cv2
import numpy as np

from donderfolio.application.song_identifying import letter_count

from .feature_reader import FeatureFileError

BUNDLED_TITLES = Path(__file__).resolve().parents[2] / "data" / "titles.json"
FORMAT_VERSION = 2  # 1 は、字数によらず曲名全体で 36 升。2 には直せない

# 升目と段数を細かくするときは、CLAUDE.md の決まりを先に見直すこと
ROWS = 4
LETTER_COLUMNS = 4  # 全角 1 字あたり
COLUMNS_MIN = 6  # 1 字の曲名は、16 升では「猫」と「踊」などが近すぎるので、24 升にする
LEVELS = 16
IMAGES_MIN = 2  # 1 曲を作るのに要る画像の枚数
# 升の濃さ（0〜1）の違いの上限。曲名全体の平均と、1 字の幅で一番違うところの平均。両方とも上限までなら、同じ曲とみなす。
# 1 字だけ違う長い曲名は、全体の平均では差が出ない。実測は docs/check-images.md
DIFFERENCE_MAX = 0.05
LETTER_DIFFERENCE_MAX = 0.09
APART_MIN = 1.5  # 別の曲との difference が、これ以下の曲は入れない。1 に近いと、写り方の違いで取り違えるため


def title_columns(title: str) -> int:
    """曲名の升目の、横の数。"""
    return max(COLUMNS_MIN, LETTER_COLUMNS * math.ceil(letter_count(title)))


def title_cells(mask: np.ndarray, title: str) -> np.ndarray:
    """曲名の字の形を、title の字数の升目の濃さ（0〜1）にする。"""
    return _shrink(mask, title_columns(title))


def difference(a: np.ndarray, b: np.ndarray) -> float:
    """同じ大きさの升目の違い。1 までなら同じ曲とみなす。"""
    apart = np.abs(a - b)
    letter = np.convolve(apart.mean(axis=0), np.full(LETTER_COLUMNS, 1 / LETTER_COLUMNS), "valid").max()
    return float(max(apart.mean() / DIFFERENCE_MAX, letter / LETTER_DIFFERENCE_MAX))


def stretch(cells: np.ndarray, title: str) -> np.ndarray:
    """別の曲の升目を、title と比べられる大きさにする。字の形から作るより粗いので、字の形が無いときだけ使う。"""
    return cv2.resize(cells.astype(np.float32), (title_columns(title), ROWS), interpolation=cv2.INTER_LINEAR)


class TitleFeatures:
    """曲名の字の形に近い曲名を探す。"""

    def __init__(self, cells: Mapping[str, np.ndarray]) -> None:
        self._cells = dict(cells)

    def near_titles(self, mask: np.ndarray) -> list[str]:
        shrunk = {columns: _shrink(mask, columns) for columns in {known.shape[1] for known in self._cells.values()}}
        return [title for title, known in self._cells.items() if difference(shrunk[known.shape[1]], known) <= 1]


def load_title_features(path: Path = BUNDLED_TITLES) -> TitleFeatures:
    """読めなければ OSError、中身が正しくなければ FeatureFileError。"""
    return TitleFeatures(load_cells(path))


def load_cells(path: Path) -> dict[str, np.ndarray]:
    """曲名ごとの升目の濃さ。読めなければ OSError、中身が正しくなければ FeatureFileError。"""
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        if values["format_version"] != FORMAT_VERSION:
            raise ValueError("版が違います")
        return {title: read_cells(cells, title) for title, cells in values["titles"].items()}
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise FeatureFileError(f"曲名データの形式が正しくありません: {path.name}: {error}") from error


def read_cells(values: list[int], title: str) -> np.ndarray:
    """title の数値を升目の濃さにする。数が字数に合わないか、段が範囲の外なら ValueError。"""
    cells = np.array(values)
    if cells.dtype.kind != "i" or cells.shape != (ROWS * title_columns(title),):
        raise ValueError("升目の数が違います")
    if cells.min() < 0 or cells.max() >= LEVELS:
        raise ValueError("濃さが範囲の外です")
    return cells.reshape(ROWS, -1).astype(np.float32) / (LEVELS - 1)


def average_cells(title: str, masks: Iterable[np.ndarray]) -> np.ndarray:
    """字の形の平均。画像が IMAGES_MIN 枚に足りなければ ValueError。

    まったく同じ形は 1 つとして平均する。画像の多い画面にだけ寄ると、写り方の違うほかの画面で決まらなくなるため。
    """
    cells = [title_cells(mask, title) for mask in masks]
    if len(cells) < IMAGES_MIN:
        raise ValueError(f"画像が {IMAGES_MIN} 枚に足りません: {title}")
    return np.rint(np.unique(cells, axis=0).mean(axis=0) * (LEVELS - 1)) / (LEVELS - 1)


def write_titles(titles: Mapping[str, np.ndarray]) -> str:
    """曲名ごとの升目の濃さから、ファイルの中身を作る。"""
    rows = [f"  {json.dumps(title, ensure_ascii=False)}: {_levels(cells)}" for title, cells in sorted(titles.items())]
    return f'{{\n"format_version": {FORMAT_VERSION},\n"titles": {{\n' + ",\n".join(rows) + "\n}\n}\n"


def encode_cells(mask: np.ndarray, title: str) -> str:
    """曲名の字の形を、曲名データと同じ粗さの数値にする。1 升 1 字の 16 進で、左上から横へ並べる。"""
    return "".join(f"{value:x}" for value in _levels(title_cells(mask, title)))


def _levels(cells: np.ndarray) -> list[int]:
    return np.rint(cells * (LEVELS - 1)).astype(int).ravel().tolist()


def _shrink(mask: np.ndarray, columns: int) -> np.ndarray:
    return cv2.resize((mask > 0).astype(np.float32), (columns, ROWS), interpolation=cv2.INTER_AREA)
