from dataclasses import asdict, replace

import cv2
import numpy as np
import pytest

from donderfolio.adapters.vision import result_reader
from donderfolio.adapters.vision.result_reader import TemplateResultReader
from donderfolio.application.ports import CompletedResultReader, ResultReader
from donderfolio.domain.play import PlayResult
from tests.synthetic import (
    BALLOON_BOX,
    CROWN_BOX,
    OPTION_BOXES,
    SCORE_TYPE_BOX,
    digit_box,
    draw_option,
    result_screen,
)

DIGITS = ("score", "good", "ok", "bad", "combo", "renda")
ALL = (*DIGITS, "crown", "course")
# 合わせて 0〜9 と、クリアと失敗それぞれの背景での難易度がそろう
LEARNED = [
    PlayResult(987650, 120, 34, 5, 678, 9, crown=2, course=2),
    PlayResult(123400, 101, 20, 3, 456, 78, crown=0, course=3),
    PlayResult(500000, 300, 10, 0, 310, 5, crown=3, course=3),
    PlayResult(400000, 200, 10, 90, 99, 5, crown=0, course=2),
]
CLEARED = PlayResult(723456, 208, 59, 10, 1467, 63, crown=2, course=3)
FAILED = PlayResult(889, 943, 0, 86, 72, 111, crown=0, course=2)
both_results = pytest.mark.parametrize("values", [CLEARED, FAILED], ids=["cleared", "failed"])


both_balloons = pytest.mark.parametrize("balloon", ["normal", "full"])


def screen(values, balloon=None):
    return result_screen(values, cleared=values.crown != 0, balloon=balloon)


def shrink(image):
    return cv2.resize(image, (1280, 720), interpolation=cv2.INTER_AREA)


def count(templates):
    return sum(len(images) for images in templates.values())


@pytest.fixture(scope="module")
def reader():
    """読むだけのテストで使い回す。"""
    result = TemplateResultReader({})
    for values in LEARNED:
        report = result.learn(screen(values), values)
        assert (report.learned, report.not_learned) == (ALL, ())
    return result


@both_results
def test_reads_values_it_has_not_learned(reader, values):
    port: ResultReader = reader
    assert port.read(screen(values)) == values


@both_results
def test_reads_a_smaller_screen_without_mistakes(reader, values):
    result = reader.read(cv2.resize(screen(values), (1280, 720), interpolation=cv2.INTER_AREA))
    assert result is not None
    wrong = {k: v for k, v in asdict(result).items() if v is not None and v != getattr(values, k)}
    assert wrong == {}


@both_results
def test_recognizes_the_screen_without_templates(values):
    assert TemplateResultReader({}).read(screen(values)) == PlayResult()


@pytest.mark.parametrize("level", [0, 128, 255])
def test_plain_image_is_not_a_result(reader, level):
    assert reader.read(np.full((1080, 1920, 3), level, np.uint8)) is None


def test_noise_is_not_a_result(reader):
    noise = np.random.default_rng(0).integers(0, 256, (1080, 1920, 3), np.uint8)
    assert reader.read(noise) is None


@both_results
@pytest.mark.parametrize("name", DIGITS)
def test_missing_number_is_not_a_result(reader, values, name):
    assert reader.read(screen(replace(values, **{name: None}))) is None


@both_results
def test_overlay_in_the_corner_changes_nothing(reader, values):
    image = screen(values)
    cv2.rectangle(image, (0, 0), (260, 70), (0, 0, 0), -1)
    cv2.putText(image, "FPS 120", (10, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 4)
    cv2.circle(image, (330, 60), 40, (0, 255, 0), -1)
    assert reader.read(image) == values
    assert TemplateResultReader({}).read(image) == PlayResult()


@both_results
def test_hidden_crown_loses_only_the_crown(reader, values):
    image = screen(values)
    x0, y0, x1, y1 = CROWN_BOX
    image[y0 : y1 + 1, x0 : x1 + 1] = 128
    assert reader.read(image) == replace(values, crown=None)


def test_unreadable_number_loses_only_that_number():
    # スコアの認識用データだけが無い状態
    reader = TemplateResultReader({})
    for values in LEARNED:
        reader.learn(screen(values), replace(values, score=None))
    assert reader.read(screen(CLEARED)) == replace(CLEARED, score=None)


def test_splits_each_field_once(reader, monkeypatch):
    calls = []
    split = result_reader.split_digits

    def counted(frame, field):
        calls.append(field)
        return split(frame, field)

    monkeypatch.setattr(result_reader, "split_digits", counted)
    assert reader.read(screen(CLEARED)) == CLEARED
    assert len(calls) == len(set(calls)) == len(DIGITS)


@pytest.mark.parametrize("shape", [(1080, 1080, 3), (0, 0, 3), (1080, 1920)])
def test_unusable_image_is_an_error(shape):
    image = np.zeros(shape, np.uint8)
    with pytest.raises(ValueError):
        TemplateResultReader({}).read(image)
    with pytest.raises(ValueError):
        TemplateResultReader({}).learn(image, CLEARED)


def test_does_not_learn_from_other_screens():
    templates = {}
    reader = TemplateResultReader(templates)
    for image in (np.zeros((1080, 1920, 3), np.uint8), screen(replace(CLEARED, renda=None))):
        report = reader.learn(image, CLEARED)
        assert (report.learned, report.not_learned) == ((), ALL)
    assert templates == {}


def test_reports_what_was_not_learned():
    templates = {}
    # 良と王冠は正解が無く、可は桁の数が画面と合わない
    answer = replace(CLEARED, good=None, ok=590, crown=None)
    report = TemplateResultReader(templates).learn(screen(CLEARED), answer)
    assert report.learned == ("score", "bad", "combo", "renda", "course")
    assert report.not_learned == ("good", "ok", "crown")
    assert not any(name.startswith("crown") for name in templates)


def test_same_screen_adds_nothing_but_is_learned():
    templates = {}
    reader = TemplateResultReader(templates)
    reader.learn(screen(CLEARED), CLEARED)
    before = count(templates)
    assert before > 0
    assert reader.learn(screen(CLEARED), CLEARED).learned == ALL
    assert count(templates) == before


def test_wrong_answer_leaves_the_templates_unchanged():
    templates = {}
    with pytest.raises(ValueError):
        TemplateResultReader(templates).learn(screen(CLEARED), replace(CLEARED, course=9))
    assert templates == {}


@pytest.mark.parametrize(("balloon", "low", "high"), [("normal", 0.10, 0.17), ("full", 0.06, 0.07)])
def test_synthetic_balloon_is_as_black_as_the_real_one(balloon, low, high):
    x0, y0, x1, y1 = BALLOON_BOX
    region = screen(CLEARED, balloon)[y0 : y1 + 1, x0 : x1 + 1]
    assert low <= (region.max(axis=2) <= 63).mean() <= high


@both_results
@both_balloons
def test_completed_screen_reads_the_same(reader, values, balloon):
    port: CompletedResultReader = reader
    image = screen(values, balloon)
    assert port.read_completed(image) == reader.read(image) == values


@both_results
def test_screen_without_a_balloon_is_not_completed(reader, values):
    image = screen(values)
    assert reader.read(image) == values
    assert reader.read_completed(image) is None
    # 未完成の画面にも、実測で最大 0.7% の黒がある
    x0, y0, _, y1 = BALLOON_BOX
    image[y0 : y1 + 1, x0 : x0 + 4] = 0
    assert reader.read_completed(image) is None


def test_incomplete_screen_is_not_compared_with_templates(reader, monkeypatch):
    def fail(*args):
        raise AssertionError("認識用データと比べた")

    for name in ("read_digits", "read_crown", "read_course"):
        monkeypatch.setattr(result_reader, name, fail)
    assert reader.read_completed(screen(CLEARED)) is None


@both_results
@pytest.mark.parametrize("name", DIGITS)
def test_hidden_digit_is_not_completed(reader, values, name):
    image = screen(values, "normal")
    image[digit_box(name, 0)] = 128
    assert reader.read_completed(image) is None


@both_results
def test_completed_screen_without_templates_has_no_values(values):
    assert TemplateResultReader({}).read_completed(screen(values, "normal")) == PlayResult()


def test_completed_screen_loses_only_the_hidden_crown(reader):
    image = screen(CLEARED, "normal")
    x0, y0, x1, y1 = CROWN_BOX
    image[y0 : y1 + 1, x0 : x1 + 1] = 128
    assert reader.read_completed(image) == replace(CLEARED, crown=None)


@both_results
@both_balloons
def test_smaller_screen_is_completed_only_with_a_balloon(reader, values, balloon):
    completed = shrink(screen(values, balloon))
    result = reader.read_completed(completed)
    assert result is not None
    assert result == reader.read(completed)
    incomplete = shrink(screen(values))
    assert reader.read(incomplete) is not None
    assert reader.read_completed(incomplete) is None


@both_results
def test_overlay_in_the_corner_does_not_change_completion(reader, values):
    for balloon, expected in (("normal", values), (None, None)):
        image = screen(values, balloon)
        cv2.rectangle(image, (0, 0), (260, 70), (0, 0, 0), -1)
        cv2.circle(image, (330, 60), 40, (0, 255, 0), -1)
        assert reader.read_completed(image) == expected


@both_results
@pytest.mark.parametrize("score_type", ["通常", "真打", None])
def test_score_type_is_read_without_templates_and_changes_nothing_else(reader, values, score_type):
    values = replace(values, score_type=score_type)
    image = screen(values, "normal")
    for picture in (image, shrink(image)):
        assert TemplateResultReader({}).read_completed(picture) == PlayResult(score_type=score_type)
    assert reader.read(image) == reader.read_completed(image) == values


@pytest.mark.parametrize(("ratio", "color", "expected"), [
    (0.04, (255, 255, 255), "通常"), (0.06, (255, 255, 255), None),
    (0.34, (255, 255, 255), None), (0.36, (255, 255, 255), "真打"),
    (1.0, (120, 100, 80), "真打"), (1.0, (119, 119, 119), "通常"), (1.0, (120, 100, 79), "通常"),
])
def test_score_type_boundaries(ratio, color, expected):
    image = screen(replace(CLEARED, score_type="通常"))
    x0, y0, x1, y1 = SCORE_TYPE_BOX
    region = image[y0 : y1 + 1, x0 : x1 + 1]
    order = np.arange(region[..., 0].size).reshape(region.shape[:2])
    region[order < ratio * order.size] = color
    assert TemplateResultReader({}).read(image).score_type == expected


def test_synthetic_mark_is_about_as_large_as_the_real_one():
    x0, y0, x1, y1 = SCORE_TYPE_BOX
    region = screen(replace(CLEARED, score_type="真打"))[y0 : y1 + 1, x0 : x1 + 1].astype(int)
    high, low = region.max(axis=2), region.min(axis=2)
    assert 0.44 <= ((high >= 120) & (high - low <= 40)).mean() <= 0.50


def options(image):
    result = TemplateResultReader({}).read(image)
    return result.support, result.auto


def option_region(image, place):
    x0, y0, x1, y1 = OPTION_BOXES[place]
    return image[y0 : y1 + 1, x0 : x1 + 1]


@both_results
@pytest.mark.parametrize("other", [False, True])
@pytest.mark.parametrize(("support", "auto"), [
    (False, False), (True, False), (False, True), (True, True), (True, None), (None, None)])
def test_options_are_read_and_change_nothing_else(reader, values, support, auto, other):
    values = replace(values, support=support, auto=auto)
    image = result_screen(values, cleared=values.crown != 0, balloon="normal", other_option=other)
    assert reader.read(image) == reader.read_completed(image) == values
    assert options(shrink(image)) == (support, auto)


NO_OPTIONS = replace(CLEARED, support=False, auto=False)


@pytest.mark.parametrize("offset", [(-1, 0), (1, 0), (0, -1), (0, 1)])
def test_options_are_read_when_slightly_moved(offset):
    for support, auto in ((True, True), (False, True), (True, False)):
        image = result_screen(replace(CLEARED, support=support, auto=auto), offset=offset, other_option=True)
        assert options(image) == (support, auto)


@pytest.mark.parametrize("color", [(30, 110, 240), (150, 150, 150)])
def test_shapes_without_a_frame_are_not_options(color):
    image = screen(NO_OPTIONS)
    cv2.rectangle(image, (120, 440), (230, 500), color, -1)
    assert options(image) == (False, False)
    for place in (0, 1):  # 三辺だけの黒い線と、中の黒い四角
        region = option_region(image, place)
        region[:3] = region[:, :3] = region[:, -3:] = 0
        region[8:-8, 8:-8] = 0
    assert options(image) == (False, False)
    draw_option(image, 0, "サポート")  # 1 番目でも間違えない
    assert options(image) == (True, False)


def test_auto_is_looked_for_only_where_it_can_appear():
    image = screen(NO_OPTIONS)
    draw_option(image, 0, "ほか")
    draw_option(image, 1, "オート")
    assert options(image) == (False, False)
    draw_option(image, 0, "オート")
    draw_option(image, 1, "サポート")
    assert options(image) == (False, True)


@pytest.mark.parametrize("side", ["top", "bottom", "left", "right"])
@pytest.mark.parametrize(("length", "present"), [(11, False), (12, None), (22, None), (23, True)])
def test_option_frame_boundaries(side, length, present):
    """角を除いた 28px のうち、1 辺だけ線を length の長さにする。"""
    image = screen(replace(CLEARED, support=True, auto=True))

    def shorten(place):
        region = option_region(image, place)
        view = {"top": region, "bottom": region[::-1], "left": region.transpose(1, 0, 2),
                "right": region[:, ::-1].transpose(1, 0, 2)}[side]
        view[:3, 6 + length : -6] = (90, 160, 80)

    shorten(1)
    assert options(image) == (True, present)
    shorten(0)
    assert options(image) == {False: (False, False), None: (None, None), True: (True, True)}[present]


ORANGE, GRAY = (50, 70, 200), (112, 100, 106)  # どちらも、その色とみなす範囲の端


@pytest.mark.parametrize(("color", "ratio", "first", "second"), [
    (ORANGE, 0.41, (True, False), False), (ORANGE, 0.39, (None, None), None),
    (ORANGE, 0.26, (None, None), None), (ORANGE, 0.24, (False, False), False),
    (GRAY, 0.81, (False, True), True), (GRAY, 0.79, (None, None), None),
    (GRAY, 0.71, (None, None), None), (GRAY, 0.69, (False, False), False),
    ((51, 70, 200), 1, (False, False), False), ((50, 69, 200), 1, (False, False), False),
    ((50, 141, 200), 1, (False, False), False), ((50, 70, 199), 1, (False, False), False),
    ((113, 100, 106), 1, (False, False), False),
])
def test_option_color_boundaries(color, ratio, first, second):
    """first は 0 番目に描いたときの両方の値、second はサポートの右に描いたときのオートの値。"""
    def fill(place):
        inside = option_region(image, place)[4:-4, 4:-4]
        inside[:] = (200, 90, 30)
        order = np.arange(inside[..., 0].size).reshape(inside.shape[:2])
        inside[order < ratio * order.size] = color

    image = screen(replace(CLEARED, support=True, auto=True))
    fill(1)
    assert options(image) == (True, second)
    fill(0)
    draw_option(image, 1, "ほか")
    assert options(image) == first


@pytest.mark.parametrize(("mark", "orange", "gray"), [("サポート", 0.63, 0.02), ("オート", 0, 1), ("ほか", 0.03, 0.57)])
def test_synthetic_options_are_colored_like_the_real_ones(mark, orange, gray):
    image = screen(NO_OPTIONS)
    draw_option(image, 0, mark)
    inside = option_region(image, 0)[4:-4, 4:-4].astype(int)
    b, g, r = np.moveaxis(inside, 2, 0)
    assert ((r >= 200) & (g >= 70) & (g <= 140) & (b <= 50)).mean() == pytest.approx(orange, abs=0.04)
    assert (inside.max(axis=2) - inside.min(axis=2) <= 12).mean() == pytest.approx(gray, abs=0.04)


def test_completed_screen_is_processed_once(reader, monkeypatch):
    calls = []

    def count_calls(name):
        original = getattr(result_reader, name)

        def counted(*args):
            calls.append(name)
            return original(*args)

        monkeypatch.setattr(result_reader, name, counted)

    count_calls("normalize")
    count_calls("split_digits")
    assert reader.read_completed(screen(CLEARED, "normal")) == CLEARED
    assert (calls.count("normalize"), calls.count("split_digits")) == (1, len(DIGITS))


@pytest.mark.parametrize("shape", [(1080, 1440, 3), (0, 0, 3), (1080, 1920)])
def test_unusable_image_is_an_error_for_completed(shape):
    with pytest.raises(ValueError):
        TemplateResultReader({}).read_completed(np.zeros(shape, np.uint8))
