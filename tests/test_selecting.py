"""選曲画面の曲名・難易度・★の読み取りと、変わったときだけ知らせる流れ。画像は合成、曲名は架空のもの。"""
from dataclasses import replace

import numpy as np
import pytest

from donderfolio.adapters.vision.select import SelectTitleCutter, is_same_letters, read_select
from donderfolio.application.selecting import SAME_COUNT, SelectedSong, Selection, SelectView
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.game_best import GameBest
from donderfolio.domain.records import Music
from tests.synthetic import (
    course_select_screen,
    draw_select_song,
    intro_screen,
    playing_screen,
    song_list_screen,
)


def listing(title="Drum gji", *args, **kwargs):
    return draw_select_song(song_list_screen(), title, *args, **kwargs)


def choosing(place, title="Drum gji", *args, **kwargs):
    return draw_select_song(course_select_screen((place,)), title, *args, place=place, **kwargs)


# ---- 画像の読み取り ----

def test_the_list_gives_the_stars_but_no_course():
    view = read_select(listing(stars=(1, 5, 7, 10)))
    assert (view.course, view.stars, view.subtitle) == (None, (1, 5, 7, 10, None), None)


@pytest.mark.parametrize("place", range(4))
def test_the_yellow_frame_gives_the_course(place):
    view = read_select(choosing(place, stars=(3, 5, 7, 10)))
    assert (view.course, view.stars) == (place, (3, 5, 7, 10, None))


def test_ura_is_told_from_oni_by_the_color():
    assert read_select(listing(ura=True)).stars == (3, 5, 7, None, 8)
    view = read_select(choosing(3, ura=True))
    assert (view.course, view.stars) == (4, (3, 5, 7, None, 8))
    assert read_select(choosing(0, ura=True)).course == 0


def test_stars_that_do_not_line_up_from_the_left_are_unknown():
    image = listing(stars=(3, 5, 7, 8))
    image[670:692, 500:520] = (40, 60, 230)  # かんたんの左端の★が隠れた
    assert read_select(image).stars == (None, 5, 7, 8, None)


def test_a_color_that_is_neither_oni_nor_ura_is_not_read():
    image = listing()
    image[580:695, 1197:1423] = (90, 90, 90)
    assert read_select(image) is None


@pytest.mark.parametrize("image", [playing_screen(), intro_screen("Drum gji"), course_select_screen(())])
def test_other_screens_are_not_read(image):
    assert read_select(image) is None
    assert SelectTitleCutter().cut(image) is None
    assert SelectTitleCutter().cut_subtitle(image) is None


def test_the_same_title_matches_across_the_two_screens():
    a, b = read_select(listing("Drum gji", "alpha")), read_select(choosing(1, "Drum gji", "alpha"))
    assert is_same_letters(a.mask, b.mask)
    other = read_select(choosing(1, "Drum gjo", "alpha"))
    assert not is_same_letters(a.mask, other.mask)


def test_dense_letters_that_mostly_overlap_are_told_apart():
    """画数の多い 1 字の曲は、違う字でもほとんど重なる。「踊」と「唱」が同じ曲になっていた。"""
    letter = np.zeros((48, 48), np.uint8)
    for start in (0, 1):
        letter[start::10] = letter[:, start::10] = 255
    other = letter.copy()
    other[22:30, 22:30] = 255  # 升目の 1 つを埋めた字。はみ出すのは全体の 1.7%
    assert is_same_letters(letter, letter.copy())
    assert not is_same_letters(letter, other)
    assert not is_same_letters(other, letter)


def test_the_subtitle_is_cut_only_when_there_is_one():
    cutter = SelectTitleCutter()
    assert cutter.cut_subtitle(listing()) == []
    assert cutter.cut_subtitle(choosing(1)) == []
    assert read_select(listing(subtitle="alpha")).subtitle is not None


# ---- 知らせる流れ ----

MASK, OTHER = np.full((50, 200), 255, np.uint8), np.full((50, 400), 255, np.uint8)
SUB_A, SUB_B = np.full((20, 100), 255, np.uint8), np.full((20, 300), 255, np.uint8)
STARS = (3, 5, 7, 8, None)
SONG = IdentifiedSong("架空の曲", Music(1, "", "架空の曲"), MASK)


class Screens:
    """画像の代わりに SelectView をそのまま渡す。"""

    def __init__(self, *answers):
        self.answers = list(answers)  # 曲名を読むたびの答え
        self.read_count = 0
        self.told, self.learned, self.logs = [], [], []
        self.selected = SelectedSong(
            lambda view: view, np.array_equal, self.identify, self.complete,
            lambda image, song: self.learned.append((image, song)), self.told.append, self.logs.append)

    def identify(self, view):
        self.read_count += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def complete(self, view, song):
        if song.music is not None:
            return song
        return IdentifiedSong(song.title, Music(2 if view.subtitle is SUB_A else 3, "", song.title), song.mask)

    def show(self, view, count=SAME_COUNT):
        for _ in range(count):
            self.selected.observe(view)


def view(mask=MASK, course=None, stars=STARS, subtitle=None):
    return SelectView(mask, subtitle, course, stars)


def test_a_song_is_told_once_after_it_settles():
    screens = Screens(SONG)
    screens.show(view(), SAME_COUNT - 1)
    assert screens.told == [] and screens.read_count == 0
    screens.show(view(), 10)
    assert screens.told == [Selection(SONG, None, STARS)]


def test_passing_songs_are_not_read():
    screens = Screens(SONG)
    for _ in range(5):
        screens.show(view(OTHER), 1)
        screens.show(view(MASK), 1)
    assert screens.read_count == 0


def test_changing_the_course_does_not_read_the_title_again():
    screens = Screens(SONG)
    for course in (None, 2, 3):
        screens.show(view(course=course))
    assert [told.course for told in screens.told] == [None, 2, 3]
    assert screens.read_count == 1


def test_an_unread_title_is_tried_again_on_the_other_screen_only():
    screens = Screens(None, SONG)
    screens.show(view())
    screens.show(view(stars=(3, 5, 7, None, 9)))
    assert screens.read_count == 1
    screens.show(view(course=1))
    assert [told.song for told in screens.told] == [None, None, SONG]


def test_an_unread_song_does_not_keep_the_previous_one():
    screens = Screens(SONG, None)
    screens.show(view())
    screens.show(view(OTHER))
    assert [told.song for told in screens.told] == [SONG, None]


def test_the_same_title_with_another_subtitle_is_another_song():
    title_only = IdentifiedSong("架空の曲", None)
    screens = Screens(title_only)
    screens.show(view(subtitle=SUB_A))
    screens.show(view(subtitle=SUB_B))
    assert [told.song.music.uid for told in screens.told] == [2, 3]
    assert screens.read_count == 1


def test_coming_back_after_a_play_tells_again():
    screens = Screens(SONG)
    screens.show(view())
    screens.show(None, 1)
    screens.show(view())
    assert len(screens.told) == 2 and screens.read_count == 1


def test_the_unread_letters_are_learned_from_the_play_and_tried_again():
    screens = Screens(None, SONG)
    screens.show(view())
    screens.show(None, 1)
    screens.selected.play_decided(SONG)
    [(image, song)] = screens.learned
    assert image.mask is MASK and song is SONG
    screens.show(view())
    assert screens.told[-1].song == SONG


def test_nothing_is_learned_from_an_uncertain_title():
    screens = Screens(None)
    screens.show(view())
    screens.selected.play_decided(IdentifiedSong("架空の曲", None))
    assert screens.learned == []


def test_an_error_is_logged_and_the_old_song_is_dropped():
    screens = Screens(SONG, RuntimeError("だめ"), None)
    screens.show(view())
    screens.show(view(OTHER))
    assert "だめ" in screens.logs[0]
    screens.show(view(OTHER, course=1))
    assert screens.told[-1].song is None


# ---- 自己ベストの取り込み ----

BEST = GameBest("真打", 900000, 300, 40, 5, 200, 60, 3)
DECIDED = IdentifiedSong("架空の曲", Music(7, "", "架空の曲"), MASK)


def importing(song, imported=True):
    screens, seen = Screens(song), []

    def import_best(found, course, best, mask):
        assert mask is screens.selected._view.mask  # 後で曲名を修正できるように、そのとき出ている字を渡す
        seen.append((found, course, best))
        return imported

    screens.selected._import_best = import_best
    return screens, seen


def test_the_best_is_passed_once_before_telling():
    screens, seen = importing(DECIDED)
    screens.show(replace(view(), course=1, best=BEST), SAME_COUNT - 1)
    assert seen == []
    screens.show(replace(view(), course=1, best=BEST), 5)
    assert seen == [(DECIDED, 1, BEST)] and len(screens.told) == 1


def test_a_best_that_appears_late_is_told_again_only_when_it_changed():
    for imported, count in ((True, 2), (False, 1)):
        screens, seen = importing(DECIDED, imported)
        screens.show(replace(view(), course=1))
        screens.show(replace(view(), course=1, best=BEST))
        assert len(seen) == 1 and len(screens.told) == count


def chosen(course=1, mask=MASK):
    return replace(view(mask, course), best=BEST)


def switching(*answers):
    """曲の一覧と難易度の選択で、字の写り方が少し違う。大きさの差だけを見て、同じ字とみなす。"""
    screens, seen = importing(None)
    screens.answers = list(answers)
    screens.selected._same_letters = lambda a, b: abs(a.shape[1] - b.shape[1]) <= 5
    return screens, seen


NEAR = np.full((50, 203), 255, np.uint8)
WRONG = IdentifiedSong("別の架空の曲", Music(8, "", "別の架空の曲"), NEAR)


def test_the_title_is_read_again_before_importing_from_the_other_screen():
    screens, seen = switching(DECIDED, DECIDED)
    screens.show(view())
    screens.show(chosen(1, NEAR))
    screens.show(chosen(2, NEAR))
    assert [course for _, course, _ in seen] == [1, 2] and screens.read_count == 2


def test_another_title_with_similar_letters_is_not_imported():
    screens, seen = switching(DECIDED, WRONG, WRONG)
    screens.show(view())
    screens.show(chosen(mask=NEAR), 10)
    screens.show(chosen(2, mask=NEAR))
    assert seen == [] and screens.told[-1].song is None and screens.read_count == 2
    assert "別の架空の曲" in screens.logs[0]
    screens.show(None, 1)  # 選び直すと、正しい曲で始める
    screens.show(chosen(mask=NEAR))
    assert seen == [(WRONG, 1, BEST)]


def test_an_unreadable_title_is_shown_but_not_imported_until_it_is_learned():
    screens, seen = switching(DECIDED, None, DECIDED)
    screens.show(view())
    screens.show(chosen(mask=NEAR))
    screens.show(chosen(2, mask=NEAR))
    assert seen == [] and screens.told[-1].song == DECIDED and screens.read_count == 2
    screens.show(None, 1)
    screens.selected.play_decided(DECIDED)
    assert [image.mask is NEAR for image, _ in screens.learned] == [True]
    screens.show(chosen(mask=NEAR))
    assert seen == [(DECIDED, 1, BEST)]


@pytest.mark.parametrize("best", [None, BEST])
def test_only_an_unread_title_of_the_course_screen_is_kept(best):
    """自己ベストの有無によらず残す。曲の一覧で止まっただけの曲は残さない。"""
    def shown(screens):
        screens.selected._keep_unread = (kept := []).append
        screens.show(view())
        assert kept == []
        screens.show(replace(view(NEAR, 1), best=best))
        screens.show(replace(view(NEAR, 2), best=best))  # 難易度を変えても、読み直さない
        return [mask is NEAR for mask in kept]

    assert shown(switching(None, None)[0]) == [True]
    assert shown(switching(DECIDED, None)[0]) == [True]  # 曲の一覧では読めても、難易度の選択の字を読めなければ取り込めない
    assert shown(switching(DECIDED, DECIDED)[0]) == shown(switching(None, DECIDED)[0]) == []


@pytest.mark.parametrize("song", [None, IdentifiedSong("架空の曲", None)])
def test_an_undecided_song_imports_nothing(song):
    screens, seen = importing(song)
    screens.selected._complete = lambda image, found: found
    screens.show(replace(view(), course=1, best=BEST))
    assert seen == []
