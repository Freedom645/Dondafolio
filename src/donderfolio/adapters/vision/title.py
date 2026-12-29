"""リザルト画面の曲名の字を白黒の形（マスク）にし、同じ曲名かを比べる。何と書いてあるかは読まない。

マスクは 0 か 255 の 2 次元の配列で、字全体をちょうど囲む大きさ。ゲームの画面から作るので、
利用者の PC の外へ出さないこと。
"""
from typing import NamedTuple

import cv2
import numpy as np

from .frame import normalize
from .layout import RESULT_TITLE

# 切り出しのしきい値。どれも合成画像で決めた値で、実画像では未確認
WHITE_MIN = 200  # 字の白。BGR のどれもがこれ以上
BLACK_MAX = 80  # 縁の黒。BGR のどれもがこれ以下
OUTLINE_REACH = 2  # 字の隣の画素から、この距離までに黒があれば縁とみなす。間に、にじんだ灰色が入るため
# 字の隣の画素のうち、縁とみなせるものの割合の下限。上げすぎると、きらきらなどで縁の一部が隠れた字が落ち、
# 別の曲名と同じ形になりうる。背景の白が混ざるほうは「違う」になるだけなので、上げない
OUTLINE_RATIO_MIN = 0.8
# 画数の多い字は、線の間が狭くて縁の黒が灰色ににじみ、線ごとに見ると縁が無い。すき間がこの幅までの白は
# ひとまとまりとみなし、その外側の縁でも確かめる。実画像 353 枚を 4 通りの大きさにして、2 では字が落ち、4 と 6 では落ちなかった
STROKE_GAP_MAX = 4

# 比べるときのしきい値。これも実画像では未確認
SIZE_DIFFERENCE_MAX = 2  # 許す幅と高さの違い
SHIFT = 2  # 許す位置のずれ
RESIDUE_MAX = 3  # 1px 太らせても覆えない画素のかたまりの、許す画素数。2×2 の点の有無も見分ける

_AROUND = np.ones((3, 3), np.uint8)
_GAP = np.ones((STROKE_GAP_MAX + 1, STROKE_GAP_MAX + 1), np.uint8)
_REACH = np.ones((OUTLINE_REACH * 2 + 1, OUTLINE_REACH * 2 + 1), np.uint8)


class TitleArea(NamedTuple):
    mask: np.ndarray
    x: int  # マスクの左上の、1920×1080 の画面での座標
    y: int


def extract_title(image: np.ndarray) -> np.ndarray | None:
    """正規化前のリザルト画像から切り出した、曲名のマスク。詳しくは find_title_area。"""
    area = find_title_area(image)
    return None if area is None else area.mask


def find_title_area(image: np.ndarray) -> TitleArea | None:
    """正規化前のリザルト画像の、曲名のマスクと位置。字が無ければ None。使えない画像は ValueError。

    リザルト画面かどうかは確かめない。字の穴や、字に挟まれた狭い所に背景の白が入ると、
    縁に囲まれているので字と区別できない。そのマスクは、白の入らない画面のマスクとは「違う」と判定される。
    """
    return find_letters(normalize(image), RESULT_TITLE)


def find_letters(screen: np.ndarray, box: tuple[int, int, int, int]) -> TitleArea | None:
    """screen の box（両端を含む）にある、黒い縁の付いた白い字。無ければ None。box の端につながる白は除く。"""
    x0, y0, x1, y1 = box
    region = screen[y0 : y1 + 1, x0 : x1 + 1]
    height, width = region.shape[:2]
    white = (region.min(axis=2) >= WHITE_MIN).astype(np.uint8)
    black = (region.max(axis=2) <= BLACK_MAX).astype(np.uint8)
    near_black = cv2.dilate(black, _REACH) > 0

    # 縁のあるまとまりの中の白と、それだけで縁のある白
    letters = _outlined(cv2.morphologyEx(white, cv2.MORPH_CLOSE, _GAP), near_black) & white
    letters = (letters | _outlined(white, near_black)) * 255

    if not letters.any():
        return None
    x, y, w, h = cv2.boundingRect(letters)
    return TitleArea(letters[y : y + h, x : x + w].copy(), x0 + x, y0 + y)


def _outlined(shapes: np.ndarray, near_black: np.ndarray) -> np.ndarray:
    """shapes のかたまりのうち、縁に囲まれ、端につながらないもの。0 か 1。"""
    height, width = shapes.shape
    outlined = np.zeros((height, width), np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(shapes, connectivity=8)
    for label in range(1, count):
        x, y, w, h = (int(v) for v in stats[label, :4])
        if x == 0 or y == 0 or x + w == width or y + h == height:
            continue
        # 隣の画素まで含む範囲。小さな点も字の一部なので、大きさでは落とさない
        area = (slice(y - 1, y + h + 1), slice(x - 1, x + w + 1))
        blob = (labels[area] == label).astype(np.uint8)
        ring = (cv2.dilate(blob, _AROUND) > 0) & (blob == 0)
        if near_black[area][ring].mean() >= OUTLINE_RATIO_MIN:
            outlined[area][blob > 0] = 1
    return outlined


def is_same_title(a: np.ndarray, b: np.ndarray) -> bool:
    """2 つのマスクが同じ曲名か。迷うときは False。

    一致した割合では決めない。長い曲名では、1 字違っても割合が高いため。
    """
    if any(abs(p - q) > SIZE_DIFFERENCE_MAX for p, q in zip(a.shape, b.shape, strict=True)):
        return False
    # ずらしても、太らせても、はみ出さない大きさの上に置く
    margin = SHIFT + 1
    height, width = (max(sizes) + margin * 2 for sizes in zip(a.shape, b.shape, strict=True))
    fixed = _place(a, (height, width), margin, margin)
    fixed_thick = cv2.dilate(fixed, _AROUND)
    for y in range(margin - SHIFT, margin + SHIFT + 1):
        for x in range(margin - SHIFT, margin + SHIFT + 1):
            moved = _place(b, (height, width), y, x)
            if _is_covered(moved, fixed_thick) and _is_covered(fixed, cv2.dilate(moved, _AROUND)):
                return True
    return False


def _place(mask: np.ndarray, size: tuple[int, int], y: int, x: int) -> np.ndarray:
    canvas = np.zeros(size, np.uint8)
    canvas[y : y + mask.shape[0], x : x + mask.shape[1]] = mask
    return canvas


def _is_covered(mask: np.ndarray, cover: np.ndarray) -> bool:
    """mask のうち cover の外にある画素の、一番大きいかたまりがごく小さいか。"""
    residue = ((mask > 0) & (cover == 0)).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(residue, connectivity=8)
    return bool(stats[1:, cv2.CC_STAT_AREA].max(initial=0) <= RESIDUE_MAX)
