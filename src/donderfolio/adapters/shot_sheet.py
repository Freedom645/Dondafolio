"""何枚かのリザルトの画像を、1 枚に並べる。画像を受け取って画像を返すだけで、ファイルも通信も使わない。"""
from collections.abc import Sequence

import cv2
import numpy as np

from .vision.frame import HEIGHT, WIDTH
from .vision.layout import RESULT_SHEET_ROWS

MOST = 12  # 1 枚にまとめられる数
GAP = 12  # 画像の間と外側の余白
LONGEST = 4096  # できた画像の長い辺の上限
BACKGROUND = (26, 26, 26)  # 余白の色

# 形ごとの、使う y の範囲（終わりは含まない）と、(この枚数まで, 列の数)
LAYOUTS = {
    "crop": (RESULT_SHEET_ROWS, ((4, 1), (MOST, 2))),
    "full": (((0, HEIGHT),), ((1, 1), (4, 2), (MOST, 3))),
}


def merge(images: Sequence[np.ndarray], layout: str) -> np.ndarray:
    """1920×1080 の BGR の画像 1〜MOST 枚を、左上から右へ順に並べる。layout は LAYOUTS のどれか。

    埋まらない最後の行は中央に寄せる。長い辺が LONGEST を超えるなら縮める。
    """
    rows, steps = LAYOUTS[layout]
    count = len(images)
    columns = next(columns for most, columns in steps if count <= most)
    lines = -(-count // columns)
    height = sum(bottom - top for top, bottom in rows)
    sheet = np.full(
        (lines * (height + GAP) + GAP, columns * (WIDTH + GAP) + GAP, 3), BACKGROUND, np.uint8)
    for number, image in enumerate(images):
        line, column = divmod(number, columns)
        empty = columns - min(columns, count - line * columns)
        x = GAP + column * (WIDTH + GAP) + empty * (WIDTH + GAP) // 2
        y = GAP + line * (height + GAP)
        for top, bottom in rows:
            sheet[y:y + bottom - top, x:x + WIDTH] = image[top:bottom]
            y += bottom - top
    scale = LONGEST / max(sheet.shape)
    if scale >= 1:
        return sheet
    size = round(sheet.shape[1] * scale), round(sheet.shape[0] * scale)
    return cv2.resize(sheet, size, interpolation=cv2.INTER_AREA)
