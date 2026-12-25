"""画像 1 枚から、どの画面かを判定する。確かでなければ None。"""
import cv2
import numpy as np

from dondafolio.domain.screen import ScreenState

from .digits import WHITE_MIN
from .frame import normalize
from .layout import COURSE_FRAMES, PLAY_LANE, PLAY_PANEL, SELECT_TITLE, SONG_FRAME
from .result_reader import split_result

Box = tuple[int, int, int, int]  # (x0, y0, x1, y1)。両端を含む

# **以下の色・割合・幅は、どれも実画像では未確認。** 文書の言葉から厳しめに決めた。
# 色は OpenCV の HSV（H は 0〜179、S と V は 0〜255）の下限と上限
YELLOW = ((20, 150, 180), (35, 255, 255))
REDS = (((0, 150, 120), (8, 255, 255)), ((172, 150, 120), (179, 255, 255)))  # 赤は H の両端に分かれる
DARK_MAX = 90  # 暗い帯。BGR のどれもがこれ以下

TITLE_MARGIN = 12  # 見出しの周りも見て、もっと広い白と区別する
TITLE_TOLERANCE = 4  # 見出しの白い部分の、各辺のずれ
SIDE_MIN = 0.8  # 枠の 1 辺のうち、黄色がある長さの割合
# 枠の辺を探す範囲。座標から内側へ何 px か（負は外側）
COURSE_SIDE = (-2, 10)  # 隣の枠まで 5px ほどしかないので、外側は狭く
SONG_SIDE = (-12, 12)  # 座標がおよそなので広く
# 曲の一覧の枠のすぐ内側。ここも黄色なら枠ではなく、黄色い背景やパネル
SONG_INSIDE = (25, 40)
INSIDE_MAX = 0.5
PANEL_RED_MIN = 0.3  # 赤い枠には難易度の絵や数字も載る
LANE_DARK_MIN = 0.6  # 帯には音符が流れる
LANE_INSET = 10  # 座標がおよそなので、帯の端は見ない


class LayoutScreenReader:
    """決まった場所の色で判定する。application の ScreenReader の実装。"""

    def read(self, image: np.ndarray) -> ScreenState | None:
        """正規化前の BGR の画像を判定する。使えない画像は ValueError。"""
        frame = normalize(image)
        matches = {
            ScreenState.RESULT: split_result(frame) is not None,
            ScreenState.SELECT: _is_course_select(frame) or _is_song_list(frame),
            ScreenState.PLAYING: _is_playing(frame),
        }
        states = [state for state, matched in matches.items() if matched]
        return states[0] if len(states) == 1 else None


def _is_course_select(frame: np.ndarray) -> bool:
    if not _has_title(frame):
        return False
    return sum(_has_yellow_sides(frame, box, COURSE_SIDE) for box in COURSE_FRAMES) == 1


def _has_title(frame: np.ndarray) -> bool:
    area = _crop(frame, _inset(SELECT_TITLE, -TITLE_MARGIN))
    ys, xs = np.nonzero(area.min(axis=2) >= WHITE_MIN)
    if len(xs) == 0:
        return False
    x0, y0, x1, y1 = SELECT_TITLE
    wanted = np.array([0, 0, x1 - x0, y1 - y0]) + TITLE_MARGIN
    found = np.array([xs.min(), ys.min(), xs.max(), ys.max()])
    return bool(np.abs(found - wanted).max() <= TITLE_TOLERANCE)


def _is_song_list(frame: np.ndarray) -> bool:
    if not _has_yellow_sides(frame, SONG_FRAME, SONG_SIDE):
        return False
    inside = _sides(SONG_FRAME, SONG_INSIDE)
    return all(_yellow(_crop(frame, side)).mean() <= INSIDE_MAX for side in inside)


def _is_playing(frame: np.ndarray) -> bool:
    panel = cv2.cvtColor(_crop(frame, PLAY_PANEL), cv2.COLOR_BGR2HSV)
    red = sum((cv2.inRange(panel, low, high) > 0).mean() for low, high in REDS)
    lane = _crop(frame, _inset(PLAY_LANE, LANE_INSET))
    dark = (lane.max(axis=2) <= DARK_MAX).mean()
    return bool(red >= PANEL_RED_MIN and dark >= LANE_DARK_MIN)


def _has_yellow_sides(frame: np.ndarray, box: Box, depth: tuple[int, int]) -> bool:
    """4 辺のどれにも、ほぼ端から端まで黄色があるか。線の太さは問わない。"""
    # 上下の辺は列ごと、左右の辺は行ごとに、黄色が 1 画素でもあるかを見る
    return all(
        _yellow(_crop(frame, side)).any(axis=axis).mean() >= SIDE_MIN
        for side, axis in zip(_sides(box, depth), (0, 0, 1, 1), strict=True)
    )


def _sides(box: Box, depth: tuple[int, int]) -> tuple[Box, Box, Box, Box]:
    """box の上・下・左・右の辺に沿った帯。depth は辺から内側へ測った範囲。"""
    x0, y0, x1, y1 = box
    near, far = depth
    return (
        (x0, y0 + near, x1, y0 + far),
        (x0, y1 - far, x1, y1 - near),
        (x0 + near, y0, x0 + far, y1),
        (x1 - far, y0, x1 - near, y1),
    )


def _yellow(image: np.ndarray) -> np.ndarray:
    return cv2.inRange(cv2.cvtColor(image, cv2.COLOR_BGR2HSV), *YELLOW) > 0


def _inset(box: Box, amount: int) -> Box:
    x0, y0, x1, y1 = box
    return (x0 + amount, y0 + amount, x1 - amount, y1 - amount)


def _crop(frame: np.ndarray, box: Box) -> np.ndarray:
    x0, y0, x1, y1 = box
    return frame[y0 : y1 + 1, x0 : x1 + 1]
