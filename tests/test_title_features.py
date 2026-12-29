"""標準の曲名データ。字の形は合成したもの、曲名は架空のもの。"""
import json

import numpy as np
import pytest

from donderfolio.adapters.songs import BUNDLED_SONGS, load_songs
from donderfolio.adapters.vision.feature_reader import FeatureFileError
from donderfolio.adapters.vision.title_features import (
    APART_MIN,
    BUNDLED_TITLES,
    DIFFERENCE_MAX,
    LEVELS,
    average_cells,
    difference,
    encode_cells,
    load_cells,
    load_title_features,
    stretch,
    title_cells,
    title_columns,
    write_titles,
)
from donderfolio.adapters.watch import _title_hints


def shape(seed, width=200):
    """升目ごとに濃さの違う、字の代わりの形。"""
    random = np.random.default_rng(seed)
    dark = np.kron(random.random((6, 6)), np.ones((9, width // 6 + 1)))[:50, :width]
    return ((random.random((50, width)) < dark) * 255).astype(np.uint8)


@pytest.fixture
def path(tmp_path):
    file = tmp_path / "titles.json"
    file.write_text(write_titles({title: average_cells(title, [shape(seed)] * 2)
                                  for title, seed in (("架空の歌", 1), ("架空の笛", 2))}), encoding="utf-8")
    return file


def test_only_the_same_shape_is_near(path):
    features = load_title_features(path)
    assert features.near_titles(shape(1)) == ["架空の歌"]
    assert features.near_titles(shape(2)) == ["架空の笛"]
    assert features.near_titles(shape(3)) == []


def test_the_same_shape_counts_once_in_the_average():
    """画像の多い画面にだけ寄ると、写り方の違う画面で決まらなくなる。"""
    often, once = shape(1), shape(2)
    assert np.array_equal(average_cells("架空の歌", [often] * 9 + [once]), average_cells("架空の歌", [often, once]))


def test_one_different_letter_in_a_long_title_is_enough(tmp_path):
    """全体の平均だけでは、長い曲名の 1 字の違いが薄まる。"""
    title = "とても長い架空の曲の名前"
    mask = shape(1, 600)
    other = mask.copy()
    other[:, 300:350] = 255 - other[:, 300:350]
    a, b = title_cells(mask, title), title_cells(other, title)
    assert np.abs(a - b).mean() < DIFFERENCE_MAX and difference(a, b) > 1
    file = tmp_path / "titles.json"
    file.write_text(write_titles({title: a}), encoding="utf-8")
    assert load_title_features(file).near_titles(mask) == [title]
    assert load_title_features(file).near_titles(other) == []


@pytest.mark.parametrize(("title", "columns"), [("歌", 6), ("架空", 8), ("Song", 8), ("Songs", 12), ("架空の歌", 16)])
def test_the_number_of_cells_follows_the_letters(title, columns):
    assert title_columns(title) == columns
    assert len(encode_cells(shape(1), title)) == 4 * columns


def test_cells_of_other_titles_can_be_compared():
    cells = title_cells(shape(1), "架空の歌")
    assert np.array_equal(stretch(cells, "架空の笛"), cells)
    assert stretch(cells, "架空の太鼓").shape == title_cells(shape(1), "架空の太鼓").shape


def test_one_image_is_not_enough():
    with pytest.raises(ValueError, match="架空の笛"):
        average_cells("架空の笛", [shape(2)])


@pytest.mark.parametrize("damage", [
    lambda data: "{",
    lambda data: "[]",
    lambda data: json.dumps(data | {"format_version": 1}),
    lambda data: json.dumps({"format_version": 2}),
    lambda data: json.dumps(data | {"titles": []}),
    lambda data: json.dumps(data | {"titles": {"架空の歌": [0] * 63}}),
    lambda data: json.dumps(data | {"titles": {"架空の歌": [16] * 64}}),
    lambda data: json.dumps(data | {"titles": {"架空の歌": [-1] * 64}}),
    lambda data: json.dumps(data | {"titles": {"架空の歌": [0.5] * 64}}),
])
def test_a_damaged_file_is_not_used(path, damage):
    path.write_text(damage(json.loads(path.read_text(encoding="utf-8"))), encoding="utf-8")
    with pytest.raises(FeatureFileError, match="titles.json"):
        load_title_features(path)


def test_the_bundled_data_is_only_coarse_numbers():
    """細かい升目や、楽曲リストに無い曲を、誤って同梱しない。"""
    data = json.loads(BUNDLED_TITLES.read_text(encoding="utf-8"))
    assert data.keys() == {"format_version", "titles"}
    assert LEVELS <= 16
    assert all(len(cells) <= max(24, 16 * len(title)) for title, cells in data["titles"].items())
    assert data["titles"].keys() <= {music.title for music in load_songs(BUNDLED_SONGS).songs}
    load_title_features()


def test_the_bundled_titles_are_not_near_each_other():
    cells = load_cells(BUNDLED_TITLES)
    assert [(title, other) for title, a in cells.items() for other, b in cells.items()
            if title != other and difference(a, stretch(b, title)) <= APART_MIN] == []


def test_watching_goes_on_without_the_data(monkeypatch):
    logs = []

    def broken():
        raise FeatureFileError("壊れている")

    monkeypatch.setattr("donderfolio.adapters.watch.load_title_features", broken)
    assert _title_hints(logs.append) is None
    assert logs == ["標準の曲名データを使えません: 壊れている"]
