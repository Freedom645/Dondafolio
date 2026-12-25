"""リザルト画面をまねた画像を合成する。ゲームの画像や字は使わない。

位置は docs/screen-layout.md から書き写す。本体の layout.py を使うと、写し間違いに気づけない。
"""
import cv2
import numpy as np

from dondafolio.domain.play import PlayResult

# 項目: (右端 x, 上端 y, 高さ, 桁の間隔, 字の幅, 「1」の幅)
PLACES = {
    "score": (1053, 590, 48, 45, 36, 23),
    "good": (1355, 545, 33, 30, 26, 15),
    "ok": (1355, 611, 33, 30, 26, 15),
    "bad": (1355, 678, 33, 30, 26, 15),
    "combo": (1769, 560, 33, 30, 26, 15),
    "renda": (1768, 662, 33, 30, 26, 15),
}
OUTLINE = 3

# 色は BGR
CLEAR = {"back": (40, 140, 250), "panel": (120, 215, 255), "score": (25, 45, 80), "digits": (255, 255, 255)}
FAILED = {"back": (190, 90, 30), "panel": (235, 170, 90), "score": (80, 40, 25), "digits": (250, 240, 225)}

# 見る領域 (x0, y0, x1, y1)。両端を含む
CROWN_BOX = (545, 400, 675, 522)
COURSE_ICON_BOX = (520, 540, 695, 690)
COURSE_TEXT_BOX = (515, 690, 700, 730)
# 王冠はどれも同じ形で、色だけが違う。0 は何も描かない
CROWN_COLORS = {2: (237, 213, 167), 3: (40, 190, 240), 4: (200, 60, 230)}
# 難易度: (絵の色, 絵の角の数, 文字)。実物と同じく、3 と 4 は文字が同じで絵だけが違う
COURSES = {
    0: ((60, 60, 230), 3, "EASY"),
    1: ((60, 200, 120), 4, "NORMAL"),
    2: ((40, 90, 20), 5, "HARD"),
    3: ((133, 24, 219), 6, "ONI"),
    4: ((150, 30, 90), 8, "ONI"),
}


def result_screen(
    values: PlayResult, *, cleared: bool = True, offset: tuple[int, int] = (0, 0), course_text: int | None = None
) -> np.ndarray:
    """values の数字・王冠・難易度を描いた 1920×1080 の画像。None の項目は描かない。

    offset は全体をずらす量 (x, y)。course_text は、難易度の文字だけを別の番号のものにする。曲名は描かない。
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
    if values.crown in CROWN_COLORS:
        _draw_crown(image, CROWN_COLORS[values.crown], offset)
    if values.course is not None:
        _draw_course_icon(image, values.course, offset)
        _draw_course_text(image, values.course if course_text is None else course_text, offset)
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


def _draw_shape(image: np.ndarray, points: np.ndarray, color: tuple[int, int, int]) -> None:
    points = np.round(points).astype(np.int32)
    cv2.fillPoly(image, [points], color)
    cv2.polylines(image, [points], True, (0, 0, 0), OUTLINE)


def _draw_crown(image: np.ndarray, color: tuple[int, int, int], offset: tuple[int, int]) -> None:
    shape = np.array([(15, 100), (10, 30), (40, 60), (65, 15), (90, 60), (120, 30), (115, 100)])
    _draw_shape(image, shape + CROWN_BOX[:2] + offset, color)


def _draw_course_icon(image: np.ndarray, course: int, offset: tuple[int, int]) -> None:
    color, corners, _ = COURSES[course]
    x0, y0, x1, y1 = COURSE_ICON_BOX
    center = np.array([(x0 + x1) // 2, (y0 + y1) // 2]) + offset
    angles = np.arange(corners) * 2 * np.pi / corners - np.pi / 2
    circle = np.round(65 * np.stack([np.cos(angles), np.sin(angles)], axis=1))
    _draw_shape(image, center + circle, color)


def _draw_course_text(image: np.ndarray, course: int, offset: tuple[int, int]) -> None:
    origin = (COURSE_TEXT_BOX[0] + 15 + offset[0], COURSE_TEXT_BOX[3] - 9 + offset[1])
    for color, thickness in (((255, 255, 255), 9), ((0, 0, 0), 3)):
        cv2.putText(image, COURSES[course][2], origin, cv2.FONT_HERSHEY_SIMPLEX, 1, color, thickness)
