"""曲の一覧と難易度の選択から、選んでいる曲の曲名・副題・難易度・★と、その譜面の自己ベストを取り出す。実測は docs/screen-layout.md。"""
from dataclasses import dataclass

import cv2
import numpy as np

from donderfolio.application.ports import OcrInput
from donderfolio.application.selecting import SelectView
from donderfolio.domain.records import COURSES

from .best_panel import read_best
from .frame import normalize
from .layout import (
    COURSE_FRAMES,
    LIST_STARS,
    SELECT_COURSE_COLOR,
    SELECT_COURSE_SUBTITLE,
    SELECT_COURSE_TITLE,
    SELECT_LIST_COLOR,
    SELECT_LIST_SUBTITLE,
    SELECT_LIST_TITLE,
    STAR_ROWS,
)
from .screen_reader import WHITE_MIN, is_song_list, selected_place
from .title import find_letters
from .title_ocr import ResultTitle

Box = tuple[int, int, int, int]

# 難易度の選択の曲名は、曲の一覧より少し小さい。同じ大きさにそろえると、同じ曲名かを比べられ、覚えた形も共有できる
COURSE_TITLE_SCALE = 1 / 0.925
MARGIN = 4  # 拡大するときに、曲名を探す領域の周りも切り出す幅

SUBTITLE_DARK_MAX = 120  # 副題の字があるとみなす暗さ。BGR のどれもがこれ以下。地は明るい

STAR_REACH = 6  # ★の中心から、白を数える距離
STAR_COUNT = 10
# その範囲の白い画素の数。実測は、★が 30〜80、空の点が 0
STAR_WHITE_MIN = 20
STAR_EMPTY_MAX = 5

# おに（赤紫）と おに(裏)（紫）の、枠の地の色相。OpenCV の 0〜179。実測は 161 と 124〜126
ONI_HUE = (145, 175)
URA_HUE = (112, 136)
SATURATION_MIN = 60

# 一方の字のうち、少し太らせたもう一方からはみ出す割合の上限。実測は、同じ曲で 0.002 まで。違う曲では、
# 1 字だけ違う 8 字の曲名で 0.007 から、画数の多い 1 字の曲（「踊」と「唱」）で 0.016 から。
# 緩めると、前に選んだ曲の名前で自己ベストを取り込む。違うとした側の害は、曲名を読み直すことだけ
TITLE_RESIDUE_MAX = 0.003
TITLE_SIZE_RATIO = 0.08  # 許す幅の違い。長い曲名は横に縮められ、2 つの画面で縮め方が違う
_THICK = np.ones((5, 5), np.uint8)


@dataclass(frozen=True)
class SelectTitle:
    """application の CutTitle を満たす。"""

    mask: np.ndarray
    sources: tuple[ResultTitle, ...]  # 同じ曲名の、大きさの違う画像。読める大きさが曲によって違う

    def ocr_inputs(self) -> list[OcrInput]:
        return [source for title in self.sources for source in title.ocr_inputs()]


class SelectTitleCutter:
    """application の TitleCutter と SubtitleCutter を満たす。選曲画面でなければ None。"""

    def cut(self, image: np.ndarray) -> SelectTitle | None:
        screen = normalize(image)
        if is_song_list(screen):
            area = find_letters(screen, SELECT_LIST_TITLE)
            return None if area is None else SelectTitle(area.mask, (ResultTitle(screen, area),))
        if selected_place(screen) is None:
            return None
        area = find_letters(screen, SELECT_COURSE_TITLE)
        x0, y0, x1, y1 = SELECT_COURSE_TITLE
        band = cv2.resize(screen[y0 - MARGIN : y1 + 1 + MARGIN, x0 - MARGIN : x1 + 1 + MARGIN], None,
                          fx=COURSE_TITLE_SCALE, fy=COURSE_TITLE_SCALE, interpolation=cv2.INTER_CUBIC)
        height, width = band.shape[:2]
        large = find_letters(band, (MARGIN, MARGIN, width - 1 - MARGIN, height - 1 - MARGIN))
        if area is None or large is None:
            return None
        return SelectTitle(large.mask, (ResultTitle(band, large), ResultTitle(screen, area)))

    def cut_subtitle(self, image: np.ndarray) -> list[OcrInput] | None:
        """副題は黒い字に白い縁なので、色を反転して曲名と同じように切り出す。副題が無ければ空。"""
        screen = normalize(image)
        if self.cut(screen) is None:
            return None
        box = SELECT_LIST_SUBTITLE if is_song_list(screen) else SELECT_COURSE_SUBTITLE
        if _subtitle_mask(screen, box) is None:
            return []
        inverted = 255 - screen
        area = find_letters(inverted, box)
        return None if area is None else ResultTitle(inverted, area).ocr_inputs()


def read_select(image: np.ndarray) -> SelectView | None:
    """正規化前の画像から読む。曲の一覧でも難易度の選択でもないか、曲名の字が無ければ None。使えない画像は ValueError。"""
    screen = normalize(image)
    title = SelectTitleCutter().cut(screen)
    if title is None:
        return None
    place = None if is_song_list(screen) else selected_place(screen)
    last = _last_course(screen, SELECT_LIST_COLOR if place is None else SELECT_COURSE_COLOR)
    if last is None:  # おに と おに(裏) が切り替わる途中
        return None
    stars: list[int | None] = [None] * len(COURSES)
    for index in range(len(COURSE_FRAMES)):
        course = last if index == len(COURSE_FRAMES) - 1 else index
        if place is None:
            x, (y, pitch) = LIST_STARS[index], STAR_ROWS["list"]
        else:
            offset, y, pitch = STAR_ROWS["selected" if index == place else "course"]
            x = COURSE_FRAMES[index][0] + offset
        stars[course] = _count_stars(screen, x, y, pitch)
    course = None if place is None else last if place == len(COURSE_FRAMES) - 1 else place
    subtitle = _subtitle_mask(screen, SELECT_LIST_SUBTITLE if place is None else SELECT_COURSE_SUBTITLE)
    return SelectView(title.mask, subtitle, course, tuple(stars), None if place is None else read_best(screen, place))


def _subtitle_mask(screen: np.ndarray, box: Box) -> np.ndarray | None:
    x0, y0, x1, y1 = box
    dark = np.where(screen[y0 : y1 + 1, x0 : x1 + 1].max(axis=2) <= SUBTITLE_DARK_MAX, 255, 0).astype(np.uint8)
    if not dark.any():
        return None
    x, y, width, height = cv2.boundingRect(dark)
    return dark[y : y + height, x : x + width].copy()


def is_same_letters(a: np.ndarray, b: np.ndarray) -> bool:
    """曲の一覧と難易度の選択の、2 つの字の形が同じ字か。写り方が違うので、is_same_title より緩い。"""
    if a.shape == b.shape and np.array_equal(a, b):
        return True
    if abs(a.shape[1] - b.shape[1]) > letters_width_difference(a.shape[1]):
        return False
    resized = np.where(cv2.resize(b, a.shape[::-1], interpolation=cv2.INTER_AREA) > 127, 255, 0).astype(np.uint8)
    return max(_residue(a, resized), _residue(resized, a)) <= TITLE_RESIDUE_MAX


def letters_width_difference(width: int) -> float:
    """幅 width の字と is_same_letters で同じになりうる字の、幅の違いの上限。"""
    return max(3, TITLE_SIZE_RATIO * width)


def _residue(mask: np.ndarray, cover: np.ndarray) -> float:
    return float(((mask > 0) & (cv2.dilate(cover, _THICK) == 0)).sum() / max((mask > 0).sum(), 1))


def _last_course(screen: np.ndarray, box: Box) -> int | None:
    x0, y0, x1, y1 = box
    hue, saturation, _ = np.median(cv2.cvtColor(screen[y0 : y1 + 1, x0 : x1 + 1], cv2.COLOR_BGR2HSV).reshape(-1, 3), axis=0)
    if saturation < SATURATION_MIN:
        return None
    return 3 if ONI_HUE[0] <= hue <= ONI_HUE[1] else 4 if URA_HUE[0] <= hue <= URA_HUE[1] else None


def _count_stars(screen: np.ndarray, x: float, y: float, pitch: float) -> int | None:
    """左詰めに並ぶ★の数。空の点と見分けられないか、左詰めでなければ None。"""
    found = []
    for index in range(STAR_COUNT):
        left, top = round(x + index * pitch) - STAR_REACH, round(y) - STAR_REACH
        size = STAR_REACH * 2 + 1
        white = int((screen[top : top + size, left : left + size].min(axis=2) >= WHITE_MIN).sum())
        if STAR_EMPTY_MAX < white < STAR_WHITE_MIN:
            return None
        found.append(white >= STAR_WHITE_MIN)
    count = sum(found)
    return count if count and all(found[:count]) else None
