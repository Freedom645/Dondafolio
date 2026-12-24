"""リザルト画面をまねた画像を合成する。ゲームの画像や字は使わない。

位置は docs/screen-layout.md から書き写す。本体の layout.py を使うと、写し間違いに気づけない。
"""
import cv2
import numpy as np

from dondafolio.domain.play import PlayResult

# 項目: (右端 x, 上端 y, 高さ, 桁の間隔, 字の幅, 「1」の幅)
PLACES = {
    "score": (1053, 590, 48, 45, 36, 23),
    "good": (1355, 545, 33, 30, 23, 15),
    "ok": (1355, 611, 33, 30, 23, 15),
    "bad": (1355, 678, 33, 30, 23, 15),
    "combo": (1769, 560, 33, 30, 23, 15),
    "renda": (1768, 662, 33, 30, 23, 15),
}
OUTLINE = 3

# 色は BGR
CLEAR = {"back": (40, 140, 250), "panel": (120, 215, 255), "score": (25, 45, 80), "digits": (255, 255, 255)}
FAILED = {"back": (190, 90, 30), "panel": (235, 170, 90), "score": (80, 40, 25), "digits": (250, 240, 225)}


def result_screen(values: PlayResult, *, cleared: bool = True, offset: tuple[int, int] = (0, 0)) -> np.ndarray:
    """values の 6 項目の数字を描いた 1920×1080 の画像。None の項目は描かない。

    offset は全体をずらす量 (x, y)。王冠・難易度・曲名は描かない。
    """
    colors = CLEAR if cleared else FAILED
    dx, dy = offset
    image = np.zeros((1080, 1920, 3), np.uint8)
    cv2.rectangle(image, (0, 0), (1919, 1079), colors["back"], -1)  # np.full より速い

    def box(x0, y0, x1, y1, color):
        cv2.rectangle(image, (x0 + dx, y0 + dy), (x1 + dx, y1 + dy), color, -1)

    box(112, 337, 1808, 743, (255, 255, 255))
    box(120, 345, 1800, 735, colors["panel"])
    box(715, 570, 1090, 660, colors["score"])
    box(1180, 525, 1386, 730, colors["digits"])
    box(1580, 530, 1796, 728, colors["digits"])
    for name in PLACES:
        value = getattr(values, name)
        if value is not None:
            _draw_number(image, name, value, offset)
    return image


def digit_box(name: str, slot: int, offset: tuple[int, int] = (0, 0)) -> tuple[slice, slice]:
    """右から slot 番目（右端が 0）の桁を、縁取りごと囲む範囲。image[digit_box(...)] で使う。"""
    right, top, height, pitch, width, _ = PLACES[name]
    x1 = right - slot * pitch + offset[0]
    y0 = top + offset[1]
    return (slice(y0 - OUTLINE, y0 + height + OUTLINE), slice(x1 - width + 1 - OUTLINE, x1 + 1 + OUTLINE))


def glyph(char: str, width: int, height: int) -> np.ndarray:
    """width×height にちょうど収まる字のマスク（0 か 255）。"""
    canvas = np.zeros((400, 400), np.uint8)
    cv2.putText(canvas, char, (80, 300), cv2.FONT_HERSHEY_SIMPLEX, 8, 255, 36)
    x, y, w, h = cv2.boundingRect(canvas)
    small = cv2.resize(canvas[y : y + h, x : x + w], (width * 8, height * 8), interpolation=cv2.INTER_NEAREST)
    # 縮めるときに端の行や列が欠けないよう、少しでも字があれば白にする
    cells = small.reshape(height, 8, width, 8).max(axis=(1, 3))
    return np.where(cells > 0, 255, 0).astype(np.uint8)


def _draw_number(image: np.ndarray, name: str, value: int, offset: tuple[int, int]) -> None:
    _, _, height, _, width, narrow = PLACES[name]
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (OUTLINE * 2 + 1, OUTLINE * 2 + 1))
    for slot, char in enumerate(reversed(str(value))):
        mask = glyph(char, narrow if char == "1" else width, height)
        # 細い「1」は枠の中央に置く。右端は左へ寄る
        left = OUTLINE + (width - mask.shape[1]) // 2
        cell = np.zeros((height + OUTLINE * 2, width + OUTLINE * 2), np.uint8)
        cell[OUTLINE:-OUTLINE, left : left + mask.shape[1]] = mask
        target = image[digit_box(name, slot, offset)]
        target[cv2.dilate(cell, kernel) > 0] = (0, 0, 0)
        target[cell > 0] = (255, 255, 255)
