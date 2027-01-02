"""覚えた字だけから曲名を決める規則。1 つの画面で覚えた字を、写り方の違うほかの画面でも使う。曲名は架空のもの。"""
from contextlib import closing

import numpy as np
import pytest

from donderfolio.adapters.store import Store
from donderfolio.adapters.vision.select import SelectTitleCutter, is_same_letters
from donderfolio.adapters.vision.title import extract_title, is_same_title
from donderfolio.application.song_identifying import IdentifiedSong, LearnedTitles, SongIdentifier
from donderfolio.domain.records import Music
from tests.synthetic import course_select_screen, draw_select_song, draw_title
from tests.test_song_identifying import lines_mask

FLUTE, DRUM, BOX = "架空の笛", "架空の太鼓", "架空の箱"  # 笛と箱は 1 字違い
NAME = "Drum gj"
DOT = ((2, 46, 8, 5),)  # 写り方の違いの代わり。is_same_letters では違う字になるが、粗い升目では近い
MASK = np.full((48, 190), 255, np.uint8)


def course_mask(text=NAME):
    return SelectTitleCutter().cut(draw_select_song(course_select_screen((1,)), text, place=1)).mask


def result_mask(text=NAME, marks=()):
    image = np.zeros((1080, 1920, 3), np.uint8)
    draw_title(image, text, marks)
    return extract_title(image)


@pytest.fixture
def store(tmp_path):
    with closing(Store(tmp_path / "donderfolio.sqlite3")) as opened:
        yield opened


class Near:
    """どの字の形にも、決まった曲名を答える。"""

    def __init__(self, same=None, similar=(), near=()):
        self.same, self.similar, self.near = same, similar, near

    def find_title(self, mask):
        return self.same

    def similar_titles(self, mask):
        return list(self.similar)

    def near_titles(self, mask):
        return list(self.near)


def learned(memory, *hinted, titles=(FLUTE, DRUM), hints=True):
    return LearnedTitles(memory, titles, Near(near=hinted) if hints else None)


def test_letters_of_another_screen_are_found(store):
    store.teach_title(FLUTE, course_mask())
    other = result_mask()
    assert not is_same_title(other, course_mask()) and is_same_letters(other, course_mask())
    assert store.find_title(other) is None
    assert learned(store).recall(other) == FLUTE


def test_coarse_cells_decide_only_when_guessing(store):
    store.teach_title(FLUTE, course_mask())
    other = result_mask(marks=DOT)
    assert not is_same_letters(other, course_mask())
    assert learned(store).recall(other) is None and learned(store).guess(other) == FLUTE
    assert learned(store).guess(result_mask("WHMN HM")) is None
    # 1 字違いの曲名がリストにあれば、覚えていないほうの曲かもしれない
    assert learned(store, titles=(FLUTE, BOX)).guess(other) is None
    assert learned(store, titles=(FLUTE, BOX)).recall(course_mask()) == FLUTE  # 同じ画面では決まる


@pytest.mark.parametrize(("similar", "hinted", "title"), [
    ([FLUTE], [], FLUTE),
    ([FLUTE], [FLUTE], FLUTE),
    ([FLUTE, DRUM], [], None),  # 1 つに決まらない
    ([FLUTE], [DRUM], None),  # 標準の曲名データと違う
    (["架空の長い長い笛"], [], None),  # 字の幅が合わない
    (["リストに無"], [], None),
    ([], [FLUTE], None),
])
def test_similar_letters_must_point_to_one_song(similar, hinted, title):
    assert learned(Near(similar=similar), *hinted).recall(MASK) == title


@pytest.mark.parametrize(("near", "hinted", "title"), [
    ([FLUTE], [], FLUTE),
    ([], [FLUTE], FLUTE),
    ([FLUTE], [FLUTE], FLUTE),
    ([FLUTE, DRUM], [], None),
    ([FLUTE], [DRUM], None),
    (["架空の長い長い笛"], [], None),
    (["リストに無"], [], None),
    ([FLUTE, "リストに無"], [], None),
])
def test_cells_must_point_to_one_song(near, hinted, title):
    assert learned(Near(near=near), *hinted).guess(MASK) == title


def test_two_songs_are_counted_before_leaving_out_the_ones_that_look_alike():
    """似た曲があって決められない曲名も、もう一方の曲名を決めない理由になる。"""
    assert learned(Near(near=[FLUTE, DRUM]), titles=(FLUTE, BOX, DRUM)).guess(MASK) is None
    assert learned(Near(near=[DRUM]), titles=(FLUTE, BOX, DRUM)).guess(MASK) == DRUM


def test_a_form_taught_on_the_same_screen_goes_before_the_bundled_data():
    assert learned(Near(same=FLUTE), DRUM).recall(MASK) == FLUTE


def test_the_last_numeral_is_checked_on_every_step():
    titles = ("架空の世界 Ⅰ", "架空の世界 Ⅱ")
    similar, hinted = learned(Near(similar=titles[1:]), titles=titles), learned(Near(), titles[1], titles=titles)
    for find in (similar.recall, hinted.guess):
        assert find(lines_mask(2)) == titles[1]
        assert find(lines_mask(1)) != titles[1] and find(lines_mask(3)) is None
    # 学習した字の升目では、1 字違いの曲名なので、本数が合っても決めない
    assert learned(Near(near=titles[1:]), titles=titles).guess(lines_mask(2)) is None


class Cutter:
    def __init__(self, mask):
        self.mask = mask

    def cut(self, image):
        return self

    def ocr_inputs(self):
        return []


def test_a_title_from_cells_is_not_learned(store):
    store.teach_title(FLUTE, course_mask())
    songs, mask = [Music(1, "", FLUTE), Music(2, "", DRUM)], result_mask(marks=DOT)
    identifier = SongIdentifier(Cutter(mask), store, None, songs, lambda text: None)
    song = identifier.identify(None)
    assert song == IdentifiedSong(FLUTE, songs[0]) and song.mask is None and song.hinted
    identifier.learn(None, song)  # ほかの画面の字も、この曲名では覚えない
    assert store.find_title(mask) is None and not identifier.recalls(mask)


def test_teaching_replaces_the_wrong_title_of_other_screens(store):
    store.teach_title(DRUM, result_mask())
    assert store.teach_title(FLUTE, course_mask()) == (False, [DRUM])
    assert store.find_title(result_mask()) == DRUM
    assert store.teach_title(FLUTE, course_mask(), overwrite=True) == (True, [DRUM])
    assert learned(store).recall(result_mask()) == FLUTE


def test_only_letters_of_the_result_are_offered_for_sharing(store):
    store.teach_title(FLUTE, course_mask())
    assert store.taught_titles() == []
    near = course_mask().copy()
    near[0, np.flatnonzero(near[0])[0]] = 0  # 同じ形とみなす、リザルト画面の字
    store.teach_title(FLUTE, near, from_result=True)
    [(title, mask, form)] = store.taught_titles()
    assert (title, form) == (FLUTE, 0) and np.array_equal(mask, near)
