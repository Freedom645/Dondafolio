import cv2
import numpy as np
import pytest

from donderfolio.adapters.vision.digit_reader import SIZE, learn_digits, read_digits
from donderfolio.adapters.vision.digits import split_digits
from donderfolio.adapters.vision.frame import normalize
from donderfolio.adapters.vision.layout import RESULT_DIGITS
from donderfolio.adapters.vision.templates import load_templates, save_templates
from donderfolio.domain.play import PlayResult
from tests.synthetic import glyph, result_screen

FIELDS = list(RESULT_DIGITS)
# 合わせて 0〜9 がそろう。小さい字は 5 項目で分け合う
LEARNED = [
    {"score": 987650, "good": 120, "ok": 34, "bad": 5, "combo": 678, "renda": 9},
    {"score": 123400, "good": 101, "ok": 20, "bad": 3, "combo": 456, "renda": 78},
]
OTHERS = [
    {"score": 723456, "good": 208, "ok": 59, "bad": 10, "combo": 1467, "renda": 63},
    {"score": 1002340, "good": 943, "ok": 0, "bad": 86, "combo": 5072, "renda": 111},
    {"score": 889, "good": 7, "ok": 68, "bad": 95, "combo": 3240, "renda": 1010},
]


def split(image, name):
    return split_digits(image, RESULT_DIGITS[name])


def masks_of(name, value):
    return split(result_screen(PlayResult(**{name: value})), name)


def read_all(templates, image):
    return {name: read_digits(templates, name, split(image, name)) for name in FIELDS}


def count(templates):
    return sum(len(images) for images in templates.values())


@pytest.fixture
def templates():
    result = {}
    for values in LEARNED:
        image = result_screen(PlayResult(**values))
        for name, value in values.items():
            assert learn_digits(result, name, split(image, name), value)
    return result


@pytest.mark.parametrize("cleared", [True, False])
@pytest.mark.parametrize("values", OTHERS)
def test_reads_values_it_has_not_learned(templates, values, cleared):
    assert read_all(templates, result_screen(PlayResult(**values), cleared=cleared)) == values


@pytest.mark.parametrize("dx", [-2, 0, 2])
@pytest.mark.parametrize("dy", [-2, 0, 2])
def test_reads_shifted_screens(templates, dx, dy):
    for values in OTHERS:
        assert read_all(templates, result_screen(PlayResult(**values), offset=(dx, dy))) == values


@pytest.mark.parametrize("size", [(1280, 720), (1600, 900), (2560, 1440), (3840, 2160)])
def test_reads_other_resolutions(templates, size):
    for values in OTHERS:
        image = cv2.resize(result_screen(PlayResult(**values)), size, interpolation=cv2.INTER_AREA)
        assert read_all(templates, normalize(image)) == values


def test_nothing_learned_is_none():
    assert read_all({}, result_screen(PlayResult(**OTHERS[0]))) == dict.fromkeys(FIELDS)


@pytest.mark.parametrize("name", ["score", "good"])
@pytest.mark.parametrize("missing", range(10))
def test_incomplete_set_is_none(name, missing):
    templates = {}
    for digit in range(10):
        if digit != missing:
            assert learn_digits(templates, name, masks_of(name, digit), digit)
    for digit in range(10):
        assert read_digits(templates, name, masks_of(name, digit)) is None
    assert learn_digits(templates, name, masks_of(name, missing), missing)
    assert read_digits(templates, name, masks_of(name, missing)) == missing


def test_sizes_are_learned_separately():
    templates = {}
    for digit in range(10):
        assert learn_digits(templates, "good", masks_of("good", digit), digit)
    assert read_digits(templates, "renda", masks_of("renda", 63)) == 63
    assert read_digits(templates, "score", masks_of("score", 63)) is None


STRANGE = {
    "filled": np.full((33, 23), 255, np.uint8),
    "empty": np.zeros((33, 23), np.uint8),
    "striped": np.repeat(np.array([[255], [0], [0]] * 11, np.uint8), 23, axis=1),
    **{char: glyph(char, 23, 33) for char in "XHMT+"},
}


@pytest.mark.parametrize("shape", STRANGE)
def test_unknown_shape_makes_the_whole_value_none(templates, shape):
    two, zero = masks_of("good", 20)
    assert read_digits(templates, "good", [STRANGE[shape]]) is None
    assert read_digits(templates, "good", [two, STRANGE[shape], zero]) is None


def test_ambiguous_digit_is_none(templates):
    # 同じ形を別の数字としても覚えてしまったら、どちらとも決めない
    assert learn_digits(templates, "good", masks_of("good", 3), 8)
    assert read_digits(templates, "good", masks_of("good", 3)) is None
    assert read_digits(templates, "good", masks_of("good", 7)) == 7


def test_leading_zero_is_none(templates):
    zero, five = masks_of("good", 0), masks_of("good", 5)
    assert read_digits(templates, "good", zero) == 0
    assert read_digits(templates, "good", zero + five) is None
    assert read_digits(templates, "good", zero + zero) is None


def test_unsplit_digits_are_none(templates):
    assert read_digits(templates, "good", None) is None
    assert read_digits(templates, "good", []) is None


@pytest.mark.parametrize("value", [20, 2080])
def test_does_not_learn_when_the_length_differs(templates, value):
    before = count(templates)
    bold = [cv2.dilate(mask, np.ones((5, 5), np.uint8)) for mask in masks_of("good", 208)]
    assert not learn_digits(templates, "good", bold, value)
    assert not learn_digits(templates, "good", None, value)
    assert count(templates) == before


def test_does_not_learn_negative_values():
    with pytest.raises(ValueError):
        learn_digits({}, "good", masks_of("good", 20), -5)


def test_same_samples_are_not_added_twice(templates):
    assert count(templates) == 20
    assert learn_digits(templates, "good", masks_of("good", 1023), 1023)
    assert count(templates) == 20


def test_keeps_different_samples_of_a_digit(templates):
    before = count(templates)
    bold = cv2.dilate(masks_of("good", 7)[0], np.ones((5, 5), np.uint8))
    assert learn_digits(templates, "good", [bold], 7)
    assert count(templates) == before + 1
    assert read_digits(templates, "good", [bold]) == 7
    assert read_digits(templates, "good", masks_of("good", 7)) == 7


def test_narrow_one_is_not_stretched():
    templates = {}
    assert learn_digits(templates, "score", [np.full((48, 12), 255, np.uint8)], 1)
    (image,) = templates["digit_score_1"]
    assert image.shape == (SIZE, SIZE)
    assert cv2.boundingRect(image) == (12, 0, 8, 32)


def test_reads_the_same_after_saving(templates, tmp_path):
    path = tmp_path / "templates.npz"
    save_templates(path, templates)
    loaded = load_templates(path)
    for values in OTHERS:
        assert read_all(loaded, result_screen(PlayResult(**values))) == values
    assert learn_digits(loaded, "good", masks_of("good", 1023), 1023)
    assert count(loaded) == count(templates)


def test_rejects_samples_of_another_shape(templates):
    templates["digit_small_3"] = np.zeros((1, 8, 8), np.uint8)
    with pytest.raises(ValueError):
        read_digits(templates, "good", masks_of("good", 3))
