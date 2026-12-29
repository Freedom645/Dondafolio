"""難易度の選択に出る、選んでいる譜面の自己ベストと王冠を読む。実測は docs/screen-layout.md。

数字は標準の認識用データ（粗い升目の平均）と比べる。王冠と「真」の印は、色だけで見分ける。
"""
import functools
import json
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from donderfolio.domain.game_best import GameBest, judge_game_best
from donderfolio.domain.play import SCORE_TYPE_NORMAL, SCORE_TYPE_SHINUCHI
from donderfolio.domain.records import CROWN_CLEAR, CROWN_DONDERFUL, CROWN_FAILED, CROWN_FULL_COMBO

from .feature_reader import (
    DIGIT,
    FORMAT_VERSION,
    FeatureFileError,
    average_rows,
    digit_cells,
    nearest,
    read_kind,
)
from .layout import (
    BEST_CROWN,
    BEST_DIGIT_CENTER,
    BEST_DIGIT_PITCH,
    BEST_DIGIT_ROWS,
    BEST_DIGIT_WIDTH,
    BEST_DIGITS_RIGHT,
    BEST_OTHERS_LEFT,
    BEST_SCORE_LEFT,
    BEST_SCORE_TYPE,
    COURSE_FRAMES,
)

BUNDLED_DIGITS = Path(__file__).resolve().parents[2] / "data" / "best_digits.json"

DARK_MAX = 90  # 字の黒。BGR のどれもがこれ以下。欄の地は、背景が透けても 200 より明るい
MARGIN = 4  # 字の上下に、余分に見る幅
TOLERANCE = 2  # 位置と大きさのずれ
NOISE_MAX = 4  # この高さまでの黒は、字とみなさず無視する

# リザルトの数字と同じ升目。縮めた画面では字がぼけるので、差は少し大きくても許す。二番目との開きは同じだけ要る
BEST_DIGIT = replace(DIGIT, difference_max=0.15)

# 「真」の印の場所に占める黒（BGR の最大が 130 以下）の割合。実測は、縮めた画面も含めて、真打で 39〜43%、通常で 0%
MARK_DARK_MAX = 130
SHINUCHI_RATIO_MIN = 0.30
NORMAL_RATIO_MAX = 0.05

# 王冠の場所に占める割合。黒は縁取り、暖色と寒色は、鮮やかな画素を色相（OpenCV の 0〜179）40 で分けたもの。
# 実測は docs/screen-layout.md。2 つの限度の間は、分からないとする
CROWN_DARK_MAX = 60
VIVID_MIN = 150  # 彩度と明度の下限
WARM_HUE_MAX = 39
NO_CROWN_DARK_MAX = 0.02
CROWN_DARK_MIN = 0.10


def read_best(screen: np.ndarray, place: int) -> GameBest | None:
    """normalize 済みの、難易度の選択の画像から読む。place は、選んでいる難易度の場所（左から 0〜3）。

    数字か種類が 1 つでも確かに読めないか、取り込むものが無ければ None。
    """
    masks = split_best(screen)
    score_type = read_best_type(screen)
    if masks is None or score_type is None:
        return None
    values = {name: _number(digits) for name, digits in masks.items()}
    if None in values.values():
        return None
    return judge_game_best(values, read_best_crown(screen, place), score_type)


def split_best(screen: np.ndarray) -> dict[str, list[np.ndarray]] | None:
    """項目ごとの桁のマスク。演奏オプションのウィンドウで欄の一部が隠れているときなど、そろっていなければ None。"""
    found = {}
    for name, (top, bottom) in BEST_DIGIT_ROWS.items():
        left = BEST_SCORE_LEFT if name == "score" else BEST_OTHERS_LEFT
        digits = _split_row(screen[top - MARGIN : bottom + 1 + MARGIN, left : BEST_DIGITS_RIGHT + 1], left, bottom - top + 1)
        if digits is None:
            return None
        found[name] = digits
    return found


def _split_row(row: np.ndarray, left: int, digit_height: int) -> list[np.ndarray] | None:
    dark = (row.max(axis=2) <= DARK_MAX).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
    slots: dict[int, np.ndarray] = {}  # 右から何桁目か -> マスク
    for label in range(1, count):
        x, y, width, height = (int(value) for value in stats[label, :4])
        if height <= NOISE_MAX and width <= NOISE_MAX:
            continue
        distance = (BEST_DIGIT_CENTER - (left + x + (width - 1) / 2)) / BEST_DIGIT_PITCH
        slot = round(distance)
        if (abs(distance - slot) * BEST_DIGIT_PITCH > TOLERANCE or slot < 0 or slot in slots
                or abs(y - MARGIN) > TOLERANCE or abs(height - digit_height) > TOLERANCE
                or not BEST_DIGIT_WIDTH[0] - TOLERANCE <= width <= BEST_DIGIT_WIDTH[1] + TOLERANCE):
            return None  # 数字でないものがある
        slots[slot] = (labels[y : y + height, x : x + width] == label).astype(np.uint8) * 255
    if not slots or max(slots) != len(slots) - 1:
        return None
    return [slots[slot] for slot in reversed(range(len(slots)))]


def _number(masks: list[np.ndarray]) -> int | None:
    digits = [nearest(BEST_DIGIT, _bundled_digits(), digit_cells(mask)[np.newaxis]) for mask in masks]
    if None in digits or (len(digits) > 1 and digits[0] == 0):
        return None
    return int("".join(map(str, digits)))


def read_best_type(screen: np.ndarray) -> str | None:
    """出ている自己ベストのスコアの種類。どちらとも言えなければ None。"""
    x0, y0, x1, y1 = BEST_SCORE_TYPE
    ratio = (screen[y0 : y1 + 1, x0 : x1 + 1].max(axis=2) <= MARK_DARK_MAX).mean()
    if ratio >= SHINUCHI_RATIO_MIN:
        return SCORE_TYPE_SHINUCHI
    return SCORE_TYPE_NORMAL if ratio <= NORMAL_RATIO_MAX else None


def read_best_crown(screen: np.ndarray, place: int) -> int | None:
    """選んでいる難易度の王冠。灰色の印だけなら未クリア（遊んでいないときも同じ）。どれとも言えなければ None。"""
    left = COURSE_FRAMES[place][0]
    x0, y0, x1, y1 = BEST_CROWN
    region = screen[y0 : y1 + 1, left + x0 : left + x1 + 1]
    dark = (region.max(axis=2) <= CROWN_DARK_MAX).mean()
    if dark <= NO_CROWN_DARK_MAX:
        return CROWN_FAILED
    if dark < CROWN_DARK_MIN:
        return None
    hue, saturation, value = np.moveaxis(cv2.cvtColor(region, cv2.COLOR_BGR2HSV), 2, 0)
    vivid = (saturation >= VIVID_MIN) & (value >= VIVID_MIN)
    warm, cool = (vivid & (hue <= WARM_HUE_MAX)).mean(), (vivid & (hue > WARM_HUE_MAX)).mean()
    if warm <= 0.01 and cool >= 0.02:
        return CROWN_CLEAR
    if warm >= 0.15 and cool <= 0.02:
        return CROWN_FULL_COMBO
    if 0.05 <= warm < 0.15 and cool >= 0.04:
        return CROWN_DONDERFUL
    return None


@functools.cache
def _bundled_digits() -> np.ndarray:
    return load_best_digits(BUNDLED_DIGITS)


def load_best_digits(path: Path) -> np.ndarray:
    """読めなければ OSError、中身が正しくなければ FeatureFileError。"""
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        if values["format_version"] != FORMAT_VERSION:
            raise ValueError("版が違います")
        return read_kind(values["digits"], DIGIT)
    except (ValueError, KeyError, TypeError) as error:
        raise FeatureFileError(f"数字の認識用データの形式が正しくありません: {path.name}: {error}") from error


def make_best_digits(samples: Iterable[tuple[np.ndarray, Mapping[str, int]]]) -> str:
    """normalize 済みの画像と、画面に出ている値から、ファイルの中身を作る。桁の合わない画像があれば ValueError。"""
    found: dict[int, list[np.ndarray]] = {digit: [] for digit in range(10)}
    for screen, values in samples:
        masks = split_best(screen)
        if masks is None or any(len(masks[name]) != len(str(values[name])) for name in masks):
            raise ValueError(f"桁を切り出せないか、数が違います: {dict(values)}")
        for name, digits in masks.items():
            for mask, digit in zip(digits, str(values[name]), strict=True):
                found[int(digit)].append(digit_cells(mask))
    if missing := [str(digit) for digit, cells in found.items() if not cells]:
        raise ValueError(f"画像の無い数字があります: {', '.join(missing)}")
    return f'{{\n"format_version": {FORMAT_VERSION},\n"digits": {{\n{average_rows(found, DIGIT)}\n}}\n}}\n'
