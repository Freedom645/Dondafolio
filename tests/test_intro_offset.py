"""枠の中で片寄る字が端にある曲名を、プレイ開始画面から欠けずに切り出す。字は四角で代える。"""
from functools import cache

import cv2
import numpy as np
import pytest

from donderfolio.adapters.vision import intro
from donderfolio.adapters.vision.intro import IntroTitleCutter
from tests.synthetic import intro_screen

# 1 字の枠（画面で 60）の中の四角 (左, 幅, 上, 高さ)。上は字の一番上から数える
CELL = 60
WIDE = [(3, 54, 0, 56)]
STROKES = [(4, 10, 4, 46), (26, 28, 4, 46)]  # 左の線が離れた字
THIN = [(6, 12, 6, 36), (36, 10, 6, 32)]  # 2 本の線だけの字
MARK = [(25, 10, 0, 36), (25, 10, 44, 10)]  # 「！」のように、細くて中央
CLOSE = [(4, 20, 22, 34)]  # 「」」のように左へ寄る
OPEN = [(36, 20, 0, 34)]  # 「「」のように右へ寄る
STOP = [(4, 14, 42, 14)]  # 「。」のように左下へ寄る
MIDDLE = [(24, 12, 22, 12)]  # 「・」のように小さくて中央
LONG = [WIDE] * 8

TOP, CENTER = 408, 960
BAND = slice(380, 491)  # 曲名の周りの行

ENDINGS = {"mark": [MARK], "two marks": [MARK, MARK], "three marks": [MARK] * 3, "close": [CLOSE],
           "mark close": [MARK, CLOSE], "stop": [STOP], "middle": [MIDDLE]}
STARTINGS = {"open": [OPEN], "middle": [MIDDLE], "mark": [MARK], "two marks": [MARK, MARK]}
ONE_END = {
    **{f"end {name}": [*LONG, *cells] for name, cells in ENDINGS.items()},
    **{f"strokes, end {name}": [STROKES, *LONG, *cells] for name, cells in ENDINGS.items()},
    **{f"thin, end {name}": [THIN, *LONG, *cells] for name, cells in ENDINGS.items()},
    **{f"start {name}": [*cells, *LONG] for name, cells in STARTINGS.items()},
}
BOTH_ENDS = {f"start {a}, end {b}": [*x, *LONG, *y] for a, x in STARTINGS.items() for b, y in ENDINGS.items()}
OFFSET = {**ONE_END, **BOTH_ENDS}
ORDINARY = {"wide": LONG, "start strokes": [STROKES, *LONG], "end strokes": [*LONG, STROKES],
            "start thin": [THIN, *LONG], "end thin": [*LONG, THIN]}


def titles(cells):
    return pytest.mark.parametrize("cells", cells.values(), ids=cells)


@cache
def blank_screen():
    image = intro_screen("a", characters=False)
    image[BAND] = (60, 110, 235)
    return image


def draw(cells, whites=()):
    """枠ごと中央に置いた曲名の画面と、字の左端と右端。whites は白い円の (左右の向き, 字の端からのすき間, 直径)。"""
    image = blank_screen().copy()
    band = image[BAND]
    left = CENTER - len(cells) * CELL // 2
    top = TOP - BAND.start
    boxes = [(left + i * CELL + x, top + y, w, h) for i, cell in enumerate(cells) for x, w, y, h in cell]
    x0, x1 = min(x for x, *_ in boxes), max(x + w for x, _, w, _ in boxes)
    letters = np.zeros(band.shape[:2], np.uint8)
    for x, y, w, h in boxes:
        letters[y : y + h, x : x + w] = 1
    for side, gap, size in whites:
        x = x1 + gap if side > 0 else x0 - gap - size
        cv2.circle(letters, (x + size // 2, top + 28), size // 2, 1, -1)
    band[cv2.dilate(letters, np.ones((9, 9), np.uint8)) > 0] = 0
    band[letters > 0] = 255
    return image, x0, x1


def cut(cells, whites=()):
    return IntroTitleCutter().cut(draw(cells, whites)[0]).mask


def assert_whole(cells, whites=()):
    _, x0, x1 = draw(cells)
    mask = cut(cells, whites)
    assert abs(mask.shape[1] - (x1 - x0) * intro.TITLE_SCALE) <= 2, whites
    np.testing.assert_array_equal(mask, cut(cells))


@titles({**OFFSET, **ORDINARY})
def test_the_whole_title_is_kept(cells):
    assert_whole(cells)


@pytest.mark.parametrize("cells", [
    [*LONG, MARK], [*LONG, MARK, MARK], [STROKES, *LONG, MARK], [*LONG, CLOSE], [*LONG, STOP], [OPEN, *LONG],
    [MARK, *LONG], [MARK, MARK, *LONG]])
def test_these_titles_need_the_wider_shift(cells, monkeypatch):
    """許すずれを広げなければ欠ける形であることを確かめる。"""
    monkeypatch.setattr(intro, "OFFSET_MAX", 0)
    _, x0, x1 = draw(cells)
    assert cut(cells).shape[1] < (x1 - x0) * intro.TITLE_SCALE - 5


@titles(OFFSET)
def test_distant_whites_are_left_out(cells):
    for whites in ([(-1, 70, 18)], [(1, 70, 18)], [(-1, 130, 18), (1, 130, 18)]):
        assert_whole(cells, whites)


@titles(ONE_END)
def test_a_white_next_to_the_ordinary_end_is_left_out(cells):
    """片寄る字と反対側の、曲名のすぐ隣の白。"""
    _, x0, x1 = draw(cells)
    side = 1 if (x0 + x1) / 2 > CENTER else -1
    for gap in range(12, 60, 6):
        for size in (18, 26, 40):
            assert_whole(cells, [(side, gap, size)])


@titles({**OFFSET, **ORDINARY})
def test_no_white_is_newly_included(cells, monkeypatch):
    """許すずれを広げる前に除けていた白は、広げた後も除ける。"""
    whole = cut(cells)
    singles = [[(side, gap, size)] for side in (-1, 1) for gap in range(12, 64, 6) for size in (14, 20, 34)]
    pairs = [[(-1, a, b), (1, c, d)] for a in (12, 30, 48) for b in (18, 34) for c in (12, 30, 48) for d in (18, 34)]
    for whites in singles + pairs:
        with monkeypatch.context() as patch:
            patch.setattr(intro, "OFFSET_MAX", 0)
            before = cut(cells, whites)
        if np.array_equal(before, whole):
            np.testing.assert_array_equal(cut(cells, whites), whole, err_msg=str(whites))
