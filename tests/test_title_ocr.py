"""OCR に渡す画像と、挟んだ英字の取り除き方。曲名は架空のもの。"""
import cv2
import numpy as np
import pytest

from donderfolio.adapters.vision.title_ocr import ResultTitleCutter, title_between
from donderfolio.domain.play import PlayResult
from tests.synthetic import draw_title, result_screen

VALUES = PlayResult(score=700000, good=200, ok=50, bad=10, combo=120, renda=60, crown=2, course=2)
TITLE = "Drum gji"


def cut(image):
    title = ResultTitleCutter().cut(image)
    assert title is not None
    return title


def images_of(image):
    return [source.image for source in cut(image).ocr_inputs()]


def patterned(seed):
    """背景が 1 画素ごとに違う色の画面。字と紛れる白（200 以上）は使わない。"""
    noise = np.random.default_rng(seed).integers(0, 200, (1080, 1920, 3), np.uint8)
    draw_title(noise, TITLE)
    return noise


@pytest.mark.parametrize("cleared", [True, False])
def test_four_images_with_dark_letters_on_white_and_margins(cleared):
    title = cut(result_screen(VALUES, title=TITLE, cleared=cleared))
    images = [source.image for source in title.ocr_inputs()]
    height, width = title.mask.shape
    # 字の周りを 2px ずつ残し、上下 40px、左右 60px の余白を付ける
    assert images[0].shape == (height + 4 + 80, width + 4 + 120, 3)
    assert images[1].shape == (round((height + 4) * 0.6) + 80, round((width + 4) * 0.6) + 120, 3)
    assert [image.shape[0] for image in images[2:]] == [140, 140]
    for image in images:
        assert image.dtype == np.uint8
        assert (image[:40] == 255).all() and (image[-40:] == 255).all()
        assert (image[:, :60] == 255).all() and (image[:, -60:] == 255).all()
        assert image.min() < 50
        assert (image == 255).mean() > 0.5
    # 等倍では、字の画素がそのまま黒になる
    inner = images[0][42:-42, 62:-62, 0]
    np.testing.assert_array_equal(inner == 0, title.mask > 0)


def test_the_background_does_not_matter():
    plain = images_of(result_screen(VALUES, title=TITLE))
    for seed in range(3):
        for image, expected in zip(images_of(patterned(seed)), plain, strict=True):
            np.testing.assert_array_equal(image, expected)


def test_the_shades_of_the_letters_are_kept():
    image = result_screen(VALUES, title=TITLE)
    mask = cut(image).mask
    y, x = (int(v[0]) for v in np.nonzero(mask))
    area = cut(image).area
    image[area.y + y - 1, area.x + x] = (170, 180, 190)  # 字の上の縁の、にじんだ画素
    assert images_of(image)[0][42 + y - 1, 62 + x].tolist() == [155] * 3  # 255 - (170 - 120) * 2


def test_words_are_on_both_sides_of_the_title():
    images = images_of(result_screen(VALUES, title=TITLE))
    for image, scale in zip(images[2:], (44 / 60, 30 / 60), strict=True):
        title = cv2.resize(images[0][40:-40, 60:-60], None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        extra = image.shape[1] - 120 - title.shape[1]
        ink = np.flatnonzero(image.min(axis=(0, 2)) < 128)
        assert (ink[0], ink[-1]) == (pytest.approx(60, abs=2), pytest.approx(image.shape[1] - 61, abs=2))
        # 2 つの英字と間を合わせた幅。英字は曲名の大きさによらず同じ
        assert extra == pytest.approx(images[2].shape[1] - 120 - round((images[0].shape[1] - 120) * 44 / 60), abs=1)
        assert extra > 200
        words = image[40:-40]
        assert words[:, 60:140].min() == 0 and words[:, -140:-60].min() == 0


def test_no_title():
    assert ResultTitleCutter().cut(result_screen(VALUES)) is None


def test_the_window_size_does_not_matter():
    image = cv2.resize(result_screen(VALUES, title=TITLE), (3840, 2160), interpolation=cv2.INTER_NEAREST)
    for small, large in zip(images_of(result_screen(VALUES, title=TITLE)), images_of(image), strict=True):
        np.testing.assert_array_equal(small, large)


@pytest.mark.parametrize("text", [
    "Title: 架空の歌 is OK.",
    "TitIe:架空の歌is0K.",
    "T i t l e ： 架 空 の 歌 i s O K 。",
    "Title 架空の歌 is OK",
    "Title; 架空の歌 is 0",
    "TitIe: 架空の歌 is 0",
    "Tit1e.架空の歌 IS O.",
    "title:架空の歌 is ok..",
])
def test_the_words_are_removed(text):
    assert title_between(text) == "架空の歌"


@pytest.mark.parametrize("text", [
    "", "架空の歌", "Title: 架空の歌", "架空の歌 is OK.", "Title: 架空の歌 OK.", "Tit",
    "TifIe: 架空の歌 is OK.",  # 2 字の読み違い
    "Titl alone is OK.",  # 1 字の読み落としか、読み違いかを区別できない
    "Title: 架空の歌 is OK. 続き",
])
def test_a_reading_without_the_words_is_not_used(text):
    assert title_between(text) is None


@pytest.mark.parametrize(("title", "expected"), [
    ("This is OK", "thisisok"),
    ("Title: Zero", "title:zero"),
    ("eternal", "eternal"),
    ("架空!", "架空!"),
])
def test_english_titles_are_not_cut(title, expected):
    assert title_between(f"Title: {title} is OK.") == expected
    assert title_between(f"TitIe:{title}is 0") == expected
