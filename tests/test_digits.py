import cv2
import numpy as np
import pytest

from donderfolio.adapters.vision.digits import split_digits
from donderfolio.adapters.vision.frame import normalize
from donderfolio.adapters.vision.layout import RESULT_DIGITS
from donderfolio.domain.play import PlayResult
from tests.synthetic import digit_box, glyph, result_screen

FIELDS = list(RESULT_DIGITS)
SMALL_FIELDS = [name for name in FIELDS if name != "score"]
both_backgrounds = pytest.mark.parametrize("cleared", [True, False])
every_field = pytest.mark.parametrize("name", FIELDS)


def screen(name, value, **options):
    return result_screen(PlayResult(**{name: value}), **options)


def split(image, name):
    return split_digits(image, RESULT_DIGITS[name])


def assert_digits(masks, value):
    """桁の数と順番、余分な白が混ざっていないことを、描いた字形と比べて確かめる。"""
    assert masks is not None
    assert len(masks) == len(str(value))
    for mask, char in zip(masks, str(value), strict=True):
        assert np.array_equal(mask, glyph(char, mask.shape[1], mask.shape[0]))


@both_backgrounds
def test_splits_all_fields_in_order(cleared):
    values = {"score": 723456, "good": 208, "ok": 59, "bad": 10, "combo": 1467, "renda": 63}
    image = result_screen(PlayResult(**values), cleared=cleared)
    for name, value in values.items():
        assert_digits(split(image, name), value)


@both_backgrounds
@every_field
def test_every_digit_is_one_piece(name, cleared):
    for digit in range(10):
        assert_digits(split(screen(name, digit, cleared=cleared), name), digit)
        value = int(f"1{digit}{digit}1")
        assert_digits(split(screen(name, value, cleared=cleared), name), value)


@both_backgrounds
@every_field
def test_allows_small_shifts(name, cleared):
    for dx in (-2, 0, 2):
        for dy in (-2, 0, 2):
            for value in (7, 1, 4081, 9111):
                image = screen(name, value, cleared=cleared, offset=(dx, dy))
                assert_digits(split(image, name), value)


@every_field
@pytest.mark.parametrize("offset", [(6, 0), (-12, 0), (0, 6), (0, -6)])
def test_rejects_large_shifts(name, offset):
    assert split(screen(name, 208, offset=offset), name) is None


@both_backgrounds
@every_field
@pytest.mark.parametrize("size", [(1280, 720), (3840, 2160)])
def test_works_after_normalizing(name, cleared, size):
    image = cv2.resize(screen(name, 2081, cleared=cleared), size, interpolation=cv2.INTER_AREA)
    masks = split(normalize(image), name)
    assert masks is not None and len(masks) == 4


def test_seven_digit_score():
    assert_digits(split(screen("score", 1002340), "score"), 1002340)


@every_field
@pytest.mark.parametrize("level", [0, 255])
def test_blank_image_is_none(name, level):
    assert split(np.full((1080, 1920, 3), level, np.uint8), name) is None


@both_backgrounds
@every_field
def test_no_digits_is_none(name, cleared):
    assert split(result_screen(PlayResult(), cleared=cleared), name) is None


@both_backgrounds
@every_field
@pytest.mark.parametrize("slot", [0, 1])
def test_missing_digit_is_none(name, cleared, slot):
    image = screen(name, 208, cleared=cleared)
    image[digit_box(name, slot)] = screen(name, None, cleared=cleared)[digit_box(name, slot)]
    assert split(image, name) is None


@both_backgrounds
@every_field
@pytest.mark.parametrize("slot", [0, 1, 2])
@pytest.mark.parametrize("color", [(0, 0, 0), (128, 128, 128), (255, 255, 255)])
@pytest.mark.parametrize("part", ["top", "bottom", "left", "right"])
def test_partly_hidden_digit_is_none(name, cleared, slot, color, part):
    image = screen(name, 888, cleared=cleared)
    area = image[digit_box(name, slot)]
    height, width = area.shape[:2]
    hidden = {
        "top": np.s_[: height // 2],
        "bottom": np.s_[height // 2 :],
        "left": np.s_[:, : width * 3 // 5],
        "right": np.s_[:, width * 2 // 5 :],
    }[part]
    area[hidden] = color
    assert split(image, name) is None


@every_field
def test_wrong_pitch_is_none(name):
    image = screen(name, 208)
    y, x = digit_box(name, 2)
    digit = image[y, x].copy()
    image[y, x] = screen(name, None)[y, x]
    image[y, slice(x.start - 8, x.stop - 8)] = digit
    assert split(image, name) is None


def test_unexplained_white_near_the_score_is_none():
    image = screen("score", 208)
    image[600:624, 800:805] = 255
    assert split(image, "score") is None


def test_sparkles_near_the_score_are_ignored():
    # 自己ベスト更新のときに出る。実測の最大は高さ 22
    image = screen("score", 208)
    image[595:617, 800:810] = 255
    image[640:646, 1000:1006] = 255
    assert len(split(image, "score")) == 3


@pytest.mark.parametrize("name", SMALL_FIELDS)
def test_unexplained_white_near_the_others_is_none(name):
    image = screen(name, 8, cleared=False)
    y, x = digit_box(name, 3)
    image[y.start + 5 : y.stop - 5, x] = 255
    assert split(image, name) is None


def test_rejects_unnormalized_frame():
    with pytest.raises(ValueError):
        split(np.zeros((720, 1280, 3), np.uint8), "score")
