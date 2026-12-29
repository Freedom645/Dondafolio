"""曲の始まりの前に曲名を出す画面の見分けと、曲名の切り出し。曲名は架空のもの。"""
import cv2
import numpy as np
import pytest

from donderfolio.adapters.vision.intro import IntroTitleCutter, is_intro
from donderfolio.adapters.vision.title import extract_title, is_same_title
from donderfolio.domain.play import PlayResult
from tests.synthetic import (
    course_select_screen,
    intro_screen,
    playing_screen,
    result_screen,
    song_list_screen,
)

VALUES = PlayResult(score=700000, good=200, ok=50, bad=10, combo=120, renda=60, crown=2, course=2)
SHORT = "Drum gji"
LONG = "A LONG IMAGINARY SONG NAME"


@pytest.mark.parametrize("size", [(1280, 720), (1600, 900), (1920, 1080), (2560, 1440), (3840, 2160)])
def test_the_intro_is_recognized_in_any_size(size):
    assert is_intro(cv2.resize(intro_screen(SHORT), size, interpolation=cv2.INTER_AREA))


@pytest.mark.parametrize("image", [
    intro_screen(SHORT, hint=False), song_list_screen(), course_select_screen((1,)), playing_screen(),
    result_screen(VALUES, balloon="normal", title=SHORT),
], ids=["no hint", "songs", "course", "playing", "result"])
def test_other_screens_are_not_the_intro(image):
    assert not is_intro(image)
    assert IntroTitleCutter().cut(image) is None


@pytest.mark.parametrize("other", [song_list_screen(), playing_screen()], ids=["before", "after"])
def test_a_half_faded_intro_is_not_recognized(other):
    assert not is_intro(cv2.addWeighted(intro_screen(SHORT), 0.5, other, 0.5, 0))


@pytest.mark.parametrize("title", [SHORT, LONG])
def test_the_title_has_the_same_shape_as_on_the_result_screen(title):
    cut = IntroTitleCutter().cut(intro_screen(title))
    alone = IntroTitleCutter().cut(intro_screen(title, characters=False))
    np.testing.assert_array_equal(cut.mask, alone.mask)  # 横の絵は入らない
    result = extract_title(result_screen(VALUES, title=title))
    assert all(abs(a - b) <= 2 for a, b in zip(cut.mask.shape, result.shape, strict=True))
    assert is_same_title(cut.mask, result)
    assert not is_same_title(cut.mask, extract_title(result_screen(VALUES, title="Drum gjj")))


def test_the_images_for_ocr_contain_the_whole_title():
    cut = IntroTitleCutter().cut(intro_screen(SHORT))
    plain = cut.ocr_inputs()[0].image
    dark = (plain.max(axis=2) < 128).astype(np.uint8)
    _, _, width, height = cv2.boundingRect(dark)
    assert abs(width - cut.mask.shape[1]) <= 4 and abs(height - cut.mask.shape[0]) <= 4


def test_an_intro_without_a_title_has_nothing_to_cut():
    image = intro_screen(SHORT)
    cv2.rectangle(image, (300, 380), (1650, 490), (60, 110, 235), -1)
    assert is_intro(image)
    assert IntroTitleCutter().cut(image) is None


def test_unusable_images_are_errors():
    with pytest.raises(ValueError):
        is_intro(np.zeros((100, 100, 3), np.uint8))
