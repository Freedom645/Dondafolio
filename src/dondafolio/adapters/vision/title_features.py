"""標準の曲名データ。OCR で決まらないことのある曲を、曲名全体の粗い濃さで見分ける。

入っているのは、曲ごとに 2 枚以上の画像を平均し、曲名全体を 36 升と 16 段に丸めた数値だけ。元の字の形には戻せない。
作り方と、同梱してよい理由は docs/check-images.md の「標準の曲名データ」。
"""
import json
from collections.abc import Iterable, Mapping
from pathlib import Path

import cv2
import numpy as np

from .feature_reader import FeatureFileError

BUNDLED_TITLES = Path(__file__).resolve().parents[2] / "data" / "titles.json"
FORMAT_VERSION = 1

# 升目と段数を細かくするときは、CLAUDE.md の決まりを先に見直すこと
SHAPE = (6, 6)
LEVELS = 16
IMAGES_MIN = 2  # 1 曲を作るのに要る画像の枚数
APART_MIN = 0.06  # 別の曲との差が、これ以下の曲は入れない。DIFFERENCE_MAX に近いと、写り方の違いで取り違えるため
# 升の濃さ（0〜1）の違いの平均が、これ以下なら近いとみなす。実測は、リザルト画面、選曲画面、学習した字の形を合わせて、
# 同じ曲が 0.032 まで、別の曲が 0.062 から
DIFFERENCE_MAX = 0.04


class TitleFeatures:
    """曲名の字の形に近い曲名を探す。"""

    def __init__(self, cells: Mapping[str, np.ndarray]) -> None:
        self._cells = dict(cells)

    def near_titles(self, mask: np.ndarray) -> list[str]:
        cells = _cells(mask)
        return [title for title, known in self._cells.items() if np.abs(cells - known).mean() <= DIFFERENCE_MAX]


def load_title_features(path: Path = BUNDLED_TITLES) -> TitleFeatures:
    """読めなければ OSError、中身が正しくなければ FeatureFileError。"""
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        if values["format_version"] != FORMAT_VERSION:
            raise ValueError("版が違います")
        return TitleFeatures({title: _read_cells(cells) for title, cells in values["titles"].items()})
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise FeatureFileError(f"曲名データの形式が正しくありません: {path.name}: {error}") from error


def _read_cells(values: list[int]) -> np.ndarray:
    cells = np.array(values)
    if cells.dtype.kind != "i" or cells.shape != (SHAPE[0] * SHAPE[1],):
        raise ValueError("升目の数が違います")
    if cells.min() < 0 or cells.max() >= LEVELS:
        raise ValueError("濃さが範囲の外です")
    return cells.reshape(SHAPE).astype(np.float32) / (LEVELS - 1)


def make_title_features(samples: Iterable[tuple[str, np.ndarray]]) -> str:
    """曲名と字の形の組から、ファイルの中身を作る。画像が IMAGES_MIN 枚に足りない曲があれば ValueError。

    まったく同じ形は 1 つとして平均する。画像の多い画面にだけ寄ると、写り方の違うほかの画面で決まらなくなるため。
    """
    found: dict[str, list[np.ndarray]] = {}
    for title, mask in samples:
        found.setdefault(title, []).append(_cells(mask))
    few = sorted(title for title, cells in found.items() if len(cells) < IMAGES_MIN)
    if few:
        raise ValueError(f"画像が {IMAGES_MIN} 枚に足りない曲があります: {', '.join(few)}")
    return write_titles({title: np.rint(np.mean(np.unique(cells, axis=0), axis=0) * (LEVELS - 1)).astype(int).ravel().tolist()
                         for title, cells in found.items()})


def nearest_other(cells: list[int], others: Iterable[tuple[str, np.ndarray]]) -> tuple[float, str] | None:
    """曲名データの 36 個の数値と、別の曲の字の形のうち、一番近いものとの差と曲名。others が空なら None。"""
    known = _read_cells(cells)
    return min(((float(np.abs(_cells(mask) - known).mean()), title) for title, mask in others), default=None)


def write_titles(titles: Mapping[str, list[int]]) -> str:
    """曲名ごとの 36 個の数値から、ファイルの中身を作る。"""
    rows = [f"  {json.dumps(title, ensure_ascii=False)}: {cells}" for title, cells in sorted(titles.items())]
    return f'{{\n"format_version": {FORMAT_VERSION},\n"titles": {{\n' + ",\n".join(rows) + "\n}\n}\n"


def encode_cells(mask: np.ndarray) -> str:
    """曲名の字の形を、曲名データと同じ粗さの数値にする。1 升 1 字の 16 進で、左上から横へ並べる。"""
    return "".join(f"{value:x}" for value in np.rint(_cells(mask) * (LEVELS - 1)).astype(int).ravel())


def _cells(mask: np.ndarray) -> np.ndarray:
    return cv2.resize((mask > 0).astype(np.float32), SHAPE[::-1], interpolation=cv2.INTER_AREA)
