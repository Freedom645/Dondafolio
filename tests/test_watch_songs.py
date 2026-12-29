"""watch --record --songs をコマンドの入口から、偽の画面・偽の OCR・合成画像で確かめる。曲名は架空のもの。"""
import csv
import json
import sys

import numpy as np
import pytest

from donderfolio.adapters.cli import main
from donderfolio.adapters.samples import read_image
from donderfolio.adapters.settings import WatchSettings
from donderfolio.adapters.store import Store
from donderfolio.adapters.vision.result_reader import TemplateResultReader
from donderfolio.adapters.vision.templates import save_templates
from donderfolio.adapters.watch import watch
from donderfolio.infra.ocr import JapaneseOcr
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_cli import KINDS
from tests.test_ocr import FakeApi
from tests.test_watch import TITLE, FakeDesktop
from tests.test_watch_record import FULL, Recording

DRUM, FLUTE = "架空の太鼓", "架空の笛"
SONGS = f"title\tsubtitle\tcourse\tstar\n{FLUTE}\t\t3\t7\n{DRUM}\t架空の副題\t2\t5\n{DRUM}\t架空の副題\t3\t8\n"
OCR_MODULE = "donderfolio.infra.ocr"
MUSIC_KEYS = ("uid", "id", "title", "subtitle", "star")


class FakeOcr:
    """どの画像も answer と読む。"""

    def __init__(self, answer=DRUM):
        self.answer = answer
        self.count = 0

    def read(self, image):
        self.count += 1
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


class SongRecording(Recording):
    def __init__(self, folder, images, songs, ocr, *options):
        super().__init__(folder, images, "--songs", songs, *options)
        self.ocr = ocr

    def run(self):
        self.code = main(self.arguments, FakeDesktop(self.source), self._wait, self._clock, lambda: self.ocr)
        return self

    def written(self):
        return json.loads((self.folder / "result.json").read_text(encoding="utf-8"))

    def rows(self):
        with open(self.folder / "plays.tsv", encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file, delimiter="\t"))

    def songs(self):
        return self.query("SELECT uid, title, star FROM play ORDER BY id")


@pytest.fixture(scope="module")
def templates(tmp_path_factory):
    learned = {}
    for kind in KINDS:
        TemplateResultReader(learned).learn(result_screen(kind, cleared=kind.crown != 0), kind)
    path = tmp_path_factory.mktemp("templates") / "templates.npz"
    save_templates(path, learned)
    return path


@pytest.fixture(scope="module")
def result():
    return result_screen(FULL, balloon="normal", title="Drum gji")


@pytest.fixture(scope="module")
def play(result):
    return [*[playing_screen()] * 2, *[result] * 4, *[song_list_screen()] * 2]


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


@pytest.fixture
def songs(tmp_path):
    path = tmp_path / "songs.tsv"
    path.write_text(SONGS, encoding="utf-8")
    return path


def spoken(capsys):
    """標準出力のうち結果の行と、標準エラー。"""
    printed = capsys.readouterr()
    return [line for line in printed.out.splitlines() if "スコアの種類" in line], printed.err


def test_the_song_is_recorded_everywhere_and_the_uid_only_in_sqlite(out, songs, templates, play, capsys):
    run = SongRecording(out, play, songs, FakeOcr(), "--templates", templates).run()
    assert run.code == 0
    written = run.written()
    assert written["uid"] is None
    assert list(written["music"].items()) == list(zip(MUSIC_KEYS, (None, None, DRUM, "架空の副題", 8), strict=True))
    [row] = run.rows()
    assert (row["title"], row["uid"]) == (DRUM, "")
    assert run.songs() == [(2, DRUM, 8)]
    assert run.query("SELECT uid, title FROM music ORDER BY uid") == [(1, FLUTE), (2, DRUM)]
    assert list(run.answers().values()) == [FULL]
    [line], err = spoken(capsys)
    assert line.startswith(f"{written['stamp']}  曲名 {DRUM}  副題 架空の副題  スコア 876540  ")
    assert err == ""


def test_the_second_play_does_not_use_ocr_even_after_a_restart(out, songs, templates, play):
    ocr = FakeOcr()
    run = SongRecording(out, [*play, *play], songs, ocr, "--templates", templates).run()
    assert ocr.count == 4  # 1 回目に、整え方の違う 4 枚
    assert run.songs() == [(2, DRUM, 8)] * 2

    unused = FakeOcr()
    run = SongRecording(out, play, songs, unused, "--templates", templates).run()
    assert unused.count == 0
    assert run.songs() == [(2, DRUM, 8)] * 3
    assert [row["title"] for row in run.rows()] == [DRUM] * 3


def test_songs_with_the_same_title_leave_only_the_title(out, songs, templates, play):
    songs.write_text(SONGS + f"{DRUM}\t別の副題\t3\t9\n", encoding="utf-8")
    run = SongRecording(out, play, songs, FakeOcr(), "--templates", templates).run()
    assert run.written()["uid"] is None
    assert run.written()["music"] == dict.fromkeys(MUSIC_KEYS) | {"title": DRUM}
    assert run.rows()[0]["title"] == DRUM
    assert run.songs() == [(None, DRUM, None)]


@pytest.mark.parametrize("answer", ["リストに無い曲のタイトル", OSError("わざと"), RuntimeError("わざと")])
def test_only_the_title_is_empty_when_the_song_is_unknown(out, songs, templates, play, result, capsys, answer):
    run = SongRecording(out, [*play, *play], songs, FakeOcr(answer), "--templates", templates).run()
    assert run.code == 0
    assert list(run.answers().values()) == [FULL] * 2
    assert run.written()["music"] == dict.fromkeys(MUSIC_KEYS)
    assert [row["title"] for row in run.rows()] == ["", ""]
    assert run.songs() == [(None, None, None)] * 2
    assert run.shots() == list(run.answers())
    assert np.array_equal(read_image(out / "shots" / f"{run.shots()[0]}.png"), result)
    lines, err = spoken(capsys)
    assert len(lines) == 2 and all("  曲名 不明  スコア 876540" in line for line in lines)
    reason = answer if isinstance(answer, str) else "わざと"
    assert len(err.splitlines()) == 2
    if isinstance(answer, str):  # OCR の認識結果は、画面には出さずログファイルにだけ残す
        assert all("楽曲名不明" in line and reason not in line for line in err.splitlines())
        [log] = (out / "logs").iterdir()
        lines = log.read_text(encoding="utf-8").splitlines()
        assert len([line for line in lines if "OCR の認識結果" in line and reason in line]) == 2
    else:
        assert all(reason in line for line in err.splitlines())


def test_interrupt_while_reading_the_title_keeps_the_other_values(out, songs, templates, play):
    run = SongRecording(out, play, songs, FakeOcr(KeyboardInterrupt()), "--templates", templates).run()
    assert run.code == 0 and run.state() == "待機"
    assert list(run.answers().values()) == [FULL]
    assert run.shots() == list(run.answers())
    assert run.songs() == [(None, None, None)]
    assert run.sessions() == ["done"]


def test_songs_work_without_templates(out, songs, play, capsys):
    songs.write_text(SONGS + "\t\t\t\n\t\t\t\n", encoding="utf-8")
    run = SongRecording(out, play, songs, FakeOcr()).run()
    music = run.written()["music"]
    assert (music["title"], music["subtitle"], music["star"]) == (DRUM, "架空の副題", None)  # 難易度が読めない
    assert run.songs() == [(2, DRUM, None)]
    _, err = spoken(capsys)
    assert len([line for line in err.splitlines() if "title が空" in line and "2 行" in line]) == 1


def test_empty_subtitle_and_unknown_star_are_null(out, songs, templates, play):
    songs.write_text(f"title\n{DRUM}\n", encoding="utf-8")
    run = SongRecording(out, play, songs, FakeOcr(), "--templates", templates).run()
    assert run.written()["music"] == dict.fromkeys(MUSIC_KEYS) | {"title": DRUM}
    assert run.songs() == [(1, DRUM, None)]


def refused(capsys, out, *options, open_ocr=FakeOcr):
    desktop = FakeDesktop()
    code = main(["watch", str(out), "--window", TITLE, *map(str, options)], desktop, open_ocr=open_ocr)
    printed = capsys.readouterr()
    assert code == 2 and printed.out == "" and len(printed.err.splitlines()) == 1
    return printed.err


def test_songs_need_record(out, songs, capsys):
    assert "--record" in refused(capsys, out, "--songs", songs)
    assert not out.exists()


def test_unusable_song_lists_are_refused(tmp_path, out, songs, capsys):
    assert "楽曲リストを読み込めません" in refused(capsys, out, "--record", "--songs", tmp_path / "missing.tsv")
    songs.write_text(f"title\tcourse\tstar\n{DRUM}\t3\t99\n", encoding="utf-8")
    assert "songs.tsv 2 行目: 列 star" in refused(capsys, out, "--record", "--songs", songs)
    assert not out.exists()


def test_missing_japanese_ocr_is_refused(out, songs, capsys):
    err = refused(capsys, out, "--record", "--songs", songs, open_ocr=lambda: JapaneseOcr(FakeApi(languages=("en",))))
    assert "日本語の OCR が Windows にインストールされていません" in err
    assert not out.exists()


def test_songs_that_cannot_be_registered_are_refused(out, songs, capsys, monkeypatch):
    def fail(*args):
        raise OSError("わざと")

    monkeypatch.setattr(Store, "register_songs", fail)
    assert "登録できません" in refused(capsys, out, "--record", "--songs", songs)


def test_the_ocr_module_is_loaded_only_with_songs(out, songs, play, monkeypatch):
    monkeypatch.delitem(sys.modules, OCR_MODULE, raising=False)
    assert Recording(out, play).run().code == 0
    assert OCR_MODULE not in sys.modules


def test_the_default_ocr_is_the_one_in_infra(out, songs, play, monkeypatch):
    monkeypatch.setattr(sys.modules[OCR_MODULE], "JapaneseOcr", FakeOcr)
    run = Recording(out, play, "--songs", songs).run()
    assert run.query("SELECT title FROM play") == [(DRUM,)]


def watched(out, images, songs, ocr, **options):
    """コマンドを通さずに、記録する監視を最後の画像まで動かす。動かしたものと、知らせたログを返す。"""
    logs, missing = [], []

    class Output:
        state_changed = play_started = result_recorded = staticmethod(lambda value: None)
        ocr_missing = staticmethod(lambda: missing.append(True))
        log = staticmethod(logs.append)

    run = Recording(out, images)
    settings = WatchSettings(out, TITLE, record=True, songs=songs, **options)
    with pytest.raises(KeyboardInterrupt):
        watch(settings, FakeDesktop(run.source), run._wait, run._clock, Output, ocr)
    assert len(missing) == (not options.get("ocr_required", True))  # OCR が無いことは 1 回だけ届く
    return run, logs


def test_images_are_not_kept_when_not_wanted(out, songs, play):
    run, logs = watched(out, play, songs, lambda: FakeOcr("リストに無い曲"), save_images=False)
    assert not (out / "shots").exists()
    assert run.query("SELECT score_type, shot FROM play") == [(FULL.score_type, None)]
    assert (out / "result.json").exists() and (out / "plays.tsv").exists()
    [unknown] = [line for line in logs if "楽曲名不明" in line]
    assert "teach-title" not in unknown  # 画像が無いと学習できない


def test_taught_titles_are_decided_without_ocr(out, songs, play):
    watched(out, play, songs, FakeOcr)

    def missing():
        raise OSError("わざと")

    run, logs = watched(out, [*play, *play], songs, missing, ocr_required=False)
    assert run.query("SELECT title FROM play") == [(DRUM,)] * 3
    assert len([line for line in logs if "楽曲名を認識できません" in line and "わざと" in line]) == 1


def test_unknown_titles_are_empty_without_ocr(out, songs, play):
    def missing():
        raise OSError("わざと")

    run, logs = watched(out, play, songs, missing, ocr_required=False)
    assert run.query("SELECT title FROM play") == [(None,)]
    assert any("日本語の OCR が使用できません" in line for line in logs)
