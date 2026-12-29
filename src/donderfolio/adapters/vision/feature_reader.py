"""標準の認識用データ。数字・王冠・難易度の文字を、粗い升目の平均の濃さと比べて読む。

入っているのは、多くの画像を種類ごとに平均し、粗い升目と少ない段数に丸めた数値だけ。元の画像や字の輪郭には戻せない。
作り方と、同梱してよい理由は docs/check-images.md の「標準の認識用データ」。
"""
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from donderfolio.domain.play import PlayResult

from .digit_reader import DIGIT_SETS, fit
from .frame import normalize
from .picture_reader import COURSES, CROWNS, ONI, ONI_URA, SHIFT, black, blur, course_of, crop
from .result_reader import FrameReader, split_result

BUNDLED_FEATURES = Path(__file__).resolve().parents[2] / "data" / "features.json"
FORMAT_VERSION = 1


@dataclass(frozen=True)
class Kind:
    """1 つの項目の升目と基準。差は、升の濃さ（0〜1）の違いの平均。

    根拠は docs/check-images.md の実測。1 台の PC の画像で決めたもの。
    """

    shape: tuple[int, ...]  # 升目の (縦, 横) か (縦, 横, 色)
    levels: int  # 濃さの段数
    names: tuple[int, ...]  # 見分ける番号
    difference_max: float  # 一番近いものとの差がこれを超えたら読めない
    margin_min: float  # 二番目に近いものとの差の開きがこれ未満なら読めない


DIGIT = Kind((6, 6), 8, tuple(range(10)), 0.12, 0.03)
KINDS = {
    "digit_score": DIGIT,
    "digit_small": DIGIT,
    "crown": Kind((6, 6, 3), 16, CROWNS, 0.12, 0.04),
    "course_text": Kind((3, 12), 16, tuple(course for course in COURSES if course != ONI_URA), 0.06, 0.08),
}


class Features(dict[str, np.ndarray]):
    """KINDS の名前 -> (番号の順, *升目) の濃さ。0〜1。"""


class FeatureFileError(ValueError):
    """標準の認識用データのファイルが正しくない。"""


def load_features(path: Path) -> Features:
    """読めなければ OSError、中身が正しくなければ FeatureFileError。"""
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        if values["format_version"] != FORMAT_VERSION:
            raise ValueError("版が違います")
        return Features({name: read_kind(values[name], kind) for name, kind in KINDS.items()})
    except (ValueError, KeyError, TypeError) as error:
        raise FeatureFileError(f"認識用データの形式が正しくありません: {path.name}: {error}") from error


def read_kind(values: Mapping[str, list[int]], kind: Kind) -> np.ndarray:
    if set(values) != set(map(str, kind.names)):
        raise ValueError("種類が足りないか、多すぎます")
    cells = np.array([values[str(name)] for name in kind.names])
    if cells.dtype.kind != "i" or cells.shape != (len(kind.names), np.prod(kind.shape)):
        raise ValueError("升目の数が違います")
    if cells.min() < 0 or cells.max() >= kind.levels:
        raise ValueError("濃さが範囲の外です")
    return cells.reshape(-1, *kind.shape).astype(np.float32) / (kind.levels - 1)


def make_features(samples: Iterable[tuple[np.ndarray, PlayResult]]) -> str:
    """正規化前の画像と正解から、ファイルの中身を作る。リザルト画面でない画像は飛ばす。

    足りない種類があれば ValueError。正解の誤りは見つけられないので、できたもので読み直して確かめる。
    """
    found: dict[str, dict[int, list[np.ndarray]]] = {
        name: {number: [] for number in kind.names} for name, kind in KINDS.items()}
    for image, answer in samples:
        frame = normalize(image)
        digits = split_result(frame)
        if digits is None:
            continue
        for name, masks in digits.items():
            text = "" if getattr(answer, name) is None else str(getattr(answer, name))
            if len(text) == len(masks):
                for mask, digit in zip(masks, map(int, text), strict=True):
                    found[f"digit_{DIGIT_SETS[name]}"][digit].append(digit_cells(mask))
        if answer.crown is not None:
            found["crown"][answer.crown].append(_cells(_crown(frame), KINDS["crown"]))
        if answer.course is not None:
            course = ONI if answer.course == ONI_URA else answer.course
            found["course_text"][course].append(_cells(_course_text(frame), KINDS["course_text"]))
    missing = [f"{name} {number}" for name, group in found.items() for number, cells in group.items() if not cells]
    if missing:
        raise ValueError(f"画像の無い種類があります: {', '.join(missing)}")
    parts = [f'"format_version": {FORMAT_VERSION}']
    for name, group in found.items():
        parts.append(f'"{name}": {{\n{average_rows(group, KINDS[name])}\n}}')
    return "{\n" + ",\n".join(parts) + "\n}\n"


class FeatureResultReader(FrameReader):
    """標準の認識用データで読む。"""

    def __init__(self, features: Features) -> None:
        self._features = features

    def read_digits(self, name: str, masks: list[np.ndarray]) -> int | None:
        kind = f"digit_{DIGIT_SETS[name]}"
        digits = [self._nearest(kind, digit_cells(mask)[np.newaxis]) for mask in masks]
        if not digits or None in digits or (len(digits) > 1 and digits[0] == 0):
            return None
        return int("".join(map(str, digits)))

    def read_crown(self, frame: np.ndarray) -> int | None:
        return self._nearest("crown", _shifted(_crown(frame, SHIFT), KINDS["crown"]))

    def read_course(self, frame: np.ndarray) -> int | None:
        cells = _shifted(_course_text(frame, SHIFT), KINDS["course_text"])
        return course_of(self._nearest("course_text", cells), frame)

    def _nearest(self, name: str, cells: np.ndarray) -> int | None:
        return nearest(KINDS[name], self._features[name], cells)


def nearest(kind: Kind, features: np.ndarray, cells: np.ndarray) -> int | None:
    """cells は (位置のずらし方, *升目)。確かに読めたとき以外は None。"""
    difference = np.abs(cells[:, np.newaxis] - features[np.newaxis])
    differences = difference.reshape(len(cells), len(kind.names), -1).mean(axis=2).min(axis=0)
    best, second = np.argsort(differences)[:2]
    if differences[best] > kind.difference_max or differences[second] - differences[best] < kind.margin_min:
        return None
    return kind.names[best]


def digit_cells(mask: np.ndarray) -> np.ndarray:
    return _cells(fit(mask).astype(np.float32) / 255, DIGIT)


def average_rows(found: Mapping[int, list[np.ndarray]], kind: Kind) -> str:
    """番号ごとに平均し、ファイルに書く形に丸める。"""
    return ",\n".join(
        f'  "{number}": {np.rint(np.mean(cells, axis=0) * (kind.levels - 1)).astype(int).ravel().tolist()}'
        for number, cells in found.items())


def _crown(frame: np.ndarray, margin: int = 0) -> np.ndarray:
    # 縁の画素のぼけ方をそろえるため、いつも同じ範囲をぼかしてから切る
    image = blur(crop(frame, "crown", SHIFT)).astype(np.float32) / 255
    cut = SHIFT - margin
    return image[cut : image.shape[0] - cut, cut : image.shape[1] - cut]


def _course_text(frame: np.ndarray, margin: int = 0) -> np.ndarray:
    return black(crop(frame, "course_text", margin)).astype(np.float32)


def _shifted(image: np.ndarray, kind: Kind) -> np.ndarray:
    """image は見る範囲より上下左右に SHIFT ずつ広い。その中のすべての位置の升目。"""
    height, width = image.shape[0] - 2 * SHIFT, image.shape[1] - 2 * SHIFT
    steps = range(2 * SHIFT + 1)
    return np.stack([_cells(image[y : y + height, x : x + width], kind) for y in steps for x in steps])


def _cells(image: np.ndarray, kind: Kind) -> np.ndarray:
    return cv2.resize(image, (kind.shape[1], kind.shape[0]), interpolation=cv2.INTER_AREA)
