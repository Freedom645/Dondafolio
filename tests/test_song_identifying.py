"""リザルト画像から曲を決める流れ。OCR は偽物、曲名は架空のもの。"""
import sqlite3
from contextlib import closing

import numpy as np
import pytest

from donderfolio.adapters.store import Store
from donderfolio.adapters.vision.title_ocr import ResultTitleCutter, title_between
from donderfolio.application.ports import OcrInput
from donderfolio.application.song_identifying import IdentifiedSong, SongIdentifier
from donderfolio.domain.play import PlayResult
from donderfolio.domain.records import Music
from tests.synthetic import result_screen

LONG = "そらとぶ架空のくじら"
IMAGE = np.zeros((1080, 1920, 3), np.uint8)


def musics(*titles):
    return [Music(uid, "", title) for uid, title in enumerate(titles, start=1)]


class FakeCutter:
    """幅が width の曲名を切り出したことにする。4 枚のうち後の 2 枚は、英字で挟んだもの。"""

    def __init__(self, width):
        self.mask = np.full((50, width), 255, np.uint8)

    def cut(self, image):
        return self

    def ocr_inputs(self):
        return [OcrInput(IMAGE, way) for way in (str, str, title_between, title_between)]


class FakeOcr:
    def __init__(self, *answers):
        self.answers = answers
        self.count = 0

    def read(self, image):
        answer = self.answers[self.count % 4] if self.answers else ""
        self.count += 1
        if isinstance(answer, Exception):
            raise answer
        return answer


class BrokenMemory:
    def find_title(self, mask):
        raise OSError("読めない")

    similar_titles = near_titles = find_title

    def remember_title(self, title, mask):
        raise OSError("書けない")


@pytest.fixture
def store(tmp_path):
    with closing(Store(tmp_path / "donderfolio.sqlite3")) as opened:
        yield opened


@pytest.fixture
def logs():
    return []


@pytest.fixture
def readings():
    """ログファイルだけに残す、OCR の認識結果。"""
    return []


@pytest.fixture
def identify(store, logs, readings):
    def run(ocr, songs, width=500, memory=store):
        return SongIdentifier(FakeCutter(width), memory, ocr, songs, logs.append, detail=readings.append).identify(IMAGE)

    return run


def remembered(store, width=500):
    return store.find_title(FakeCutter(width).mask)


@pytest.mark.parametrize("place", range(4))
def test_one_readable_image_is_enough(identify, store, logs, place):
    songs = musics("まったく別のタイトル", LONG)
    answers = ["", "読めない", "Title: is OK.", ""]
    answers[place] = LONG if place < 2 else f"TitIe: {LONG} is 0"
    assert identify(FakeOcr(*answers), songs) == IdentifiedSong(LONG, songs[1])
    assert remembered(store) == LONG
    assert logs == []


def test_different_titles_are_not_decided(identify, store, logs, readings):
    ocr = FakeOcr("架空の歌", "架空の笛", "Title: 架空の歌 is OK.", "")
    assert identify(ocr, musics("架空の歌", "架空の笛"), 200) is None
    assert remembered(store, 200) is None
    assert len(logs) == len(readings) == 1
    assert all(repr(text) in readings[0] for text in ocr.answers)


def test_the_second_time_does_not_need_ocr(store, logs):
    screen = result_screen(PlayResult(score=1, good=1, ok=1, bad=1, combo=1, renda=1, crown=2, course=2),
                           title="Drum gji")
    songs = musics(LONG, "架空の太鼓")
    ocr = FakeOcr("", "", "Title: 架空の太鼓 is OK.", "")
    identifier = SongIdentifier(ResultTitleCutter(), store, ocr, songs, logs.append)
    assert identifier.identify(screen) == IdentifiedSong("架空の太鼓", songs[1])
    assert ocr.count == 4
    assert identifier.identify(screen) == IdentifiedSong("架空の太鼓", songs[1])
    assert ocr.count == 4


def test_a_dropped_letter_is_noticed_by_the_width(identify, store, logs):
    songs = musics("空", "空海")
    assert identify(FakeOcr("空", "", "Title: 空 is OK.", ""), songs, 110) is None
    assert remembered(store, 110) is None
    assert "認識漏れ" in logs[0]
    # 読み落とした読みは数えないので、ほかの読みで決まる
    assert identify(FakeOcr("空", "空海", "", ""), songs, 110) == IdentifiedSong("空海", songs[1])


@pytest.mark.parametrize(("title", "limit"), [
    ("空", 70), ("空Ａb", 175), ("THE LONG IMAGINARY SONG", 23 * 35)])
def test_the_width_limit(identify, title, limit):
    songs = musics(title)
    assert identify(FakeOcr(title, "", "", ""), songs, limit + 1) is None
    assert identify(FakeOcr(title, "", "", ""), songs, limit) == IdentifiedSong(title, songs[0])


def test_a_near_title_is_not_remembered(identify, store):
    songs = musics(LONG)
    near = LONG[:-1] + "う"
    assert identify(FakeOcr(near, near, "", ""), songs) == IdentifiedSong(LONG, songs[0])
    assert remembered(store) is None
    # 完全に同じ読みが 1 枚でもあれば覚える
    assert identify(FakeOcr(near, "", "", f"Title: {LONG} is OK."), songs) == IdentifiedSong(LONG, songs[0])
    assert remembered(store) == LONG


@pytest.mark.parametrize(("width", "found"), [(151, False), (152, True), (280, True), (281, False)])
def test_missing_letters_are_filled_only_when_the_width_fits(identify, store, logs, width, found):
    songs = musics("架空歌集", LONG)
    expected = IdentifiedSong("架空歌集", songs[0]) if found else None
    assert identify(FakeOcr("", "空", "", "Title: 架歌集 is OK."), songs, width) == expected
    assert remembered(store, width) is None  # 確かではないので覚えない
    assert (logs == []) == found


def test_unreadable_titles_are_not_decided(identify, store, logs, readings):
    # 挟んだ英字が見つからない読みは、曲名と同じでも使わない
    assert identify(FakeOcr("", "読めない", LONG, f"Title: {LONG}"), musics(LONG)) is None
    assert remembered(store) is None
    assert "特定失敗" in logs[0] and "読めない" in readings[0] and "読めない" not in logs[0]


def test_a_remembered_title_that_left_the_list_is_read_again(identify, store):
    store.remember_title("消えた歌", FakeCutter(500).mask)
    songs = musics(LONG)
    ocr = FakeOcr(LONG, "", "", "")
    assert identify(ocr, songs) == IdentifiedSong(LONG, songs[0])
    assert ocr.count == 4


def test_songs_with_the_same_title(identify):
    songs = [Music(1, "", LONG), Music(2, "", LONG, "別の副題")]
    ocr = FakeOcr(LONG, "", "", "")
    assert identify(ocr, songs) == IdentifiedSong(LONG, None)
    assert identify(ocr, songs) == IdentifiedSong(LONG, None)
    assert ocr.count == 4  # 2 回目は学習した画像で決まる


def test_an_image_without_a_title(store, logs):
    ocr = FakeOcr()
    assert SongIdentifier(ResultTitleCutter(), store, ocr, musics(LONG), logs.append).identify(IMAGE) is None
    assert ocr.count == 0
    assert "検出に失敗" in logs[0]


def test_ocr_failure(identify, store, logs, readings):
    assert identify(FakeOcr(LONG, OSError("boom"), "", ""), musics(LONG)) is None
    assert remembered(store) is None
    assert "boom" in logs[0] and LONG in readings[0]


def test_memory_failure_does_not_lose_the_title(identify, logs):
    songs = musics(LONG)
    assert identify(FakeOcr(LONG, "", "", ""), songs, memory=BrokenMemory()) == IdentifiedSong(LONG, songs[0])
    assert ["読めない" in logs[0], "書けない" in logs[1]] == [True, True]


def test_database_failure_does_not_lose_the_title(identify, store, logs):
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("DROP TABLE title_image")
    songs = musics(LONG)
    assert identify(FakeOcr(LONG, "", "", ""), songs) == IdentifiedSong(LONG, songs[0])
    assert len(logs) == 2


def test_a_taught_title_is_learned_on_the_other_screen(store, logs):
    # プレイ開始画面の字は、リザルトの字と少し大きさが違い、同じ形とは判定されない
    songs = musics("架空")
    result = SongIdentifier(FakeCutter(100), store, FakeOcr(), songs, logs.append)
    intro = SongIdentifier(FakeCutter(105), store, FakeOcr(), songs, logs.append)
    store.teach_title("架空", FakeCutter(100).mask)
    assert remembered(store, 105) is None
    logs.clear()
    intro.learn(IMAGE, result.identify(IMAGE))
    intro.learn(IMAGE, result.identify(IMAGE))
    assert logs == ["文字を学習: 架空"]
    assert remembered(store, 105) == "架空"
    assert intro.identify(IMAGE) == IdentifiedSong("架空", songs[0])


@pytest.mark.parametrize("width", [60, 140])
def test_letters_of_another_size_are_not_learned(store, logs, width):
    # 字が欠けた形を覚えると、別の曲名と同じ形になりうる
    songs = musics("架空")
    song = SongIdentifier(FakeCutter(100), store, FakeOcr("架空", "", "", ""), songs, logs.append).identify(IMAGE)
    intro = SongIdentifier(FakeCutter(width), store, FakeOcr(), songs, logs.append)
    intro.learn(IMAGE, song)
    assert remembered(store, width) is None and remembered(store, 100) == "架空"
    assert logs == []


def test_a_near_title_is_not_learned(identify, store, logs):
    songs = musics(LONG)
    song = identify(FakeOcr(LONG[:-1] + "ろ", "", "", ""), songs)
    assert song is not None
    intro = SongIdentifier(FakeCutter(505), store, FakeOcr(), songs, logs.append)
    intro.learn(IMAGE, song)
    assert intro.identify(IMAGE) is None


# ---- 終わりの Ⅰ・Ⅱ・Ⅲ ----

NUMBERED = musics("架空の世界 Ⅰ", "架空の世界 Ⅱ", "架空の世界 Ⅲ", "まったく別のタイトル")


def lines_mask(count, width=350):
    """右端に、縦線が count 本並ぶ曲名の字の形。"""
    mask = np.zeros((50, width), np.uint8)
    mask[:, : width - 80] = 255
    for n in range(count):
        mask[:, width - 6 - n * 12 : width - n * 12] = 255
    return mask


class LinesCutter(FakeCutter):
    def __init__(self, count):
        self.mask = lines_mask(count)


@pytest.mark.parametrize("count, title", [(1, "架空の世界 Ⅰ"), (2, "架空の世界 Ⅱ"), (3, "架空の世界 Ⅲ")])
@pytest.mark.parametrize("read", ["架空の世界 Ⅱ", "架空の世界工", "架空の世界 III", "架空の世界"])
def test_the_last_numeral_comes_from_the_shape_not_from_the_reading(store, logs, count, title, read):
    song = SongIdentifier(LinesCutter(count), store, FakeOcr(*[read] * 4), NUMBERED, logs.append).identify(IMAGE)
    assert song.title == title and song.music.title == title


def test_an_unclear_numeral_is_not_decided(store, logs):
    song = SongIdentifier(LinesCutter(4), store, FakeOcr(*["架空の世界 Ⅱ"] * 4), NUMBERED, logs.append).identify(IMAGE)
    assert song is None


def test_a_numeral_remembered_wrongly_is_not_used(store, logs):
    store.remember_title("架空の世界 Ⅱ", lines_mask(3))
    song = SongIdentifier(LinesCutter(3), store, FakeOcr(*["架空の世界 Ⅱ"] * 4), NUMBERED, logs.append).identify(IMAGE)
    assert song.title == "架空の世界 Ⅲ"


def test_a_numeral_without_similar_songs_is_read_as_before(store, logs):
    songs = musics("架空の世界 Ⅱ", "まったく別のタイトル")
    assert SongIdentifier(LinesCutter(0), store, FakeOcr(*["架空の世界 Ⅱ"] * 4), songs, logs.append).identify(IMAGE).title == "架空の世界 Ⅱ"


# ---- 標準の曲名データ ----

class FakeHints:
    def __init__(self, *titles):
        self.titles = list(titles)

    def near_titles(self, mask):
        return self.titles


@pytest.fixture
def hinted(store, logs):
    def run(songs, *near, width=200, ocr=None):
        return SongIdentifier(FakeCutter(width), store, ocr or FakeOcr(), songs, logs.append,
                              hints=FakeHints(*near)).identify(IMAGE)

    return run


def test_the_bundled_data_decides_when_ocr_does_not(hinted, store, logs):
    songs = musics("架空の歌", "架空の笛")
    assert hinted(songs, "架空の歌") == IdentifiedSong("架空の歌", songs[0])
    assert remembered(store, 200) is None  # 誤りだったときに固定しないよう、覚えない
    assert logs == []


def test_ocr_goes_before_the_bundled_data(hinted):
    assert hinted(musics("架空の歌", "架空の笛"), "架空の笛", ocr=FakeOcr(*["架空の歌"] * 4)).title == "架空の歌"


@pytest.mark.parametrize("near, width", [
    ([], 200),
    (["架空の歌", "架空の笛"], 200),  # 1 つに決まらない
    (["リストに無い"], 300),
    (["架空の歌"], 281),  # 字数と幅が合わない
    (["架空の歌"], 151),
])
def test_the_bundled_data_leaves_doubtful_songs_empty(hinted, near, width):
    assert hinted(musics("架空の歌", "架空の笛"), *near, width=width) is None


def test_the_bundled_data_does_not_settle_ocr_that_disagrees(hinted):
    ocr = FakeOcr("架空の歌", "架空の笛", "", "")
    assert hinted(musics("架空の歌", "架空の笛"), "架空の歌", ocr=ocr) is None


def test_the_bundled_data_leaves_songs_with_the_same_title_undecided(hinted):
    songs = [Music(1, "", "架空の歌", subtitle="一"), Music(2, "", "架空の歌", subtitle="二")]
    assert hinted(songs, "架空の歌") == IdentifiedSong("架空の歌", None)
