from dataclasses import asdict, replace

import cv2
import numpy as np
import pytest

from dondafolio.adapters.vision import result_reader
from dondafolio.adapters.vision.result_reader import TemplateResultReader
from dondafolio.application.ports import CompletedResultReader, ResultReader
from dondafolio.domain.play import PlayResult
from tests.synthetic import BALLOON_BOX, CROWN_BOX, SCORE_TYPE_BOX, digit_box, result_screen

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
    # スコアの見本だけが無い状態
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
        raise AssertionError("見本と比べた")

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
