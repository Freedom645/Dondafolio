"""標準の認識用データの作り方と読み方を、合成した画像で確かめる。"""
import json
from dataclasses import replace

import numpy as np
import pytest

from donderfolio.adapters.cli import main
from donderfolio.adapters.settings import InputError, make_reader, read_templates
from donderfolio.adapters.vision.feature_reader import (
    BUNDLED_FEATURES,
    KINDS,
    FeatureFileError,
    FeatureResultReader,
    load_features,
    make_features,
)
from donderfolio.domain.play import PlayResult
from tests.synthetic import COURSE_TEXT_BOX, playing_screen, result_screen
from tests.test_cli import KINDS as PLAYS

TEXTS = {0: "H  ", 1: " T ", 2: "  E", 3: "H E", 4: "H E"}


def screen(play):
    """合成の細い英字は互いに似すぎるので、難易度の文字を、実物のように太い字に描き直す。"""
    image = result_screen(play, cleared=play.crown != 0)
    x0, y0, x1, y1 = COURSE_TEXT_BOX
    image[y0 : y1 + 1, x0 : x1 + 1] = 255
    for place, letter in enumerate(TEXTS[play.course]):
        left = x0 + 20 + place * 50
        for x, y, width, height in STROKES[letter]:
            image[y0 + 4 + y : y0 + 4 + y + height, left + x : left + x + width] = 0
    return image


# 字: 線の (左, 上, 幅, 高さ)
STROKES = {
    " ": [],
    "H": [(0, 0, 14, 32), (28, 0, 14, 32), (0, 12, 42, 8)],
    "T": [(0, 0, 42, 10), (14, 0, 14, 32)],
    "E": [(0, 0, 14, 32), (0, 0, 42, 8), (0, 12, 42, 8), (0, 24, 42, 8)],
}


# 数字と難易度の種類をそろえる
SAMPLES = [
    *PLAYS,
    PlayResult(score=1023456, good=1023, ok=456, bad=789, combo=1023, renda=45, crown=2, course=0),
    PlayResult(score=789, good=1, ok=2, bad=3, combo=4, renda=5, crown=3, course=1),
    PlayResult(score=987, good=6, ok=7, bad=8, combo=9, renda=0, crown=4, course=2),
    PlayResult(score=100, good=6, ok=7, bad=8, combo=9, renda=0, crown=0, course=3),
]


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    made = tmp_path_factory.mktemp("features") / "features.json"
    text = make_features([(playing_screen(), SAMPLES[0]), *((screen(play), play) for play in SAMPLES)])
    made.write_text(text, encoding="utf-8")
    return made


@pytest.fixture(scope="module")
def reader(path):
    return make_reader(read_templates(path))


def values(result):
    return replace(result, score_type=None, support=None, auto=None)


@pytest.mark.parametrize("course", range(5))
@pytest.mark.parametrize("crown", [0, 2, 3, 4])
def test_other_values_are_read(reader, course, crown):
    play = PlayResult(score=904815, good=307, ok=62, bad=18, combo=549, renda=70, crown=crown, course=course)
    assert isinstance(reader, FeatureResultReader)
    assert values(reader.read(screen(play))) == play


def test_other_screens_are_not_results(reader):
    assert reader.read(playing_screen()) is None


def test_unlike_pictures_are_not_read(reader):
    noise = np.random.default_rng(0)
    frame = noise.integers(0, 256, (1080, 1920, 3), np.uint8)
    assert reader.read_crown(frame) is None and reader.read_course(frame) is None
    masks = [np.full((33, 26), 255, np.uint8)]
    assert reader.read_digits("good", masks) is None
    assert reader.read_digits("good", []) is None


def test_two_near_kinds_are_not_decided(path):
    features = load_features(path)
    features["crown"][1] = features["crown"][2]
    play = replace(SAMPLES[0], crown=KINDS["crown"].names[2])
    assert FeatureResultReader(features).read(screen(play)).crown is None


def test_missing_kinds_are_told():
    with pytest.raises(ValueError, match="画像の無い種類があります: .*crown"):
        make_features([(screen(SAMPLES[0]), SAMPLES[0])])


def broken(change):
    def apply(data):
        change(data)
        return json.dumps(data)

    return apply


@pytest.mark.parametrize("damage", [
    lambda data: "x",
    lambda data: "[]",
    broken(lambda data: data.update(format_version=2)),
    broken(lambda data: data.pop("crown")),
    broken(lambda data: data["crown"].pop("0")),
    broken(lambda data: data["crown"]["0"].pop()),
    broken(lambda data: data["crown"].update({"0": [16] * 108})),
    broken(lambda data: data["crown"].update({"0": [0.5] * 108})),
])
def test_broken_files_are_refused(path, tmp_path, damage):
    bad = tmp_path / "bad.json"
    bad.write_text(damage(json.loads(path.read_text(encoding="utf-8"))), encoding="utf-8")
    with pytest.raises(FeatureFileError, match="bad.json"):
        load_features(bad)
    with pytest.raises(InputError, match="使用できない認識用データです"):
        read_templates(bad)


def test_the_bundled_data_is_only_coarse_numbers():
    """画像や、細かい升目のデータを、誤って同梱しない。"""
    data = json.loads(BUNDLED_FEATURES.read_text(encoding="utf-8"))
    assert data.keys() == {"format_version", *KINDS}
    assert sum(len(group) for name, group in data.items() if name != "format_version") == 28  # 種類ごとに 1 つだけ
    assert all(np.prod(kind.shape[:2]) <= 36 and kind.levels <= 16 for kind in KINDS.values())
    assert load_features(BUNDLED_FEATURES).keys() == KINDS.keys()
    assert not [file for file in BUNDLED_FEATURES.parent.iterdir() if file.suffix not in (".json", ".tsv")]


def test_the_file_can_be_omitted_on_the_command_line(tmp_path, capsys):
    (tmp_path / "plays.tsv").write_text("stamp\tscore\tgood\tok\tbad\tcombo\trenda\tcrown\tcourse\n", encoding="utf-8")
    assert main(["check-images", str(tmp_path), str(tmp_path / "plays.tsv"), "--templates"]) == 2
    assert "使用できる画像がありません" in capsys.readouterr().err
