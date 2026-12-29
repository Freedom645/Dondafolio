"""ゲームの画面をまねた画像を合成する。ゲームの画像や字は使わない。

位置は docs/screen-layout.md から書き写す。本体の layout.py を使うと、写し間違いに気づけない。
"""
import cv2
import numpy as np

from donderfolio.domain.play import PlayResult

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
BALLOON_BOX = (780, 322, 1379, 423)
# 吹き出しの代わりの字。黒の割合を実測に合わせてある。ドンダフルコンボは字が短く、黒が少ない
BALLOONS = {"normal": "RESULT SCREEN", "full": "BEAUTY"}
# スコアの種類の印。実物では、通常は何も出ず、真打は領域の 47〜50% が明るい灰色や白になる
SCORE_TYPE_BOX = (1034, 535, 1076, 576)
# 演奏オプションの印の 0 番目と 1 番目。黒い枠の中に、地の色と、中央の四角（色, 1 辺）を描く。
# 橙と灰の割合は実測に合わせてある。None は橙が 39%（縮めるとぼけて減る）で、サポートともほかの印とも言えない
OPTION_BOXES = ((135, 448, 174, 487), (179, 448, 218, 487))
OPTION_MARKS = {
    "サポート": ((90, 60, 20), (30, 110, 240), 25),
    "オート": ((150, 150, 150), (230, 230, 230), 14),
    "ほか": ((200, 90, 30), (235, 235, 235), 24),
    None: ((200, 90, 30), (30, 110, 240), 20),
}
# 曲名の白い字。短ければ中心の x にそろえ、右端が上限を超える長さなら、上限から左へ伸ばす
TITLE_CENTER = 1687
TITLE_RIGHT = 1833
TITLE_ROWS = (45, 101)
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
    values: PlayResult, *, cleared: bool = True, offset: tuple[int, int] = (0, 0), course_text: int | None = None,
    balloon: str | None = None, other_option: bool = False,
    title: str | None = None, title_marks: tuple[tuple[int, int, int, int], ...] = (),
) -> np.ndarray:
    """values の数字・王冠・難易度を描いた 1920×1080 の画像。None の項目は描かない。
    ただし score_type が None なら、通常とも真打とも言えない、半端な印を描く。
    演奏オプションも同じで、support か auto が None なら、それが決まらない場所に半端な印を描く。

    offset は全体をずらす量 (x, y)。course_text は、難易度の文字だけを別の番号のものにする。
    balloon は、完成した画面の吹き出しの種類（BALLOONS のキー）。None なら描かない。
    other_option は、サポートとオートの後に、ほかの演奏オプションの印を並べるか。
    title は曲名の代わりの英数字。None なら描かない。title_marks は draw_title の marks。
    """
    colors = CLEAR if cleared else FAILED
    dx, dy = offset
    image = np.zeros((1080, 1920, 3), np.uint8)
    cv2.rectangle(image, (0, 0), (1919, 1079), colors["back"], -1)  # np.full より速い

    def box(x0, y0, x1, y1, color):
        cv2.rectangle(image, (x0 + dx, y0 + dy), (x1 + dx, y1 + dy), color, -1)

    box(112, 337, 1808, 743, (255, 255, 255))
    box(120, 345, 1800, 735, colors["panel"])
    box(715, 530, 1090, 660, colors["score"])
    box(1180, 525, 1386, 730, colors["digits"])
    box(1580, 530, 1796, 728, colors["digits"])
    for name in PLACES:
        value = getattr(values, name)
        if value is not None:
            _draw_number(image, name, value, offset)
    _draw_score_type(image, values.score_type, offset)
    for place, mark in enumerate(_option_marks(values, other_option)):
        draw_option(image, place, mark, offset)
    if values.crown in CROWN_COLORS:
        _draw_crown(image, CROWN_COLORS[values.crown], offset)
    if values.course is not None:
        _draw_course_icon(image, values.course, offset)
        _draw_course_text(image, values.course if course_text is None else course_text, offset)
    if balloon is not None:
        _draw_balloon(image, BALLOONS[balloon], offset)
    if title is not None:
        draw_title(image, title, title_marks, offset)
    return image


def draw_title(image: np.ndarray, text: str, marks: tuple[tuple[int, int, int, int], ...] = (),
               offset: tuple[int, int] = (0, 0)) -> np.ndarray:
    """曲名の代わりの字を描き、白くした画素を字全体の範囲で切り出したマスク（0 か 255）を返す。

    marks は、濁点などの代わりに足す四角 (x, y, 幅, 高さ)。x は字の左端から、y は TITLE_ROWS の上端から数える。
    marks があっても、字の位置は変わらない。
    """
    top, bottom = TITLE_ROWS
    canvas = np.zeros((bottom - top + 1, 3000), np.uint8)
    cv2.putText(canvas, text, (20, 43), cv2.FONT_HERSHEY_SIMPLEX, 1.6, 255, 5)
    canvas = np.where(canvas > 127, 255, 0).astype(np.uint8)  # OpenCV の版によっては縁が灰色になる
    x, _, width, _ = cv2.boundingRect(canvas)
    left = min(TITLE_CENTER - width // 2, TITLE_RIGHT - width + 1)
    letters = np.zeros(image.shape[:2], np.uint8)
    letters[top + offset[1] : bottom + 1 + offset[1], left + offset[0] : left + width + offset[0]] = canvas[:, x : x + width]
    for mark_x, mark_y, w, h in marks:
        x0, y0 = left + mark_x + offset[0], top + mark_y + offset[1]
        letters[y0 : y0 + h, x0 : x0 + w] = 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (OUTLINE * 2 + 1, OUTLINE * 2 + 1))
    image[cv2.dilate(letters, kernel) > 0] = (0, 0, 0)
    image[letters > 0] = (255, 255, 255)
    x, y, w, h = cv2.boundingRect(letters)
    return letters[y : y + h, x : x + w]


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


def _draw_score_type(image: np.ndarray, score_type: str | None, offset: tuple[int, int]) -> None:
    """「真」の印の代わりの円。"""
    radius = {"通常": 0, "真打": 16, None: 10}[score_type]
    x0, y0, x1, y1 = SCORE_TYPE_BOX
    if radius:
        center = ((x0 + x1) // 2 + offset[0], (y0 + y1) // 2 + offset[1])
        cv2.circle(image, center, radius, (225, 235, 240), -1)


def _option_marks(values: PlayResult, other: bool) -> list[str | None]:
    """左から並べる印。見る場所は 2 つなので、3 つ目は描かない。"""
    if values.support is None:
        assert values.auto is None, "サポートが分からなければ、オートの場所も決まらない"
        return [None]
    marks: list[str | None] = ["サポート"] if values.support else []
    if values.auto is None:
        assert values.support, "0 番目が分からなければ、サポートも分からない"
        marks.append(None)
    elif values.auto:
        marks.append("オート")
    return [*marks, *(["ほか"] if other else [])][: len(OPTION_BOXES)]


def draw_option(image: np.ndarray, place: int, mark: str | None, offset: tuple[int, int] = (0, 0)) -> None:
    """place 番目に、OPTION_MARKS の印を描く。"""
    back, color, size = OPTION_MARKS[mark]
    left, top = OPTION_BOXES[place][0] + offset[0], OPTION_BOXES[place][1] + offset[1]
    margin = (40 - size) // 2
    for start, length, fill in ((0, 40, (20, 20, 20)), (3, 34, back), (margin, size, color)):
        image[top + start : top + start + length, left + start : left + start + length] = fill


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


def _draw_balloon(image: np.ndarray, text: str, offset: tuple[int, int]) -> None:
    x0, y0, x1, y1 = BALLOON_BOX
    dx, dy = offset
    cv2.rectangle(image, (x0 + dx, y0 + dy), (x1 + dx, y1 + dy), (255, 255, 255), -1)
    cv2.putText(image, text, (x0 + 40 + dx, y1 - 30 + dy), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 6)


# 選曲画面と演奏中
YELLOW = (86, 253, 249)
FADED_YELLOW = (205, 240, 237)  # 曲の一覧の枠の光が、点滅で消えかけたとき
LANE_COLORS = {"gray": (40, 40, 40), "red": (37, 23, 97), "purple": (58, 41, 67)}
SELECT_TITLE_BOX = (77, 56, 503, 102)
COURSE_FRAME_BOXES = [(115, 406, 362, 885), (368, 406, 615, 885), (621, 406, 868, 885), (873, 406, 1120, 885)]
SONG_FRAME_BOX = (420, 408, 1499, 711)  # 白いふちの外側
INTRO_HINT_BOX = (844, 795, 1075, 826)
PLAY_PANEL_BOX = (0, 290, 490, 530)
PLAY_LINE_ROWS = {"top": (276, 287), "bottom": (528, 539)}
SIDES = ("top", "bottom", "left", "right")


CARD_COLORS = ((40, 60, 230), (40, 160, 120), (160, 120, 40), (130, 30, 185))
URA_COLOR = (200, 60, 75)


def draw_select_song(image: np.ndarray, title: str, subtitle: str = "", stars: tuple[int, ...] = (3, 5, 7, 8), *,
                     ura: bool = False, place: int | None = None) -> np.ndarray:
    """選曲画面 image に、曲名・副題・★を描く。place は選んでいる場所で、None なら曲の一覧として描く。"""
    listing = place is None
    center, scale = (962, 1.5) if listing else (619, 1.5 * 0.925)
    (width, _), _ = cv2.getTextSize(title, cv2.FONT_HERSHEY_SIMPLEX, scale, 5)
    letters = np.zeros(image.shape[:2], np.uint8)
    cv2.putText(letters, title, (center - width // 2, 505 if listing else 292), cv2.FONT_HERSHEY_SIMPLEX, scale, 255, 5)
    image[cv2.dilate((letters > 127).astype(np.uint8), np.ones((13, 13), np.uint8)) > 0] = (0, 0, 0)
    image[letters > 127] = (255, 255, 255)
    if subtitle:
        (width, _), _ = cv2.getTextSize(subtitle, cv2.FONT_HERSHEY_SIMPLEX, 0.8, 2)
        cv2.putText(image, subtitle, (center - width // 2, 558 if listing else 346), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)
    for index, count in enumerate(stars):
        color = URA_COLOR if ura and index == 3 else CARD_COLORS[index]
        if listing:
            left, top, right, bottom = (int(495 + index * 234), 580, int(720 + index * 234), 694)
            x, y, pitch = 509.7 + index * 234.1, 681, 16
        else:
            box = COURSE_FRAME_BOXES[index]
            left, top, right, bottom = box[0] + 22, box[1] + 22, box[2] - 22, box[3] - 22
            x, y, pitch = (box[0] + 42.5, 794.5, 18) if index == place else (box[0] + 46.5, 787.2, 17)
        cv2.rectangle(image, (left, top), (right, bottom), color, -1)
        for number in range(10):
            spot = (round(x + number * pitch), round(y))
            cv2.circle(image, spot, 5 if number < count else 2, (255, 255, 255) if number < count else (120, 120, 120), -1)
    return image


# 難易度の選択の右上の自己ベスト。項目: 字の上端の y。右端の桁の中心は x = 1469.5 で、間隔は 24.6
BEST_ROWS = {"score": 197, "good": 243, "ok": 286, "bad": 331, "combo": 374, "renda": 417}


def draw_best(image: np.ndarray, place: int, values: tuple[int, ...], crown: int = 0, *, shinuchi: bool = True,
              back: tuple[int, int, int] = (250, 250, 250)) -> np.ndarray:
    """選んでいる難易度の自己ベスト（スコア・良・可・不可・最大コンボ・連打）と王冠を描く。crown の 0 は薄い印だけ。"""
    cv2.rectangle(image, (1180, 140), (1510, 465), back, -1)
    for top, value in zip(BEST_ROWS.values(), values, strict=True):
        for slot, char in enumerate(reversed(str(value))):
            width = 8 if char == "1" else 21
            x = round(1469.5 - slot * 24.6 - (width - 1) / 2)
            image[top : top + 24, x : x + width][glyph(char, width, 24) > 0] = (20, 20, 20)
    if shinuchi:
        cv2.rectangle(image, (1448, 147), (1485, 183), (20, 20, 20), 5)
        cv2.rectangle(image, (1460, 159), (1473, 171), (20, 20, 20), -1)
    x0, y0 = COURSE_FRAME_BOXES[place][0] + 100, 437
    cv2.rectangle(image, (x0 - 8, y0 - 5), (x0 + 55, y0 + 52), (225, 240, 245), -1)
    if crown == 0:
        cv2.rectangle(image, (x0, y0), (x0 + 45, y0 + 42), (130, 140, 150), 2)
        return image
    cv2.rectangle(image, (x0, y0), (x0 + 45, y0 + 42), (0, 0, 0), -1)
    cv2.rectangle(image, (x0 + 5, y0 + 5), (x0 + 40, y0 + 37), (235, 225, 210), -1)
    colors = {2: [(220, 150, 40)], 3: [(20, 190, 240)] * 4, 4: [(20, 190, 240)] * 2 + [(60, 220, 60), (230, 60, 200)]}
    for index, color in enumerate(colors[crown]):
        cv2.rectangle(image, (x0 + 7 + index * 8, y0 + 8), (x0 + 13 + index * 8, y0 + 34), color, -1)
    return image


def course_select_screen(selected: tuple[int, ...]) -> np.ndarray:
    """難易度の選択。selected は黄色い枠を付ける場所（左から 0〜3）。"""
    image = _patterned_background()
    cv2.circle(image, (480, 130), 60, (255, 255, 255), -1)  # 見出しの後ろを流れる白い雲
    x0, y0, x1, y1 = SELECT_TITLE_BOX
    letters = np.zeros(image.shape[:2], np.uint8)
    for left in np.linspace(x0, x1 - 29, 9).astype(int):
        letters[y0 : y1 + 1, left : left + 30] = glyph("C", 30, y1 - y0 + 1)
    image[cv2.dilate(letters, np.ones((13, 13), np.uint8)) > 0] = (0, 0, 0)
    image[letters > 0] = (255, 255, 255)
    cv2.rectangle(image, (77, 140), (1160, 971), (225, 240, 245), -1)
    for place, box in enumerate(COURSE_FRAME_BOXES):
        cv2.rectangle(image, (box[0] + 10, box[1] + 10), (box[2] - 10, box[3] - 10), (170, 200, 150), -1)
        if place in selected:
            _draw_frame(image, box, SIDES, YELLOW)
    return image


def song_list_screen(sides: tuple[str, ...] = SIDES, glow: tuple[int, int, int] = YELLOW) -> np.ndarray:
    """曲の一覧。sides は中央の枠のうち、白いふちを付ける辺。glow はその外側の光の色。"""
    image = _patterned_background()
    x0, y0, x1, y1 = SONG_FRAME_BOX
    cv2.rectangle(image, (x0 - 16, y0 - 16), (x1 + 16, y1 + 16), glow, -1)
    cv2.rectangle(image, (x0, y0), (x1, y1), (24, 78, 240), -1)
    cv2.rectangle(image, (x0 + 68, y0 + 14), (x1 - 70, y1 - 14), (222, 239, 248), -1)
    _draw_frame(image, SONG_FRAME_BOX, sides, (255, 255, 255))
    return image


def intro_screen(title: str, *, hint: bool = True, characters: bool = True, subtitle: str = "") -> np.ndarray:
    """曲の始まりの前に曲名を出す画面。曲名の字は、リザルト画面の 1.25 倍。

    hint は、いつも同じ場所に出る「ゲームのヒント」の代わりの字。characters は、曲名の横に来る縁のある白い絵。
    subtitle は、曲名の下に小さく出る、白い縁の付いた黒い字。
    """
    color = (60, 110, 235)
    image = np.zeros((1080, 1920, 3), np.uint8)
    cv2.rectangle(image, (0, 0), (1919, 1079), color, -1)
    source = image.copy()
    draw_title(source, title)
    band = cv2.resize(source[36:110], None, fx=1.25, fy=1.25, interpolation=cv2.INTER_LINEAR)
    filled = np.flatnonzero((band.min(axis=2) > 200).any(axis=0))
    left = 960 - int(filled[0] + filled[-1]) // 2
    visible = slice(max(0, -left), min(band.shape[1], 1920 - left))
    image[396 : 396 + band.shape[0], left + visible.start : left + visible.stop] = band[:, visible]
    if characters:
        for x, y in ((1540, 430), (1590, 455), (345, 440)):
            cv2.circle(image, (x, y), 14, (0, 0, 0), -1)
            cv2.circle(image, (x, y), 9, (255, 255, 255), -1)
    if subtitle:
        (width, _), _ = cv2.getTextSize(subtitle, cv2.FONT_HERSHEY_SIMPLEX, 1, 3)
        canvas = np.zeros(image.shape[:2], np.uint8)
        cv2.putText(canvas, subtitle, (960 - width // 2, 536), cv2.FONT_HERSHEY_SIMPLEX, 1, 255, 3)
        letters = canvas > 127
        image[cv2.dilate(letters.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0] = (255, 255, 255)
        image[letters] = (0, 0, 0)
    if hint:
        x0, y0, x1, y1 = INTRO_HINT_BOX
        letters = np.zeros(image.shape[:2], np.uint8)
        for x in np.linspace(x0, x1 - 25, 7).astype(int):
            letters[y0 : y1 + 1, x : x + 26] = glyph("C", 26, y1 - y0 + 1)
        image[cv2.dilate(letters, np.ones((9, 9), np.uint8)) > 0] = (0, 0, 0)
        image[letters > 0] = (255, 255, 255)
    return image


def playing_screen(*, panel: bool = True, lane: str | None = "gray", lines: tuple[str, ...] = ("top", "bottom"),
                   notes: tuple[int, ...] = (), banner: bool = False) -> np.ndarray:
    """演奏中。lane は帯の色で、None なら帯も線も無い。lines は帯の上下に付ける黒い線。

    notes は帯に描く、音符の代わりの円の中心の x。banner は帯を覆う、祝いの表示。
    """
    image = _patterned_background()
    x0, y0, x1, y1 = PLAY_PANEL_BOX
    if lane:
        cv2.rectangle(image, (x1 + 1, y0 - 2), (1919, y1 - 3), LANE_COLORS[lane], -1)
        for line in lines:
            top, bottom = PLAY_LINE_ROWS[line]
            cv2.rectangle(image, (x1 + 1, top), (1919, bottom), (0, 0, 0), -1)
    if banner:
        cv2.rectangle(image, (560, y0 + 10), (1860, y1 - 12), (40, 170, 250), -1)
    if panel:
        cv2.rectangle(image, (x0, y0), (x1, y1), (40, 50, 225), -1)
        cv2.circle(image, (100, 410), 70, (133, 24, 219), -1)
        cv2.putText(image, "123456", (200, 380), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 6)
    for i, x in enumerate(notes):
        cv2.circle(image, (x, (y0 + y1) // 2), 60, (255, 255, 255), -1)
        cv2.circle(image, (x, (y0 + y1) // 2), 50, ((40, 70, 240), (200, 180, 90))[i % 2], -1)
    return image


def _patterned_background() -> np.ndarray:
    image = np.zeros((1080, 1920, 3), np.uint8)
    cv2.rectangle(image, (0, 0), (1919, 1079), (90, 160, 80), -1)
    for x in range(0, 1920, 160):
        for y in range(0, 1080, 160):
            cv2.circle(image, (x, y), 50, (120, 190, 110), -1)
    return image


def _draw_frame(image: np.ndarray, box: tuple[int, int, int, int], sides: tuple[str, ...],
                color: tuple[int, int, int]) -> None:
    """box を外側とする、太さ 8 の枠。"""
    x0, y0, x1, y1 = box
    bars = {
        "top": (x0, y0, x1, y0 + 7),
        "bottom": (x0, y1 - 7, x1, y1),
        "left": (x0, y0, x0 + 7, y1),
        "right": (x1 - 7, y0, x1, y1),
    }
    for side in sides:
        left, top, right, bottom = bars[side]
        cv2.rectangle(image, (left, top), (right, bottom), color, -1)
