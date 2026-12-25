import cv2
import numpy as np
import pytest

from dondafolio.adapters.vision.digit_reader import learn_digits, read_digits
from dondafolio.adapters.vision.digits import split_digits
from dondafolio.adapters.vision.frame import normalize
from dondafolio.adapters.vision.layout import RESULT_DIGITS
from dondafolio.adapters.vision.picture_reader import learn_course, learn_crown, read_course, read_crown
from dondafolio.adapters.vision.templates import load_templates, save_templates
from dondafolio.domain.play import PlayResult
from tests.synthetic import COURSE_ICON_BOX, COURSE_TEXT_BOX, CROWN_BOX, result_screen

CROWNS = [0, 2, 3, 4]
COURSES = [0, 1, 2, 3, 4]


def screen(crown=None, course=None, score=None, **options):
    """王冠 0 は失敗の画面。王冠が出ず、背景の色も違う。"""
    return result_screen(PlayResult(score=score, crown=crown, course=course), cleared=crown != 0, **options)


def count(templates):
    return sum(len(images) for images in templates.values())


@pytest.fixture
def templates():
    result = {}
    for crown in CROWNS:
        learn_crown(result, screen(crown=crown), crown)
    for course in COURSES:
        learn_course(result, screen(course=course), course)
    return result


@pytest.mark.parametrize("dx", [-2, 0, 2])
@pytest.mark.parametrize("dy", [-2, 0, 2])
def test_reads_shifted_screens(templates, dx, dy):
    # 王冠はどれも同じ形で、色だけが違う
    for crown in CROWNS:
        assert read_crown(templates, screen(crown=crown, offset=(dx, dy))) == crown
    for course in COURSES:
        assert read_course(templates, screen(course=course, offset=(dx, dy))) == course


@pytest.mark.parametrize("size", [(1280, 720), (1600, 900), (2560, 1440), (3840, 2160)])
def test_reads_other_resolutions(templates, size):
    def resized(image):
        return normalize(cv2.resize(image, size, interpolation=cv2.INTER_AREA))

    for crown in CROWNS:
        assert read_crown(templates, resized(screen(crown=crown))) == crown
    for course in COURSES:
        assert read_course(templates, resized(screen(course=course))) == course


def test_nothing_learned_is_none():
    assert read_crown({}, screen(crown=2)) is None
    assert read_crown({}, screen(crown=0)) is None
    assert read_course({}, screen(course=2)) is None


def test_unlearned_crowns_are_none():
    templates = {}
    learn_crown(templates, screen(crown=2), 2)
    learn_crown(templates, screen(crown=0), 0)
    for crown in (3, 4):
        assert read_crown(templates, screen(crown=crown)) is None
    assert read_crown(templates, screen(crown=2)) == 2
    assert read_crown(templates, screen(crown=0)) == 0


@pytest.mark.parametrize("missing", COURSES)
def test_unlearned_course_is_none(missing):
    templates = {}
    for course in COURSES:
        if course != missing:
            learn_course(templates, screen(course=course), course)
    assert read_course(templates, screen(course=missing)) is None


@pytest.mark.parametrize("course", COURSES)
def test_same_icon_with_another_text_is_none(course):
    templates = {}
    learn_course(templates, screen(course=course), course)
    for text in COURSES:
        # おに(裏) の文字は「おに」と同じ
        same = text == course or {text, course} == {3, 4}
        expected = course if same else None
        assert read_course(templates, screen(course=course, course_text=text)) == expected


def test_icon_and_text_of_different_courses_are_none(templates):
    assert read_course(templates, screen(course=3, course_text=2)) is None
    assert read_course(templates, screen(course=2, course_text=4)) is None


def hide(image, box, part, color):
    """box の 3 分の 2 を塗りつぶす。"""
    x0, y0, x1, y1 = box
    area = image[y0 : y1 + 1, x0 : x1 + 1]
    height, width = area.shape[:2]
    hidden = {
        "top": np.s_[: height * 2 // 3],
        "bottom": np.s_[height // 3 :],
        "left": np.s_[:, : width * 2 // 3],
        "right": np.s_[:, width // 3 :],
    }
    area[hidden[part]] = color
    return image


@pytest.mark.parametrize("color", [(0, 0, 0), (128, 128, 128), (255, 255, 255)])
@pytest.mark.parametrize("part", ["top", "bottom", "left", "right"])
def test_mostly_hidden_is_none(templates, color, part):
    for crown in CROWNS:
        assert read_crown(templates, hide(screen(crown=crown), CROWN_BOX, part, color)) is None
    for course in COURSES:
        for box in (COURSE_ICON_BOX, COURSE_TEXT_BOX):
            assert read_course(templates, hide(screen(course=course), box, part, color)) is None


def test_ambiguous_picture_is_none(templates):
    # 同じ絵を別の番号としても覚えてしまったら、どちらとも決めない
    learn_crown(templates, screen(crown=2), 3)
    assert read_crown(templates, screen(crown=2)) is None
    assert read_crown(templates, screen(crown=4)) == 4


def test_rejects_unknown_numbers(templates):
    before = count(templates)
    for crown in (-1, 1, 5):
        with pytest.raises(ValueError):
            learn_crown(templates, screen(crown=2), crown)
    for course in (-1, 5):
        with pytest.raises(ValueError):
            learn_course(templates, screen(course=2), course)
    assert count(templates) == before


def test_same_samples_are_not_added_twice(templates):
    before = count(templates)
    learn_crown(templates, screen(crown=2, offset=(1, -2)), 2)
    learn_course(templates, screen(course=3, offset=(1, -2)), 3)
    assert count(templates) == before


def test_learns_a_course_on_both_backgrounds(templates):
    failed = screen(crown=0, course=3)
    assert read_course(templates, failed) is None
    learn_course(templates, failed, 3)
    assert read_course(templates, failed) == 3
    assert read_course(templates, screen(course=3)) == 3


def test_reads_the_same_after_saving_with_digits(templates, tmp_path):
    def read(source, image):
        masks = split_digits(image, RESULT_DIGITS["score"])
        return read_digits(source, "score", masks), read_crown(source, image), read_course(source, image)

    for score in (987650, 123400):
        masks = split_digits(screen(score=score), RESULT_DIGITS["score"])
        assert learn_digits(templates, "score", masks, score)
    for course in COURSES:
        learn_course(templates, screen(crown=0, course=course), course)
    path = tmp_path / "templates.npz"
    save_templates(path, templates)
    loaded = load_templates(path)
    for crown in CROWNS:
        for course in COURSES:
            image = screen(crown=crown, course=course, score=723456)
            assert read(templates, image) == read(loaded, image) == (723456, crown, course)


def test_rejects_samples_of_another_shape(templates):
    templates["crown_2"] = np.zeros((1, 8, 8, 3), np.uint8)
    with pytest.raises(ValueError):
        read_crown(templates, screen(crown=2))


def test_rejects_unnormalized_frame(templates):
    small = np.zeros((720, 1280, 3), np.uint8)
    with pytest.raises(ValueError):
        read_crown(templates, small)
    with pytest.raises(ValueError):
        learn_course(templates, small, 2)
