"""曲名の字の切り出しと、同じ曲名かの判定。曲名は架空のもの。"""
import cv2
import numpy as np
import pytest

from donderfolio.adapters.vision.title import extract_title, find_title_area, is_same_title
from donderfolio.domain.play import PlayResult
from tests.synthetic import draw_title, result_screen

VALUES = PlayResult(score=700000, good=200, ok=50, bad=10, combo=120, renda=60, crown=2, course=2)
SHORT = "Drum gji"
LONG = "THE VERY LONG IMAGINARY SONG NUMBER 2026"


def screen(title=None, marks=(), **options):
    return result_screen(VALUES, balloon="normal", title=title, title_marks=marks, **options)


def mask_of(title, marks=(), **options):
    mask = extract_title(screen(title, marks, **options))
    assert mask is not None
    return mask


def same(a, b):
    """向きを入れ替えても同じ答えになることも確かめる。"""
    answer = is_same_title(a, b)
    assert is_same_title(b, a) == answer
    return answer


@pytest.mark.parametrize("title", [SHORT, LONG])
def test_the_whole_title_is_cut_out(title):
    expected = draw_title(np.zeros((1080, 1920, 3), np.uint8), title)
    assert (expected.shape[1] > 1833 - 900) == (title == LONG)
    image = screen(title)
    np.testing.assert_array_equal(extract_title(image), expected)

    # 「成績発表」の代わり。白い部分は 71, 56, 280, 101
    cv2.rectangle(image, (66, 51), (285, 106), (0, 0, 0), -1)
    cv2.rectangle(image, (71, 56), (280, 101), (255, 255, 255), -1)
    np.testing.assert_array_equal(extract_title(image), expected)


def test_small_marks_are_kept():
    mask = mask_of("DRUM", ((-12, 5, 2, 2),))
    assert mask.shape[1] == mask_of("DRUM").shape[1] + 12
    assert np.count_nonzero(mask[:, :12]) == 4


def test_no_title():
    assert extract_title(screen()) is None


def test_white_patterns_without_an_outline_are_ignored():
    image = screen()
    cv2.circle(image, (1300, 75), 12, (255, 255, 255), -1)  # 領域の中で閉じた模様
    cv2.rectangle(image, (1000, 0), (1100, 90), (255, 255, 255), -1)  # 領域の上の端につながる模様
    assert extract_title(image) is None
    # 左から字の後ろに入る模様。縁に接しているが、囲まれてはいない
    cv2.rectangle(image, (1500, 60), (1650, 80), (255, 255, 255), -1)
    expected = draw_title(image, "TILL")
    np.testing.assert_array_equal(extract_title(image), expected)


def draw_strokes(image, x, y, outlined=True):
    """横線の詰まった、画数の多い字。線の間は狭く、縁の黒が灰色ににじんでいる。描いた字のマスクを返す。"""
    letter = np.zeros((45, 40), np.uint8)
    for top in range(0, 45, 8):
        letter[top : top + 5] = 255
    if outlined:
        cv2.rectangle(image, (x - 6, y - 6), (x + 45, y + 50), (0, 0, 0), -1)
        image[y : y + 45, x : x + 40] = 130
    image[y : y + 45, x : x + 40][letter > 0] = 255
    return letter


def test_letters_with_dense_strokes_are_kept():
    # 頭の字が落ちると、残りが同じ別の曲名と同じ形になる
    image = screen("DRUM")
    rest = extract_title(image)
    letter = draw_strokes(image, find_title_area(image).x - 60, 50)
    mask = extract_title(image)
    assert mask.shape[1] > rest.shape[1] + 40
    rows = np.flatnonzero(mask[:, :40].any(axis=1))
    np.testing.assert_array_equal(mask[rows[0] : rows[-1] + 1, :40], letter)
    assert not same(mask, rest)


def test_dense_white_patterns_without_an_outline_are_ignored():
    image = screen("DRUM")
    draw_strokes(image, 1300, 50, outlined=False)
    np.testing.assert_array_equal(extract_title(image), mask_of("DRUM"))


def test_a_pattern_enclosed_by_letters_makes_the_title_different():
    # 「M」の上のくぼみに残った背景の白は、字の点と区別できない。同じとは判定しないこと
    image = screen()
    cv2.rectangle(image, (1500, 60), (1700, 80), (255, 255, 255), -1)
    draw_title(image, "MILL")
    assert not same(extract_title(image), mask_of("MILL"))


def test_an_outlined_shape_that_reaches_the_edge_is_ignored():
    image = screen("DRUM")
    cv2.rectangle(image, (1000, 0), (1060, 80), (0, 0, 0), -1)
    cv2.rectangle(image, (1005, 0), (1055, 75), (255, 255, 255), -1)
    np.testing.assert_array_equal(extract_title(image), mask_of("DRUM"))


@pytest.mark.parametrize("image", [
    np.zeros((768, 1024, 3), np.uint8), np.zeros((1080, 1920), np.uint8), np.zeros((0, 0, 3), np.uint8)])
def test_unusable_images_are_errors(image):
    with pytest.raises(ValueError):
        extract_title(image)


@pytest.mark.parametrize("title", [SHORT, LONG])
def test_the_background_color_does_not_matter(title):
    assert same(mask_of(title), mask_of(title, cleared=False))


@pytest.mark.parametrize("size", [(1280, 720), (1600, 900), (2560, 1440), (3840, 2160)])
def test_the_window_size_does_not_matter(size):
    shrink = size[0] < 1920
    image = cv2.resize(screen(LONG), size, interpolation=cv2.INTER_AREA if shrink else cv2.INTER_LINEAR)
    mask = extract_title(image)
    assert mask is not None
    assert same(mask, mask_of(LONG))
    assert not same(mask, mask_of(LONG[:-1] + "8"))


@pytest.mark.parametrize("title", [SHORT, LONG])
@pytest.mark.parametrize("offset", [(2, 2), (-2, -2), (2, -2)])
def test_a_shift_on_the_screen(title, offset):
    assert same(mask_of(title), mask_of(title, offset=offset))


@pytest.mark.parametrize("title", [SHORT, LONG])
@pytest.mark.parametrize("pads", [((2, 0), (2, 0)), ((0, 2), (0, 2)), ((0, 2), (2, 0))])
def test_a_shift_and_a_size_difference_of_two_pixels(title, pads):
    mask = mask_of(title)
    assert same(mask, np.pad(mask, pads))
    # 大きさは同じで、中身だけがずれている
    assert same(np.pad(mask, 2), np.pad(mask, [(before * 2, after * 2) for before, after in pads]))


def test_a_size_difference_over_two_pixels():
    mask = mask_of(SHORT)
    assert not same(mask, np.pad(mask, ((0, 0), (0, 3))))
    assert not same(mask, np.pad(mask, ((0, 3), (0, 0))))


@pytest.mark.parametrize("title", [SHORT, LONG])
def test_slightly_different_edges(title):
    mask = np.pad(mask_of(title), 1)
    kernel = np.ones((3, 3), np.uint8)
    edge = cv2.dilate(mask, kernel) != cv2.erode(mask, kernel)  # 字の内側と外側の 1px ずつ
    flipped = edge & (np.random.default_rng(0).random(mask.shape) < 0.2)
    noisy = np.where(flipped, 255 - mask, mask).astype(np.uint8)
    assert np.count_nonzero(noisy != mask) > 100
    assert same(mask, noisy)


@pytest.mark.parametrize("other", [
    LONG.replace("LONG", "LUNG"),
    LONG.replace("IMAGINARY", "IMAGINERY"),
    LONG.replace("SONG", "SONC"),
    LONG[:-1] + "8",
    "I" + LONG[1:],
    LONG[:-1],
    LONG + "I",
])
def test_one_different_letter_in_a_long_title(other):
    assert not same(mask_of(LONG), mask_of(other))


def test_similar_letters_of_the_same_width():
    # 幅の違いで分かれないよう、同じ大きさの枠に置いて比べる
    masks = []
    for letter in "OQCGD0869B3EFPR":
        mask = mask_of(f"M{letter}")
        masks.append(np.pad(mask, ((0, 60 - mask.shape[0]), (0, 120 - mask.shape[1]))))
    alike = [(i, j) for i in range(len(masks)) for j in range(i) if same(masks[i], masks[j])]
    assert alike == []


@pytest.mark.parametrize("mark", [
    (500, 2, 2, 2),  # 字の上の、ごく小さな点
    (500, 2, 5, 5),
    (503, 48, 4, 4),  # 字の下
])
def test_a_small_mark(mark):
    assert not same(mask_of(LONG), mask_of(LONG, (mark,)))
    # 字の範囲が点で広がらず、大きさでは分からないとき
    frame = (LONG, ((0, 0, 5, 5), (0, 50, 5, 5)))
    plain = mask_of(*frame)
    marked = mask_of(LONG, (*frame[1], mark))
    assert plain.shape == marked.shape
    assert not same(plain, marked)
