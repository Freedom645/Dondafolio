"""画像 1 枚から、どの画面かを判定する。確かでなければ None。"""
from collections.abc import Callable

import cv2
import numpy as np

from donderfolio.domain.screen import ScreenState

from .frame import normalize
from .intro import is_intro
from .layout import COURSE_FRAMES, PLAY_LANE_LINES, PLAY_PANEL, SELECT_TITLE, SONG_FRAME
from .result_reader import split_result

Box = tuple[int, int, int, int]  # (x0, y0, x1, y1)。両端を含む

# 色と割合は、録画 3 本と選曲画面 70 枚の実測から決めた（docs/screen-layout.md）
WHITE_MIN = 235  # BGR のどれもがこれ以上
BLACK_MAX = 40  # BGR のどれもがこれ以下
# 黄色。R と G が明るく、B との差がある。枠の光は端ほど薄いので、差の下限は小さい
YELLOW_BRIGHT = 215
YELLOW_DIFFERENCE = 40
# 赤。OpenCV の HSV（H は 0〜179、S と V は 0〜255）の下限と上限。H の両端に分かれる
REDS = (((0, 150, 120), (8, 255, 255)), ((172, 150, 120), (179, 255, 255)))

# 見出しの字の白と、縁取りの黒の割合。背景に白い雲が流れるので、白の範囲では決められない
TITLE_OUTLINE = 6  # 字の外側の縁取りの太さ
TITLE_WHITE = (0.25, 0.55)
TITLE_BLACK_MIN = 0.25

SIDE_MIN = 0.8  # 枠の 1 辺のうち、その色がある長さの割合
CORNER = 30  # 枠の角は丸いので、辺の両端は見ない
# 枠の辺を探す範囲。座標から内側へ何 px か
COURSE_SIDE = (0, 13)
SONG_SIDE = (0, 9)
# 曲の枠の白いふちのすぐ内側。ジャンルの色が付く。ここも白ければ枠ではなく、白い背景やパネル
SONG_INSIDE = (12, 20)
INSIDE_MAX = 0.5

PANEL_RED_MIN = 0.3  # 赤い枠には難易度の絵や数字も載る
LINE_MIN = 0.7  # 帯の上下の黒い線。上の線には、飛んでいく音符などが重なる


class LayoutScreenReader:
    """決まった場所の色で判定する。application の ScreenReader の実装。"""

    def read(self, image: np.ndarray) -> ScreenState | None:
        """正規化前の BGR の画像を判定する。使えない画像は ValueError。

        曲の始まりの前に曲名を出す画面も `選曲画面` とする。`プレイ中` のままにすると、やり直しが分からないため。
        """
        frame = normalize(image)
        matches = {
            ScreenState.RESULT: split_result(frame) is not None,
            ScreenState.SELECT: selected_place(frame) is not None or is_song_list(frame) or is_intro(frame),
            ScreenState.PLAYING: _is_playing(frame),
        }
        states = [state for state, matched in matches.items() if matched]
        return states[0] if len(states) == 1 else None


def selected_place(frame: np.ndarray) -> int | None:
    """難易度の選択で、黄色い枠の付いている場所（左から 0〜3）。その画面でないか、1 つに決まらなければ None。"""
    if not _has_title(frame):
        return None
    places = [place for place, box in enumerate(COURSE_FRAMES) if _has_sides(_yellow, frame, box, COURSE_SIDE)]
    return places[0] if len(places) == 1 else None


def _has_title(frame: np.ndarray) -> bool:
    low, high = TITLE_WHITE
    white = _white(_crop(frame, SELECT_TITLE)).mean()
    black = _black(_crop(frame, _inset(SELECT_TITLE, -TITLE_OUTLINE))).mean()
    return bool(low <= white <= high and black >= TITLE_BLACK_MIN)


def is_song_list(frame: np.ndarray) -> bool:
    """中央の枠の白いふちで見分ける。その外側の黄色い光は、点滅して消えかけることがある。"""
    if not _has_sides(_white, frame, SONG_FRAME, SONG_SIDE):
        return False
    return all(_white(_crop(frame, side)).mean() <= INSIDE_MAX for side in _sides(SONG_FRAME, SONG_INSIDE))


def _is_playing(frame: np.ndarray) -> bool:
    """帯の中は赤や紫に色づき、連打や祝いの表示で覆われるので、帯の上下の線で見分ける。"""
    panel = cv2.cvtColor(_crop(frame, PLAY_PANEL), cv2.COLOR_BGR2HSV)
    red = sum((cv2.inRange(panel, low, high) > 0).mean() for low, high in REDS)
    lines = [_black(_crop(frame, line)).mean() for line in PLAY_LANE_LINES]
    return bool(red >= PANEL_RED_MIN and min(lines) >= LINE_MIN)


def _has_sides(color: Callable[[np.ndarray], np.ndarray], frame: np.ndarray, box: Box,
               depth: tuple[int, int]) -> bool:
    """4 辺のどれにも、ほぼ端から端まで color の色があるか。線の太さは問わない。"""
    # 上下の辺は列ごと、左右の辺は行ごとに、その色が 1 画素でもあるかを見る
    return all(
        color(_crop(frame, side)).any(axis=axis).mean() >= SIDE_MIN
        for side, axis in zip(_sides(box, depth), (0, 0, 1, 1), strict=True)
    )


def _sides(box: Box, depth: tuple[int, int]) -> tuple[Box, Box, Box, Box]:
    """box の上・下・左・右の辺に沿った帯。角は除く。depth は辺から内側へ測った範囲。"""
    x0, y0, x1, y1 = box
    near, far = depth
    return (
        (x0 + CORNER, y0 + near, x1 - CORNER, y0 + far),
        (x0 + CORNER, y1 - far, x1 - CORNER, y1 - near),
        (x0 + near, y0 + CORNER, x0 + far, y1 - CORNER),
        (x1 - far, y0 + CORNER, x1 - near, y1 - CORNER),
    )


def _white(image: np.ndarray) -> np.ndarray:
    return image.min(axis=2) >= WHITE_MIN


def _black(image: np.ndarray) -> np.ndarray:
    return image.max(axis=2) <= BLACK_MAX


def _yellow(image: np.ndarray) -> np.ndarray:
    bright = image[..., 1:].min(axis=2).astype(np.int16)
    return (bright >= YELLOW_BRIGHT) & (bright - image[..., 0] >= YELLOW_DIFFERENCE)


def _inset(box: Box, amount: int) -> Box:
    x0, y0, x1, y1 = box
    return (x0 + amount, y0 + amount, x1 - amount, y1 - amount)


def _crop(frame: np.ndarray, box: Box) -> np.ndarray:
    x0, y0, x1, y1 = box
    return frame[y0 : y1 + 1, x0 : x1 + 1]
