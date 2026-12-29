"""プレイ開始画面で曲を決めておく流れ。画像の代わりに文字列を渡す。"""
import pytest

from donderfolio.application.play_start import ATTEMPTS, StartingSong
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.records import Music

DRUM = IdentifiedSong("架空の太鼓", Music(1, "", "架空の太鼓"))
FLUTE = IdentifiedSong("架空の笛", Music(2, "", "架空の笛"))
INTRO, OTHER = "始まり", "選曲"


class World:
    def __init__(self, *intro, result=None):
        self.intro, self.result = list(intro), result
        self.logs, self.tried, self.learned = [], 0, []
        self.song = StartingSong(
            lambda image: image == INTRO, self._identify, self._read_result,
            lambda image, song: self.learned.append((image, song)), self.logs.append)

    def _read_result(self, image, known):
        self.known = known
        return self.result

    def _identify(self, image):
        self.tried += 1
        answer = self.intro.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def see(self, *images):
        for image in images:
            self.song.observe(image)
        return self


def test_the_song_is_decided_once_before_the_play_starts():
    world = World(DRUM).see(OTHER, *[INTRO] * 20)
    assert world.song.start() == DRUM
    assert world.tried == 1


@pytest.mark.parametrize("first", [None, RuntimeError("壊れた")])
def test_a_later_image_is_tried_when_the_first_fails(first):
    world = World(first, DRUM).see(*[INTRO] * ATTEMPTS[1])
    assert world.song.start() == DRUM
    assert len(world.logs) == (first is not None)


def test_trying_stops_after_the_last_attempt():
    world = World(None, None).see(*[INTRO] * 50)
    assert world.song.start() is None
    assert world.tried == len(ATTEMPTS)


def test_the_song_does_not_carry_over():
    world = World(DRUM, FLUTE).see(*[INTRO] * 5)
    assert world.song.start() == DRUM
    assert world.song.start() is None  # プレイ開始画面を見ていない
    assert world.see(*[INTRO] * 5, OTHER).song.start() is None  # 選曲に戻った


@pytest.mark.parametrize(("intro", "result", "expected", "logs"), [
    (DRUM, DRUM, DRUM, 0),
    (None, DRUM, DRUM, 0),
    (DRUM, None, DRUM, 1),
    (DRUM, FLUTE, None, 1),  # どちらかが誤り。推測で選ばない
    (None, None, None, 0),
])
def test_the_result_is_combined_with_the_intro(intro, result, expected, logs):
    world = World(intro, intro, result=result).see(*[INTRO] * 10)
    world.song.start()
    assert world.song.identify("リザルト") == expected
    assert len(world.logs) == logs


def test_an_unread_intro_is_learned_from_its_result():
    world = World(None, None, result=DRUM).see(*[INTRO] * 10)
    world.song.start()
    assert world.learned == []
    world.song.identify("リザルト")
    world.song.identify("リザルト")
    assert world.learned == [(INTRO, DRUM)]


@pytest.mark.parametrize(("intro", "result"), [((DRUM,), DRUM), ((None, DRUM), DRUM), ((DRUM,), FLUTE), ((None, None), None)])
def test_nothing_is_learned_from_a_read_intro_or_an_unread_result(intro, result):
    world = World(*intro, result=result).see(*[INTRO] * 10)
    world.song.start()
    world.song.identify("リザルト")
    assert world.learned == []


@pytest.mark.parametrize("between", [(), (OTHER,)])
def test_an_abandoned_intro_is_not_learned_as_the_next_song(between):
    world = World(None, None, result=FLUTE).see(*[INTRO] * 10)
    world.song.start()
    world.see(*between).song.start()  # 次のプレイのプレイ開始画面は見ていない
    world.song.identify("リザルト")
    world = World(None, None, result=FLUTE).see(*[INTRO] * 10, OTHER)  # 始まる前に選曲へ戻った
    world.song.start()
    world.song.identify("リザルト")
    assert world.learned == []


def test_an_undecided_song_is_tried_again_with_a_later_image():
    unsure, tried = IdentifiedSong("架空の太鼓", None), []

    def complete(image, song):
        tried.append(song)
        return song if len(tried) < 2 else DRUM

    song = StartingSong(lambda image: True, lambda image: unsure, lambda image, known: unsure, lambda *arguments: None, print, complete)
    for _ in range(20):
        song.observe(INTRO)
    assert song.start() == DRUM
    assert tried == [unsure] * 2
    assert song.identify("リザルト") == DRUM  # リザルトでは曲名しか分からない


@pytest.mark.parametrize(("intro", "known"), [(DRUM, True), (None, False)])
def test_the_result_is_told_whether_the_title_is_already_known(intro, known):
    world = World(intro, intro).see(*[INTRO] * 10)
    world.song.start()
    world.song.identify("リザルト")
    assert world.known is known


@pytest.mark.parametrize(("intro", "result", "kept"), [
    (None, None, [INTRO]), (None, DRUM, [INTRO]), (DRUM, DRUM, []), (DRUM, None, []),
    (DRUM, FLUTE, [INTRO]),  # 開始画面を誤って覚えているかもしれない
])
def test_an_undecided_intro_is_kept_and_linked_to_its_play(intro, result, kept):
    images, links = [], []
    song = StartingSong(
        lambda image: True, lambda image: intro, lambda image, known: result, lambda *arguments: None, lambda text: None,
        keep=lambda image: images.append(image) or 7, link=lambda *numbers: links.append(numbers))
    for _ in range(10):
        song.observe(INTRO)
    song.start()
    song.keep_unread()
    song.identify("リザルト")
    song.recorded(3)
    assert images == kept and links == [(7, 3)] * len(kept)
    song.start()  # 開始画面を見ていない次のプレイには、結び付けない
    song.keep_unread()
    song.recorded(4)
    assert images == kept and len(links) == len(kept)
