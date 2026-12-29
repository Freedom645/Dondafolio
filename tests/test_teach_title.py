"""teach-title をコマンドの入口から、合成画像で確かめる。曲名は架空のもの。"""
import sqlite3
from contextlib import closing

import cv2
import numpy as np
import pytest

from donderfolio.adapters.cli import main
from donderfolio.adapters.recorder import save_shot
from donderfolio.adapters.store import Store
from donderfolio.adapters.vision.title import extract_title
from donderfolio.domain.records import Music
from donderfolio.domain.song_match import same_titles
from tests.synthetic import draw_title, playing_screen, result_screen, song_list_screen
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FLUTE, SONGS, FakeOcr, SongRecording, spoken, templates  # noqa: F401

STAMP, OTHER_STAMP = "20260102-030405", "20260102-030406"
LATIN = "Kakuu Song 2"
UNREADABLE = "■"
KEPT = ("play", "best", "music", "play_session")


def screen(text=None):
    image = np.zeros((1080, 1920, 3), np.uint8)
    if text:
        draw_title(image, text)
    return image


def png(image):
    return cv2.imencode(".png", image)[1].tobytes()


@pytest.fixture
def songs(tmp_path):
    path = tmp_path / "songs.tsv"
    path.write_text(SONGS + f"{LATIN}\t\t\t\n", encoding="utf-8")
    return path


@pytest.fixture
def out(tmp_path):
    """画像 1 枚と、空のデータベースがある保存先。"""
    folder = tmp_path / "out"
    (folder / "shots").mkdir(parents=True)
    save_shot(folder / "shots" / f"{STAMP}.png", screen("Drum gji"))
    Store(folder / "donderfolio.sqlite3").close()
    return folder


@pytest.fixture(scope="module")
def play():
    result = result_screen(FULL, balloon="normal", title="Drum gji")
    return [*[playing_screen()] * 2, *[result] * 4, *[song_list_screen()] * 2]


def teach(out, songs, title=DRUM, stamp=STAMP, *options):
    return main(["teach-title", str(out), stamp, title, "--songs", str(songs), *options])


def rows(out, table="title_image"):
    with closing(sqlite3.connect(out / "donderfolio.sqlite3")) as db:
        return db.execute(f"SELECT * FROM {table}").fetchall()


def titles(out):
    return [row[1] for row in rows(out)]


def contents(folder):
    return {path.relative_to(folder): path.read_bytes() if path.is_file() else None for path in folder.rglob("*")}


def refused(capsys, out, songs, *args):
    """終了コード 2 で、周りのファイルが何も変わらず増えないことを確かめ、標準エラーを返す。"""
    before = contents(out.parent)
    assert teach(out, songs, *args) == 2
    assert contents(out.parent) == before
    printed = capsys.readouterr()
    assert printed.out == "" and printed.err
    return printed.err


def test_a_taught_title_is_used_while_ocr_still_cannot_read_it(tmp_path, songs, templates, play, capsys):  # noqa: F811
    out = tmp_path / "out"
    run = SongRecording(out, play, songs, FakeOcr(UNREADABLE), "--templates", templates).run()
    assert [row["title"] for row in run.rows()] == [""]
    _, err = spoken(capsys)
    assert len(err.splitlines()) == 1
    assert f'teach-title "{out}" <stamp> "<曲名>" --songs "{songs}"' in err

    plays, tables = (out / "plays.tsv").read_bytes(), [rows(out, table) for table in KEPT]
    assert teach(out, songs, DRUM, run.shots()[0]) == 0
    assert "過去の記録は変わりません" in capsys.readouterr().out
    assert (out / "plays.tsv").read_bytes() == plays
    assert [rows(out, table) for table in KEPT] == tables

    ocr = FakeOcr(UNREADABLE)
    # 偽の時計は毎回同じ時刻から始まるので、1 回目と stamp が重ならないよう 1 枚ずらす
    run = SongRecording(out, [song_list_screen(), *play], songs, ocr, "--templates", templates).run()
    assert ocr.count == 0
    assert run.songs() == [(None, None, None), (2, DRUM, 8)]
    assert [(row["title"], row["new_best"]) for row in run.rows()] == [("", ""), (DRUM, "1")]
    assert run.query("SELECT uid, score FROM best") == [(2, FULL.score)]


def test_teaching_while_watching_works_without_a_restart(tmp_path, songs, templates, play):  # noqa: F811
    out = tmp_path / "out"
    codes = []

    class Teaching(SongRecording):
        def _wait(self, seconds):
            if len(self.states) == len(play) - 1:  # 1 回目のプレイの後
                codes.append(teach(out, songs, DRUM, self.shots()[0]))
            super()._wait(seconds)

    ocr = FakeOcr(UNREADABLE)
    run = Teaching(out, [*play, *play], songs, ocr, "--templates", templates).run()
    assert run.code == 0 and codes == [0]
    assert ocr.count == 4  # 1 回目だけ
    assert run.songs() == [(None, None, None), (2, DRUM, 8)]
    assert [row["title"] for row in run.rows()] == ["", DRUM]
    assert run.sessions() == ["done", "done"]
    assert run.query("PRAGMA integrity_check") == [("ok",)]


def test_the_title_is_stored_as_written_in_the_list(out, songs, capsys):
    assert teach(out, songs, "ｋａｋｕｕ\u3000SONG２") == 0
    assert titles(out) == [LATIN]
    assert LATIN in capsys.readouterr().out


@pytest.mark.parametrize("title", ["架空の太皷", "架空の太", "", " ", "Kakuu Song 3"])
def test_titles_not_in_the_list_are_refused(out, songs, capsys, title):
    assert "楽曲リストにない曲名です" in refused(capsys, out, songs, title)


def test_several_candidates_are_shown_and_one_can_be_chosen(out, songs, capsys):
    songs.write_text("title\nKAKUU\nkakuu\n", encoding="utf-8")
    err = refused(capsys, out, songs, "Kakuu")
    assert "「KAKUU」" in err and "「kakuu」" in err
    assert teach(out, songs, "kakuu") == 0
    assert titles(out) == ["kakuu"]


@pytest.mark.parametrize("stamp", [
    "", ".", "..", f"../shots/{STAMP}", f"..\\shots\\{STAMP}", f"./{STAMP}", f"/{STAMP}", f"C:{STAMP}",
    f"{STAMP}.png", f"{STAMP}\n", "２０２６０１０２-030405",
])
def test_stamps_of_another_form_are_refused(out, songs, capsys, stamp):
    assert "stamp の形式が正しくありません" in refused(capsys, out, songs, DRUM, stamp)


def test_unusable_images_are_refused(out, songs, capsys):
    assert "画像を読み込めません" in refused(capsys, out, songs, DRUM, OTHER_STAMP)
    for data, reason in [
        (b"", "空"), (b"broken", "開けません"), (png(screen()), "曲名を検出できません"),
        (png(np.zeros((50, 50, 3), np.uint8)), "使用できない画像です"),
    ]:
        (out / "shots" / f"{OTHER_STAMP}.png").write_bytes(data)
        assert reason in refused(capsys, out, songs, DRUM, OTHER_STAMP)


def test_unusable_song_lists_are_refused(out, songs, capsys):
    assert "楽曲リストを読み込めません" in refused(capsys, out, songs.with_name("missing.tsv"))


def test_missing_or_broken_databases_are_refused(out, songs, capsys):
    database = out / "donderfolio.sqlite3"
    for data in (b"", b"broken" * 1000, database.read_bytes()[:5000]):
        database.write_bytes(data)
        assert "donderfolio.sqlite3" in refused(capsys, out, songs)
    database.unlink()
    assert "ファイルがありません" in refused(capsys, out, songs)
    assert "画像を読み込めません" in refused(capsys, out.with_name("missing"), songs)


def test_a_database_without_the_table_is_not_changed(out, songs, capsys):
    with closing(sqlite3.connect(out / "donderfolio.sqlite3")) as db:
        db.execute("DROP TABLE title_image")
    assert "テーブルがありません" in refused(capsys, out, songs)


def test_another_title_is_replaced_only_with_overwrite(out, songs, capsys):
    save_shot(out / "shots" / f"{OTHER_STAMP}.png", screen("FLUTE"))
    assert teach(out, songs, LATIN, OTHER_STAMP) == 0  # 違う形なので、置き換えに巻き込まれない
    assert teach(out, songs, FLUTE) == 0
    capsys.readouterr()

    err = refused(capsys, out, songs, DRUM)
    assert f"「{FLUTE}」" in err and "--overwrite" in err

    assert teach(out, songs, DRUM, STAMP, "--overwrite") == 0
    assert f"「{FLUTE}」" in capsys.readouterr().out
    assert titles(out) == [LATIN, DRUM]
    with closing(Store(out / "donderfolio.sqlite3")) as store:
        assert store.find_title(extract_title(screen("Drum gji"))) == DRUM


@pytest.mark.parametrize("options", [(), ("--overwrite",)])
def test_the_same_title_changes_nothing(out, songs, capsys, options):
    assert teach(out, songs) == 0
    before = contents(out)
    capsys.readouterr()
    assert teach(out, songs, DRUM, STAMP, *options) == 0
    assert "この曲名は学習済み" in capsys.readouterr().out
    assert contents(out) == before


def test_overwrite_settles_an_ambiguous_image(out, songs, capsys):
    with closing(Store(out / "donderfolio.sqlite3")) as store:
        for title in (DRUM, FLUTE):
            store.remember_title(title, extract_title(screen("Drum gji")))
    assert f"「{FLUTE}」" in refused(capsys, out, songs, DRUM)
    assert teach(out, songs, DRUM, STAMP, "--overwrite") == 0
    assert titles(out) == [DRUM]


def test_the_bundled_list_is_the_default(out, capsys):
    assert main(["teach-title", str(out), STAMP, DRUM]) == 2
    assert "楽曲リストにない曲名です" in capsys.readouterr().err


def test_songs_with_the_same_title_are_one_candidate():
    musics = [Music(1, "", DRUM, "副題 1"), Music(2, "", DRUM, "副題 2"), Music(3, "", FLUTE)]
    assert same_titles("架空の 太鼓", musics) == [DRUM]
