"""OCR の文字列から曲名を決める規則。曲名は架空のもの。"""
import pytest

from donderfolio.domain.records import Music
from donderfolio.domain.song_match import SongMatch, is_one_letter_apart, match_partial, match_song


def musics(*titles):
    return [Music(uid, "", title) for uid, title in enumerate(titles, start=1)]


@pytest.mark.parametrize("text", [
    "Kakuu ソング!", "ＫＡＫＵＵ\u3000ソング！", "k a k u u ｿ ﾝ ｸﾞ !\n", "KAKUUソング!"])
def test_same_after_normalizing(text):
    songs = musics("Kakuu ソング!", "Kakuu ソンク!")  # 似た曲があっても、同じものに決まる
    assert match_song(text, songs) == SongMatch("Kakuu ソング!", True, songs[0])


def test_short_title_matches_when_same():
    songs = musics("空", "海")
    assert match_song("海", songs) == SongMatch("海", True, songs[1])


def test_different_titles_with_the_same_form():
    assert match_song("kakuuの歌", musics("KAKUUの歌", "Kakuu の歌")) is None


@pytest.mark.parametrize("text", [
    "そらとぶ架空のくじう",  # 置き換え
    "そらとぶ架空のくじ",  # 抜け
    "そらとぶ架空のくじらー",  # 余分
    "そうとぶ架空のくじう",  # 10 字のうち 2 字。近さはちょうど 0.8
])
def test_small_misreading_of_a_long_title(text):
    songs = musics("まったく別のタイトル", "そらとぶ架空のくじら")
    assert match_song(text, songs) == SongMatch("そらとぶ架空のくじら", False, songs[1])


def test_lead_of_exactly_the_minimum_is_enough():
    base = "あいうえおかきくけこさしすせそたちつてと"  # 20 字
    songs = musics(base, "XXXX" + base[4:])
    # 近さは 0.95 と 0.75。小数で引くと 0.2 に届かない
    assert match_song(base[:-1] + "Y", songs) == SongMatch(base, False, songs[0])


@pytest.mark.parametrize(("text", "titles"), [
    ("架空の歌", ["架空の曲"]),
    ("架空の歌", ["架空の歌曲"]),  # 片方だけが 5 字
    ("そらとぶ架空のくじら2", ["そらとぶ架空のくじら"]),
    ("そらとぶ架空のくじら", ["そらとぶ架空のくじら2"]),
    ("そらとぶ架空のくじら３", ["そらとぶ架空のくじら2"]),
    ("そらとぶ架空のくじう", ["そらとぶ架空のくじら", "そらとぶ架空のくじか"]),
    ("ABの歌曲葉", ["ＡＢの歌曲集", "ABの歌曲集"]),  # そろえると同じ曲名が 2 種類
    ("そうとふ架空のくじう", ["そらとぶ架空のくじら"]),  # 3 字違い
    ("まったく別のタイトル", ["そらとぶ架空のくじら"]),
    ("", ["そらとぶ架空のくじら"]),
    (" \u3000\n", ["そらとぶ架空のくじら"]),
    ("そらとぶ架空のくじら", []),
])
def test_not_decided(text, titles):
    assert match_song(text, musics(*titles)) is None


@pytest.mark.parametrize(("text", "exact"), [("そらとぶ架空のくじら", True), ("そらとぶ架空のくじう", False)])
def test_same_title_with_different_subtitles(text, exact):
    title = "そらとぶ架空のくじら"
    songs = [Music(1, "", title), Music(2, "", title, "別の副題")]
    assert match_song(text, songs) == SongMatch(title, exact, None)


@pytest.mark.parametrize("texts", [
    ["架歌集"],  # 4 字のうち 1 字が抜けた
    ["", "空", "架歌集"],  # 一番よく読めたもので決める
])
def test_missing_letters(texts):
    songs = musics("まったく別のタイトル", "架空歌集")
    assert match_partial(texts, songs, lambda title: True) == SongMatch("架空歌集", False, songs[1])


def test_missing_letters_and_marks():
    songs = musics("おどろくパンダのひみつ", "そらとぶ架空のくじら")
    assert match_partial(["おとろくハンタのひつ"], songs, lambda title: True) == SongMatch(songs[0].title, False, songs[0])


@pytest.mark.parametrize(("text", "title"), [
    ("効レの効プセル", "カレのカプセル"), ("架空のりズム", "架空のリズム"), ("架空のノ一ト", "架空のノート")])
def test_letters_that_ocr_always_misreads(text, title):
    songs = musics("まったく別のタイトル", title)
    assert match_partial([text], songs, lambda title: True) == SongMatch(title, False, songs[1])


def test_songs_with_the_same_title_and_missing_letters():
    songs = [Music(1, "", "架空歌集"), Music(2, "", "架空歌集", "別の副題")]
    assert match_partial(["架歌集"], songs, lambda title: True) == SongMatch("架空歌集", False, None)


@pytest.mark.parametrize(("text", "titles"), [
    ("架歌集", ["架空歌集", "架海歌集"]),  # 抜けた字だけが違う
    ("空歌", ["架空歌"]),  # 2 字しか合わない
    ("架歌集", ["架空の歌の全集"]),  # 抜けが多い
    ("架歌集2", ["架空歌集"]),
    ("架歌集", ["架空歌集2"]),
    ("カタの歌集", ["ガタの歌集", "カダの歌集"]),  # 濁点を除くと同じ
    ("！？", ["架空歌集"]),
    ("", ["架空歌集"]),
    ("架歌集", []),
])
def test_not_decided_from_missing_letters(text, titles):
    assert match_partial([text], musics(*titles), lambda title: True) is None


@pytest.mark.parametrize(("other", "near"), [
    ("架空の箱", True),  # 置き換え
    ("架空の横笛", True),  # 追加
    ("空の笛", True),  # 欠け
    ("架空の笛！", True),
    ("架 空の笛", True),  # そろえると同じ
    ("架空の太鼓", False),
    ("笛の架空", False),
    ("架空の大きな笛", False),
])
def test_titles_one_letter_apart(other, near):
    assert is_one_letter_apart("架空の笛", other) is near
    assert is_one_letter_apart(other, "架空の笛") is near


def test_only_titles_of_the_right_width_are_compared():
    songs = musics("架空歌集", "架空の歌集")
    assert match_partial(["架歌集"], songs, lambda title: True) is None
    assert match_partial(["架歌集"], songs, lambda title: title == "架空歌集") == SongMatch("架空歌集", False, songs[0])
