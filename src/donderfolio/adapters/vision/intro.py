"""曲の始まりの前に数秒出る、曲名と副題の画面。やり直したときにも出る。実測は docs/screen-layout.md。"""
import cv2
import numpy as np

from donderfolio.application.ports import OcrInput

from .frame import normalize
from .layout import (
    INTRO_HINT,
    INTRO_HINT_AREA,
    INTRO_SUBTITLE_AREA,
    INTRO_SUBTITLE_MIDDLE,
    INTRO_TITLE_AREA,
    INTRO_TITLE_CENTER,
)
from .title import TitleArea, find_letters
from .title_ocr import ResultTitle

HINT_SHIFT = 3  # 「ゲームのヒント」の字の端の、許すずれ
# 字を囲む範囲のうち、はっきり白い画素の割合の下限。切り替わりの途中は、前後の画面が透けて字が白くならない
HINT_WHITE_MIN = 0.12
WHITE_MIN = 235

# 曲名の字は、リザルト画面の 1.25 倍の大きさ。同じ大きさに縮めると、OCR に渡す大きさ、
# 字の読み落としに気づくための幅の上限、覚えた曲名の画像を、リザルト画面と共有できる
TITLE_SCALE = 1 / 1.25
MARGIN = 5  # 端の字の周りも OCR に渡せるよう、曲名を探す領域より広く切り出す幅。縮めると MARGIN_SMALL になる
MARGIN_SMALL = 4
CENTER_SHIFT = 8  # 縮めた後の、曲名の中心の許すずれ。字の形による差で、実測では最大 5

SUBTITLE_DARK_MAX = 120  # 副題の字があるとみなす暗さ。BGR のどれもがこれ以下。背景の柄は、どれかの色が明るい

GAP_MAX = 80  # 縮めた後の、曲名の中で字の無い幅の上限。全角の空白 1 つ（1 字は 48 ほど）より広く取る


class IntroTitleCutter:
    """application の TitleCutter を満たす。プレイ開始画面でなければ None。"""

    def cut(self, image: np.ndarray) -> ResultTitle | None:
        screen = normalize(image)
        if not is_intro(screen):
            return None
        x0, y0, x1, y1 = INTRO_TITLE_AREA
        band = cv2.resize(screen[y0 - MARGIN : y1 + 1 + MARGIN, x0 - MARGIN : x1 + 1 + MARGIN], None, fx=TITLE_SCALE, fy=TITLE_SCALE,
                          interpolation=cv2.INTER_AREA)
        height, width = band.shape[:2]
        letters = find_letters(band, (MARGIN_SMALL, MARGIN_SMALL, width - 1 - MARGIN_SMALL, height - 1 - MARGIN_SMALL))
        area = None if letters is None else _centered(letters, (INTRO_TITLE_CENTER - x0 + MARGIN) * TITLE_SCALE)
        return None if area is None else ResultTitle(band, area)

    def cut_subtitle(self, image: np.ndarray) -> list[OcrInput] | None:
        """application の SubtitleCutter を満たす。副題は黒い字に白い縁なので、色を反転して曲名と同じように切り出す。"""
        screen = normalize(image)
        if self.cut(screen) is None:  # 曲名が出ていなければ、副題もまだ出ていないかもしれない
            return None
        x0, y0, x1, y1 = INTRO_SUBTITLE_MIDDLE
        if not (screen[y0 : y1 + 1, x0 : x1 + 1].max(axis=2) <= SUBTITLE_DARK_MAX).any():
            return []
        inverted = 255 - screen
        letters = find_letters(inverted, INTRO_SUBTITLE_AREA)
        area = None if letters is None else _centered(letters, INTRO_TITLE_CENTER)
        return None if area is None else ResultTitle(inverted, area).ocr_inputs()


def is_intro(image: np.ndarray) -> bool:
    """曲名によらず同じ場所に出る「ゲームのヒント」の字で見分ける。使えない画像は ValueError。"""
    screen = normalize(image)
    letters = find_letters(screen, INTRO_HINT_AREA)
    if letters is None:
        return False
    height, width = letters.mask.shape
    edges = (letters.x, letters.y, letters.x + width - 1, letters.y + height - 1)
    if any(abs(a - b) > HINT_SHIFT for a, b in zip(edges, INTRO_HINT, strict=True)):
        return False
    x0, y0, x1, y1 = INTRO_HINT
    return bool((screen[y0 : y1 + 1, x0 : x1 + 1].min(axis=2) >= WHITE_MIN).mean() >= HINT_WHITE_MIN)


def _centered(letters: TitleArea, center: float) -> TitleArea | None:
    """中央揃えになる一番広い範囲だけを残す。曲名の左右で動くキャラクターの、縁のある白を除くため。"""
    filled = np.flatnonzero(letters.mask.any(axis=0))
    breaks = np.flatnonzero(np.diff(filled) > 1)
    starts = filled[np.concatenate(([0], breaks + 1))]
    ends = filled[np.concatenate((breaks, [len(filled) - 1]))]
    middle = center - letters.x
    # 中心を挟んで、大きな切れ目なく続くところまで。左右の絵がたまたま対称な位置に来ることもあるため
    wide = np.flatnonzero(starts[1:] - ends[:-1] - 1 > GAP_MAX)
    groups = np.searchsorted(wide, np.arange(len(starts)), side="left")
    near = [g for g in np.unique(groups) if starts[groups == g][0] <= middle <= ends[groups == g][-1]]
    if not near:
        return None
    starts, ends = starts[groups == near[0]], ends[groups == near[0]]
    centers = letters.x + (starts[:, None] + ends[None, :]) / 2
    widths = np.where(abs(centers - center) <= CENTER_SHIFT, ends[None, :] - starts[:, None] + 1, 0)
    if widths.max() <= 0:
        return None
    first, last = np.unravel_index(widths.argmax(), widths.shape)
    left, right = int(starts[first]), int(ends[last])
    part = letters.mask[:, left : right + 1]
    rows = np.flatnonzero(part.any(axis=1))
    top, bottom = int(rows[0]), int(rows[-1])
    return TitleArea(part[top : bottom + 1].copy(), letters.x + left, letters.y + top)
