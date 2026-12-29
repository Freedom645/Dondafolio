"""選曲画面の自己ベストの読み取り。画像は合成し、数字のデータもその画像から作る。"""
import json
from dataclasses import astuple

import cv2
import numpy as np
import pytest

from donderfolio.adapters.vision import best_panel
from donderfolio.adapters.vision.best_panel import (
    BUNDLED_DIGITS,
    load_best_digits,
    make_best_digits,
    split_best,
)
from donderfolio.adapters.vision.feature_reader import FeatureFileError
from donderfolio.adapters.vision.select import read_select
from donderfolio.domain.game_best import GameBest
from tests.synthetic import BEST_ROWS, course_select_screen, draw_best, draw_select_song, song_list_screen

FC = (987650, 300, 45, 0, 345, 1267)
TEACHING = [(1234567, 890, 123, 456, 789, 100)]


def choosing(values=FC, crown=3, place=1, **options):
    image = draw_select_song(course_select_screen((place,)), "Drum gji", place=place)
    return draw_best(image, place, values, crown, **options)


def digits_text():
    return make_best_digits((choosing(values), dict(zip(BEST_ROWS, values, strict=True))) for values in TEACHING)


@pytest.fixture(autouse=True)
def digits(tmp_path_factory, monkeypatch):
    path = tmp_path_factory.mktemp("digits") / "digits.json"
    path.write_text(digits_text(), encoding="utf-8")
    loaded = load_best_digits(path)
    monkeypatch.setattr(best_panel, "_bundled_digits", lambda: loaded)


def read(image):
    return read_select(image).best


@pytest.mark.parametrize("place", range(4))
@pytest.mark.parametrize(("values", "crown"), [
    ((1003900, 127, 0, 0, 127, 91), 4), (FC, 3), ((866800, 176, 34, 6, 54, 90), 2), ((515590, 24, 16, 28, 13, 163), 0)])
def test_every_value_is_read(values, crown, place):
    assert read(choosing(values, crown, place)) == GameBest("真打", *values, crown)


def test_the_mark_tells_the_score_type():
    assert read(choosing(shinuchi=False)) == GameBest("通常", *FC, 3)
    half = choosing(shinuchi=False)
    cv2.rectangle(half, (1450, 150), (1483, 158), (20, 20, 20), -1)
    assert read(half) is None


@pytest.mark.parametrize("back", [(255, 255, 255), (205, 220, 240), (240, 225, 205)])
def test_the_background_shows_through(back):
    assert read(choosing(back=back)) == GameBest("真打", *FC, 3)


@pytest.mark.parametrize("size", [(1600, 900), (2560, 1440)])
def test_other_resolutions(size):
    assert read(cv2.resize(choosing(), size, interpolation=cv2.INTER_AREA)) == GameBest("真打", *FC, 3)


def test_only_the_crown_is_left_when_the_type_is_unplayed():
    assert read(choosing((0,) * 6, 3, shinuchi=False)) == GameBest("通常", crown=3)
    assert read(choosing((0,) * 6, 0)) is None


@pytest.mark.parametrize("edge", range(1190, 1480, 25))
def test_a_window_sliding_over_the_panel_is_never_read(edge):
    image = choosing()
    image[130:480, edge:] = (225, 215, 240)
    cv2.putText(image, "100", (1440, 215), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (20, 20, 20), 2)
    assert read(image) is None


def test_a_lost_or_unknown_digit_is_not_read():
    lost = choosing()
    lost[190:228, 1433:1457] = 250  # スコアの右から 2 桁目
    assert read(lost) is None
    unknown = choosing()
    unknown[197:221, 1459:1481] = 20
    assert split_best(unknown) is not None and read(unknown) is None


def test_the_list_has_no_best():
    image = draw_best(draw_select_song(song_list_screen(), "Drum gji"), 1, FC, 3)
    assert read(image) is None


def test_the_bundled_digits_are_only_coarse_averages():
    values = json.loads(BUNDLED_DIGITS.read_text(encoding="utf-8"))
    assert set(values) == {"format_version", "digits"} and set(values["digits"]) == set("0123456789")
    assert all(len(cells) == 36 and max(cells) < 8 for cells in values["digits"].values())
    assert load_best_digits(BUNDLED_DIGITS).shape == (10, 6, 6)


@pytest.mark.parametrize("text", ["", "[]", '{"format_version": 9}', '{"format_version": 1, "digits": {"0": [1]}}'])
def test_a_broken_file_is_refused(tmp_path, text):
    path = tmp_path / "digits.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(FeatureFileError):
        load_best_digits(path)


def test_wrong_answers_are_refused():
    with pytest.raises(ValueError, match="数が違います"):
        make_best_digits([(choosing(), dict.fromkeys(BEST_ROWS, 1))])
    with pytest.raises(ValueError, match="画像の無い数字"):
        make_best_digits([(choosing((1,) * 6), dict.fromkeys(BEST_ROWS, 1))])


def test_the_image_is_not_changed():
    image = choosing()
    before = image.copy()
    assert astuple(read(image))[0] == "真打"
    assert np.array_equal(image, before)
