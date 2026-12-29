"""標準の曲名データ。字の形は合成したもの、曲名は架空のもの。"""
import json

import numpy as np
import pytest

from dondafolio.adapters.songs import BUNDLED_SONGS, load_songs
from dondafolio.adapters.vision.feature_reader import FeatureFileError
from dondafolio.adapters.vision.title_features import (
    BUNDLED_TITLES,
    LEVELS,
    SHAPE,
    load_title_features,
    make_title_features,
    nearest_other,
)
from dondafolio.adapters.watch import _title_hints


def shape(seed, width=200):
    """升目ごとに濃さの違う、字の代わりの形。"""
    random = np.random.default_rng(seed)
    dark = np.kron(random.random((6, 6)), np.ones((9, width // 6 + 1)))[:50, :width]
    return ((random.random((50, width)) < dark) * 255).astype(np.uint8)


@pytest.fixture
def path(tmp_path):
    file = tmp_path / "titles.json"
    file.write_text(make_title_features([("架空の歌", shape(1)), ("架空の笛", shape(2)), ("架空の歌", shape(1)),
                                         ("架空の笛", shape(2))]), encoding="utf-8")
    return file


def test_only_the_same_shape_is_near(path):
    features = load_title_features(path)
    assert features.near_titles(shape(1)) == ["架空の歌"]
    assert features.near_titles(shape(2)) == ["架空の笛"]
    assert features.near_titles(shape(3)) == []


def test_the_same_shape_counts_once_in_the_average():
    """画像の多い画面にだけ寄ると、写り方の違う画面で決まらなくなる。"""
    often, once = shape(1), shape(2)
    assert make_title_features([("架空の歌", often)] * 9 + [("架空の歌", once)]) == make_title_features(
        [("架空の歌", often), ("架空の歌", once)])


def test_the_nearest_other_title_is_found():
    cells = json.loads(make_title_features([("架空の歌", shape(1))] * 2))["titles"]["架空の歌"]
    apart, title = nearest_other(cells, [("架空の笛", shape(2)), ("架空の歌 2", shape(1))])
    assert title == "架空の歌 2" and apart < 0.03 < nearest_other(cells, [("架空の笛", shape(2))])[0]
    assert nearest_other(cells, []) is None


def test_one_image_is_not_enough():
    with pytest.raises(ValueError, match="架空の笛"):
        make_title_features([("架空の歌", shape(1)), ("架空の歌", shape(1)), ("架空の笛", shape(2))])


@pytest.mark.parametrize("damage", [
    lambda data: "{",
    lambda data: "[]",
    lambda data: json.dumps(data | {"format_version": 2}),
    lambda data: json.dumps({"format_version": 1}),
    lambda data: json.dumps(data | {"titles": []}),
    lambda data: json.dumps(data | {"titles": {"架空の歌": [0] * 35}}),
    lambda data: json.dumps(data | {"titles": {"架空の歌": [16] * 36}}),
    lambda data: json.dumps(data | {"titles": {"架空の歌": [-1] * 36}}),
    lambda data: json.dumps(data | {"titles": {"架空の歌": [0.5] * 36}}),
])
def test_a_damaged_file_is_not_used(path, damage):
    path.write_text(damage(json.loads(path.read_text(encoding="utf-8"))), encoding="utf-8")
    with pytest.raises(FeatureFileError, match="titles.json"):
        load_title_features(path)


def test_the_bundled_data_is_only_coarse_numbers():
    """細かい升目や、楽曲リストに無い曲を、誤って同梱しない。"""
    data = json.loads(BUNDLED_TITLES.read_text(encoding="utf-8"))
    assert data.keys() == {"format_version", "titles"}
    assert SHAPE[0] * SHAPE[1] <= 36 and LEVELS <= 16
    assert data["titles"].keys() <= {music.title for music in load_songs(BUNDLED_SONGS).songs}
    load_title_features()


def test_the_bundled_titles_are_not_near_each_other():
    data = json.loads(BUNDLED_TITLES.read_text(encoding="utf-8"))
    cells = [np.array(values) / (LEVELS - 1) for values in data["titles"].values()]
    assert all(np.abs(a - b).mean() > 0.06 for i, a in enumerate(cells) for b in cells[i + 1:])


def test_watching_goes_on_without_the_data(monkeypatch):
    logs = []

    def broken():
        raise FeatureFileError("壊れている")

    monkeypatch.setattr("dondafolio.adapters.watch.load_title_features", broken)
    assert _title_hints(logs.append) is None
    assert logs == ["標準の曲名データを使えません: 壊れている"]
