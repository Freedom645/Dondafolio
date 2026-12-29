"""届いた曲名のデータの確かめ方。曲名は架空のもの、フォントで描く代わりに決まった形を使う。"""
import csv

import numpy as np
import pytest

from donderfolio.adapters.sharing import TaughtTitle, sharing_text
from donderfolio.adapters.vision.title_features import (
    BUNDLED_TITLES,
    encode_cells,
    load_cells,
    load_title_features,
    write_titles,
)
from scripts.check_shared import CANDIDATE, DONE, HOLD, OK, add_titles, decode, judge, main, read_responses
from tests.test_title_features import shape

SONG, FLUTE, DRUM, OLD = "架空の歌", "架空の笛", "架空の鼓", "架空の琴"
TITLES = [SONG, FLUTE, DRUM, OLD]
CELLS = {title: encode_cells(shape(number), title) for number, title in enumerate(TITLES)}
DRAWN = {title: decode(cells, title) for title, cells in CELLS.items()}


def text(*titles, cells=None):
    return sharing_text(TaughtTitle(title, cells or CELLS[title], False) for title in titles)


@pytest.fixture
def respond(tmp_path):
    def write(*answers):
        path = tmp_path / "回答.csv"
        with open(path, "w", encoding="utf-8", newline="") as file:
            csv.writer(file).writerows([["タイムスタンプ", "データ"], *(["2026/01/02", answer] for answer in answers)])
        return path

    return write


def verdict(title, received, own=None, bundled=None, drawn=DRAWN):
    return {v.title: v for v in judge(received, own or {}, bundled or {}, drawn)}[title]


def test_what_the_app_sends_is_read(respond):
    received = read_responses(respond(text(SONG, FLUTE), text(SONG)), set(TITLES))
    assert {title: len(cells) for title, cells in received.titles.items()} == {SONG: 2, FLUTE: 1}
    assert (received.responses, received.broken, received.unlisted) == (2, 0, 0)
    assert np.array_equal(received.titles[FLUTE][0], DRAWN[FLUTE])


def test_broken_answers_are_dropped(respond):
    received = read_responses(respond(
        "いたずら", "", text(SONG).replace("Donderfolio 2", "Donderfolio 9"), text("リストに無い", cells="0" * 64),
        text(SONG, cells="g" * 64), text(SONG, cells="0" * 63), text(SONG, SONG)), set(TITLES))
    assert (received.responses, received.broken, received.unlisted) == (7, 5, 1)
    assert [len(cells) for cells in received.titles.values()] == [1]  # 1 件の回答に同じ曲が 2 回あっても 1 つ


def test_answers_in_the_old_form_are_counted_apart(respond):
    """0.7.0 より前のアプリから届くもの。いたずらと区別する。"""
    old = "Dondafolio 1 0.6.1\n" + "0" * 36 + f" {SONG}\n" + "1" * 36 + f" {FLUTE}"
    received = read_responses(respond(old, text(DRUM)), set(TITLES))
    assert (received.outdated, received.broken, received.unlisted) == (2, 0, 0)
    assert received.titles.keys() == {DRUM}


def test_answers_from_an_app_with_the_old_name_are_read(respond):
    received = read_responses(respond(text(SONG).replace("Donderfolio", "Dondafolio")), set(TITLES))
    assert (received.broken, received.titles.keys()) == (0, {SONG})


def test_only_what_matches_the_own_screen_is_good():
    one = [DRAWN[SONG]]
    assert verdict(SONG, {SONG: one}, own={SONG: one}).result == OK
    assert verdict(SONG, {SONG: one}).result == HOLD
    assert verdict(SONG, {SONG: one * 2}).result == CANDIDATE


@pytest.mark.parametrize(("options", "reason"), [
    ({"received": {SONG: [DRAWN[SONG], DRAWN[FLUTE]]}}, "違う形が届いている"),
    ({"received": {SONG: [DRAWN[FLUTE]] * 2}, "own": {SONG: [DRAWN[SONG]]}}, "作者の画面の形と違う"),
    ({"received": {SONG: [DRAWN[SONG]] * 2, FLUTE: [DRAWN[SONG]]}}, f"ほかの曲のデータと近い: {FLUTE}"),
    ({"received": {SONG: [DRAWN[SONG]] * 2}, "bundled": {OLD: DRAWN[SONG]}}, f"ほかの曲のデータと近い: {OLD}"),
    ({"received": {SONG: [DRAWN[SONG]] * 2}, "drawn": DRAWN | {DRUM: DRAWN[SONG]}}, f"見分けられない曲がある: {DRUM}"),
    ({"received": {SONG: [DRAWN[FLUTE]] * 2}}, "番目"),
])
def test_doubtful_data_is_held(options, reason):
    found = verdict(SONG, **options)
    assert found.result == HOLD
    assert any(reason in text for text in found.reasons), found.reasons


def test_titles_already_bundled_are_told_apart():
    assert verdict(OLD, {OLD: [DRAWN[OLD]]}, bundled={OLD: DRAWN[OLD]}).result == DONE


@pytest.fixture
def bundled(tmp_path):
    path = tmp_path / "titles.json"
    path.write_text(write_titles({OLD: DRAWN[OLD]}), encoding="utf-8")
    return path


def test_only_the_chosen_titles_are_added(bundled):
    verdicts = judge({SONG: [DRAWN[SONG]] * 2, FLUTE: [DRAWN[FLUTE]] * 2}, {}, {}, DRAWN)
    add_titles(bundled, verdicts, [SONG])
    features = load_title_features(bundled)
    assert features.near_titles(shape(0)) == [SONG]
    assert features.near_titles(shape(3)) == [OLD]
    assert features.near_titles(shape(1)) == []


@pytest.mark.parametrize("title", [FLUTE, DRUM])
def test_nothing_is_written_when_a_title_is_not_good(bundled, title):
    before = bundled.read_bytes()
    verdicts = judge({SONG: [DRAWN[SONG]] * 2, FLUTE: [DRAWN[FLUTE]]}, {}, {}, DRAWN)
    with pytest.raises(ValueError, match=title):
        add_titles(bundled, verdicts, [SONG, title])
    assert bundled.read_bytes() == before


def test_the_command_does_not_print_what_strangers_wrote(respond, bundled, tmp_path, capsys):
    songs = tmp_path / "songs.tsv"
    songs.write_text("title\tcourse\tstar\n" + "".join(f"{title}\t3\t5\n" for title in TITLES), encoding="utf-8")
    answers = respond("\x1b[31mいたずら", text("\x1b[31mいたずら", cells="0" * 64), text(SONG), text(SONG))
    before = bundled.read_bytes()

    def run(*options):
        return main([str(answers), *options], lambda titles: DRAWN, songs, bundled)

    assert run() == 0
    printed = capsys.readouterr().out
    assert "いたずら" not in printed and "\x1b" not in printed
    assert f"[{CANDIDATE}] {SONG}" in printed
    assert bundled.read_bytes() == before  # --add が無ければ、何も変えない
    assert run("--add", FLUTE) == 1
    assert bundled.read_bytes() == before
    assert run("--add", SONG) == 0
    assert load_cells(bundled).keys() == {OLD, SONG}


def test_making_the_data_again_gives_the_same_file():
    text = BUNDLED_TITLES.read_text(encoding="utf-8")
    assert write_titles(load_cells(BUNDLED_TITLES)) == text
