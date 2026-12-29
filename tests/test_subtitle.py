"""同じ曲名の曲を、プレイ開始画面の副題で見分ける。合成した画像で確かめる。曲名と副題は架空のもの。"""
import json

import numpy as np
import pytest

from donderfolio.adapters.vision.intro import IntroTitleCutter
from donderfolio.application.ports import OcrInput
from donderfolio.application.song_identifying import IdentifiedSong, SubtitleIdentifier
from donderfolio.domain.records import Music
from donderfolio.domain.song_match import match_subtitle
from tests.synthetic import intro_screen, playing_screen, result_screen, song_list_screen
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FakeOcr, SongRecording, out, templates  # noqa: F401

PLAIN = Music(1, "", DRUM)
ARTIST = Music(2, "", DRUM, "架空の楽団 みなもと")
SERIES = Music(3, "", DRUM, "「架空の物語」より")
OTHER = Music(4, "", "架空の笛")
MUSICS = [PLAIN, ARTIST, SERIES, OTHER]
NAME = "Drum gji"


@pytest.mark.parametrize(("texts", "found"), [
    (["架 空 の 楽 団 み な も と"], ARTIST),
    (["", "「 架 空 の 物 詰 」 よ"], SERIES),  # 読み違いと抜け
    (["まったく違う字"], None), (["架空の"], None), ([""], None), ([], None),
])
def test_matching(texts, found):
    assert match_subtitle(texts, [PLAIN, ARTIST, SERIES]) == found


def test_similar_subtitles_are_not_guessed():
    twins = [Music(1, "", DRUM, "「架空の物語」より"), Music(2, "", DRUM, "「架空の物語 2」より")]
    assert match_subtitle(["「架空の物語」より"], twins) is None


def test_subtitles_are_cut_from_the_intro():
    cutter = IntroTitleCutter()
    assert cutter.cut_subtitle(intro_screen(NAME)) == []
    for subtitle in ("a", "Kakuu band", "Kakuu no monogatari feat. dareka to dareka"):
        sources = cutter.cut_subtitle(intro_screen(NAME, subtitle=subtitle))
        assert len(sources) == 4
        assert sources[0].image.shape[1] > len(subtitle) * 8
        assert sources[0].image.min() < 60 and (sources[0].image[0] == 255).all()  # 白い地に黒い字


def test_an_unclear_intro_does_not_mean_no_subtitle():
    cutter = IntroTitleCutter()
    assert cutter.cut_subtitle(song_list_screen()) is None
    assert cutter.cut_subtitle(intro_screen(NAME, hint=False)) is None
    faint = intro_screen(NAME)
    faint[520:524, 950:970] = 40  # 縁の無い暗いもの
    assert cutter.cut_subtitle(faint) is None


class Cutter:
    def __init__(self, count):
        self.count = count

    def cut_subtitle(self, image):
        return None if self.count is None else [OcrInput(image, lambda text: text or None)] * self.count


@pytest.mark.parametrize(("count", "answer", "music"), [
    (4, "架空の楽団みなもと", ARTIST), (4, "■", None), (0, "", PLAIN), (None, "", None), (4, OSError("わざと"), None)])
def test_only_a_sure_song_is_chosen(count, answer, music):
    logs = []
    identifier = SubtitleIdentifier(Cutter(count), FakeOcr(answer), MUSICS, logs.append)
    song = IdentifiedSong(DRUM, None)
    assert identifier.complete(np.zeros((1, 1, 3), np.uint8), song) == IdentifiedSong(DRUM, music)
    assert len(logs) == 1


@pytest.mark.parametrize("song", [IdentifiedSong("架空の笛", OTHER), IdentifiedSong(DRUM, SERIES)])
def test_decided_songs_are_not_read_again(song):
    ocr = FakeOcr()
    assert SubtitleIdentifier(Cutter(4), ocr, MUSICS, print).complete(None, song) is song
    assert ocr.count == 0


def test_no_subtitle_is_not_enough_when_every_song_has_one():
    song = IdentifiedSong(DRUM, None)
    assert SubtitleIdentifier(Cutter(0), FakeOcr(), [ARTIST, SERIES], lambda text: None).complete(None, song) == song


class Reads(FakeOcr):
    """曲名は 4 枚に描いて渡されるので、初めの 4 枚は曲名、次の 4 枚は副題と読む。"""

    def __init__(self, title, subtitle):
        super().__init__()
        self.title, self.subtitle = title, subtitle

    def read(self, image):
        super().read(image)
        return self.subtitle if 4 < self.count <= 8 else self.title


@pytest.fixture
def twins(tmp_path):
    path = tmp_path / "songs.tsv"
    path.write_text("title\tsubtitle\tcourse\tstar\n" + "".join(
        f"{DRUM}\t{music.subtitle}\t3\t{star}\n" for music, star in ((PLAIN, 6), (ARTIST, 7), (SERIES, 8))),
        encoding="utf-8")
    return path


def play(subtitle, start=True):
    intro = [intro_screen(NAME, subtitle=subtitle)] * 10 if start else []
    return [song_list_screen(), song_list_screen(), *intro, *[playing_screen()] * 2,
            *[result_screen(FULL, balloon="normal", title=NAME)] * 4, *[song_list_screen()] * 2]


@pytest.mark.parametrize(("drawn", "read", "subtitle", "star"), [
    ("Kakuu band", ARTIST.subtitle, ARTIST.subtitle, 7), ("", "", None, 6)])
def test_the_best_belongs_to_the_song_that_was_played(out, twins, templates, capsys, drawn, read, subtitle, star):  # noqa: F811
    run = SongRecording(out, play(drawn), twins, Reads(DRUM, read), "--templates", templates).run()
    written = run.written()
    assert (written["music"]["title"], written["music"]["subtitle"], written["music"]["star"]) == (DRUM, subtitle, star)
    assert written["new_best"] is True
    assert run.query("SELECT m.subtitle FROM best JOIN music m USING (uid)") == [(subtitle or "",)]
    [line] = [line for line in capsys.readouterr().out.splitlines() if "スコア " in line]
    assert (f"  曲名 {DRUM}  副題 {subtitle}  " in line) if subtitle else ("副題" not in line)
    playing = json.loads((out / "playing.json").read_text(encoding="utf-8"))
    assert playing["music"]["subtitle"] == subtitle


@pytest.mark.parametrize(("drawn", "start"), [("Kakuu band", True), ("", False)])
def test_an_unknown_song_keeps_only_its_title(out, twins, templates, drawn, start):  # noqa: F811
    """副題を読めないか、プレイ開始画面を見ていない。"""
    run = SongRecording(out, play(drawn, start), twins, FakeOcr(), "--templates", templates).run()
    assert run.written()["music"]["title"] == DRUM and run.written()["music"]["subtitle"] is None
    assert run.query("SELECT * FROM best") == []


def test_a_title_read_only_from_the_result_still_uses_the_subtitle(out, twins, templates):  # noqa: F811
    class Late(FakeOcr):
        """プレイ開始画面の曲名は 2 回とも読めない。リザルトの曲名の後に、残しておいた画面の副題を読む。"""

        def read(self, image):
            super().read(image)
            return "■" if self.count <= 8 else DRUM if self.count <= 12 else ARTIST.subtitle

    run = SongRecording(out, play("Kakuu band"), twins, Late(), "--templates", templates).run()
    assert run.written()["music"]["subtitle"] == ARTIST.subtitle


def test_an_unreadable_result_is_not_called_unknown_when_the_intro_was_read(out, twins, templates, capsys):  # noqa: F811
    """記録には曲名が入るので、認識に失敗したようには見せない。調べるときのために、ログのファイルには残す。"""
    class Intro(Reads):
        def read(self, image):
            return super().read(image) if self.count < 8 else "■"

    images = [*play("Kakuu band")[:-6], *[result_screen(FULL, balloon="normal", title="OTHER")] * 4, song_list_screen()]
    run = SongRecording(out, images, twins, Intro(DRUM, ARTIST.subtitle), "--templates", templates).run()
    assert run.written()["music"]["subtitle"] == ARTIST.subtitle
    err = capsys.readouterr().err
    assert "楽曲名不明" not in err and "teach-title" not in err
    assert f"プレイ開始画面の楽曲名を使用: {DRUM}" in err
    [log] = (out / "logs").iterdir()
    text = log.read_text(encoding="utf-8")
    assert "この画面からは曲名を読めず: 楽曲リストから特定失敗" in text and "楽曲名不明" not in text
