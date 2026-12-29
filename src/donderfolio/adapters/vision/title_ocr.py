"""曲名を OCR に渡す画像に整え、OCR の答えから曲名の部分を取り出す。

根拠は、リザルト画像から切り出した 177 曲の曲名を、1,125 曲の楽曲リストと突き合わせた実測。
正しく決まった曲の数は、白黒の形を 2 倍に拡大して渡すと 69、濃淡を残すと等倍で 86、0.6 倍で 97、
44/60 に縮めて英字で挟むと 98、30/60 では 76（ほかに 1 曲が違う曲名）。4 枚を合わせると 120 で、違う曲名は 0。
挟むのは、1〜3 字の曲名だけを渡すと OCR が何も返さないことが多いため。
"""
import re
from dataclasses import dataclass

import cv2
import numpy as np

from donderfolio.application.ports import OcrInput
from donderfolio.domain.song_match import normalize as normalize_text

from .frame import normalize
from .title import TitleArea, find_title_area

# 字の濃淡。白黒の形より、縁の濃淡を残したほうがよく読めた
DARK_MAX = 120  # RGB の最小がこれ以下なら、縁の黒とみなして真っ白にする
CONTRAST = 2
LETTER_REACH = 2  # 字からこの距離までを残す。黒い縁の内側なので、背景は入らない

PLAIN_SCALES = (1.0, 0.6)  # 曲名だけの画像。拡大すると悪くなった
FRAMED_SCALES = (44 / 60, 30 / 60)  # 英字で挟む画像
MARGIN_X = 60
MARGIN_Y = 40

# 挟む英字。描き方は実測したときのもの
BEFORE = "Title:"
AFTER = "is OK."
ROW_HEIGHT = 60
WORD_GAP = 12
FONT = cv2.FONT_HERSHEY_DUPLEX
FONT_SCALE = 1.3
FONT_THICKNESS = 3

WHITE = 255
_NEAR = np.ones((LETTER_REACH * 2 + 1, LETTER_REACH * 2 + 1), np.uint8)

_HEAD = "title"
_HEAD_MARKS = ":;.,・"  # コロンと、その読み違い
_TAIL = re.compile(r"is[o0]k?[^\w]*$")


@dataclass(frozen=True)
class ResultTitle:
    """画面から切り出した曲名。application の CutTitle を満たす。"""

    screen: np.ndarray  # 字の大きさが、1920×1080 のリザルト画面と同じ画像
    area: TitleArea

    @property
    def mask(self) -> np.ndarray:
        return self.area.mask

    def ocr_inputs(self) -> list[OcrInput]:
        title = _dark_letters(self.screen, self.area)
        plain = [OcrInput(_with_margin(_shrink(title, scale)), lambda text: text) for scale in PLAIN_SCALES]
        framed = [OcrInput(_with_margin(_framed(_shrink(title, scale))), title_between)
                  for scale in FRAMED_SCALES]
        return plain + framed


class ResultTitleCutter:
    """application の TitleCutter を満たす。"""

    def cut(self, image: np.ndarray) -> ResultTitle | None:
        screen = normalize(image)
        area = find_title_area(screen)
        return None if area is None else ResultTitle(screen, area)


def title_between(text: str) -> str | None:
    """英字で挟んだ画像を読んだ text の、挟まれた部分（比べるための形）。英字のどちらかが見つからなければ None。

    「title」の 1 字の読み違いは、続く記号が読めているときだけ許す。記号も無いと 1 字の読み落としと
    区別できず、曲名の頭の字まで取り除くおそれがあるため。
    """
    read = normalize_text(text)
    head, rest = read[: len(_HEAD)], read[len(_HEAD) :]
    marked = rest != "" and rest[0] in _HEAD_MARKS
    if len(head) < len(_HEAD) or sum(a != b for a, b in zip(head, _HEAD, strict=True)) > int(marked):
        return None
    if marked:
        rest = rest[1:]
    tail = _TAIL.search(rest)
    return None if tail is None else rest[: tail.start()]


def _dark_letters(screen: np.ndarray, area: TitleArea) -> np.ndarray:
    """白い地に、濃淡のある黒い字。字の周りの LETTER_REACH までを含む。"""
    near = cv2.dilate(np.pad(area.mask, LETTER_REACH), _NEAR) > 0
    height, width = near.shape
    top, left = area.y - LETTER_REACH, area.x - LETTER_REACH
    lightness = screen[top : top + height, left : left + width].min(axis=2).astype(np.int32)
    dark = WHITE - np.clip((lightness - DARK_MAX) * CONTRAST, 0, WHITE)
    return np.where(near, dark, WHITE).astype(np.uint8)


def _shrink(title: np.ndarray, scale: float) -> np.ndarray:
    height, width = title.shape
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return title if scale == 1 else cv2.resize(title, size, interpolation=cv2.INTER_AREA)


def _framed(title: np.ndarray) -> np.ndarray:
    top = (ROW_HEIGHT - title.shape[0]) // 2
    row = np.full((ROW_HEIGHT, title.shape[1]), WHITE, np.uint8)
    row[top : top + title.shape[0]] = title
    gap = np.full((ROW_HEIGHT, WORD_GAP), WHITE, np.uint8)
    return np.hstack([_word(BEFORE), gap, row, gap, _word(AFTER)])


def _word(text: str) -> np.ndarray:
    """高さ ROW_HEIGHT の行の中央に描いた英字。左右に余りは無い。"""
    (width, height), _ = cv2.getTextSize(text, FONT, FONT_SCALE, FONT_THICKNESS)
    side = FONT_THICKNESS * 2  # 線の太さが、測った幅からはみ出す分
    row = np.full((ROW_HEIGHT, width + side * 2), WHITE, np.uint8)
    cv2.putText(row, text, (side, (ROW_HEIGHT + height) // 2), FONT, FONT_SCALE, 0, FONT_THICKNESS, cv2.LINE_AA)
    columns = np.flatnonzero((row < WHITE).any(axis=0))
    return row[:, columns[0] : columns[-1] + 1]


def _with_margin(letters: np.ndarray) -> np.ndarray:
    padded = np.pad(letters, ((MARGIN_Y, MARGIN_Y), (MARGIN_X, MARGIN_X)), constant_values=WHITE)
    return cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR)
