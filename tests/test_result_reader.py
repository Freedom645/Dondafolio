from dataclasses import asdict, replace

import cv2
import numpy as np
import pytest

from dondafolio.adapters.vision import result_reader
from dondafolio.adapters.vision.result_reader import TemplateResultReader
from dondafolio.application.ports import ResultReader
from dondafolio.domain.play import PlayResult
from tests.synthetic import CROWN_BOX, result_screen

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


def screen(values):
    return result_screen(values, cleared=values.crown != 0)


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
