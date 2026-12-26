"""teach-title をコマンドの入口から、合成画像で確かめる。曲名は架空のもの。"""
import sqlite3
import threading
from contextlib import closing

import cv2
import numpy as np
import pytest

from dondafolio.adapters import cli
from dondafolio.adapters.cli import main
from dondafolio.adapters.recorder import DATABASE, save_shot
from dondafolio.adapters.store import Store
from dondafolio.adapters.vision.title import extract_title
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_store import eligible
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FLUTE, SONGS, FakeOcr, SongRecording, spoken, templates  # noqa: F401

STAMP = "20260102-030405"


@pytest.fixture(scope="module")
def result():
    return result_screen(FULL, balloon="normal", title="Drum gji")


@pytest.fixture(scope="module")
def play(result):
    return [*[playing_screen()] * 2, *[result] * 4, *[song_list_screen()] * 2]


class Teaching:
    def __init__(self, folder, capsys):
        self.out = folder / "out"
        self.songs = folder / "songs.tsv"
        self.songs.write_text(SONGS, encoding="utf-8")
        self.capsys = capsys

    def run(self, title=DRUM, stamp=STAMP, *options):
        """(終了コード, 標準出力, 標準エラー)"""
        code = main(["teach-title", str(self.out), stamp, title, "--songs", str(self.songs), *options])
        printed = self.capsys.readouterr()
        return code, printed.out, printed.err

    def refused(self, *arguments):
        """断られ、どのファイルも変わらず、増えないことを確かめる。"""
        before = self.files()
        code, out, err = self.run(*arguments)
        assert (code, out) == (2, "") and err
        assert self.files() == before
        return err

    def files(self):
        return {path: path.read_bytes() if path.is_file() else None for path in self.out.parent.rglob("*")}

    def shot(self, image):
        (self.out / "shots").mkdir(parents=True, exist_ok=True)
        save_shot(self.out / "shots" / f"{STAMP}.png", image)

    def titles(self):
        with closing(sqlite3.connect(self.out / DATABASE)) as db:
            return [title for (title,) in db.execute("SELECT title FROM title_image ORDER BY id")]


@pytest.fixture
def empty(tmp_path, capsys):
    """出力先がまだ無い。"""
    return Teaching(tmp_path, capsys)


@pytest.fixture
def teaching(empty, result):
    empty.shot(result)
    Store(empty.out / DATABASE).close()
    return empty


def test_a_taught_title_is_used_from_the_next_play(empty, templates, play):  # noqa: F811
    def watch():
        return SongRecording(empty.out, play, empty.songs, FakeOcr(""), "--templates", templates).run()

    run = watch()
    [line], err = spoken(empty.capsys)
    [reason] = err.splitlines()
    assert "曲名 読めない" in line and "teach-title" in reason and "docs/watch.md" in reason
    names = ("plays.tsv", "result.json", "playing.json", "state.txt")
    tables = ("music", "best", "play", "play_session", "best_import")

    def records():
        return [(empty.out / name).read_bytes() for name in names], [run.query(f"SELECT * FROM {t}") for t in tables]

    before = records()
    code, out, err = empty.run(DRUM, run.shots()[0])
    assert (code, err) == (0, "") and DRUM in out and "次のプレイから" in out
    assert records() == before

    # 偽の時計は毎回同じ時刻から始まるので、画像の名前がぶつからないようにする
    (empty.out / "shots" / f"{run.shots()[0]}.png").unlink()
    run = watch()
    assert run.songs() == [(None, None, None), (2, DRUM, 8)]
    assert run.written()["music"]["title"] == DRUM and run.written()["new_best"] is True
    assert run.query("SELECT uid, score FROM best") == [(2, FULL.score)]
    assert [row["title"] for row in run.rows()] == ["", DRUM]


def test_teaching_while_watching_works_without_a_restart(empty, templates, play):  # noqa: F811
    codes = []

    class Watching(SongRecording):
        def _wait(self, seconds):
            super()._wait(seconds)
            if len(self.states) == len(play):
                codes.append(empty.run(DRUM, self.shots()[0])[0])

    run = Watching(empty.out, [*play, *play], empty.songs, FakeOcr(""), "--templates", templates).run()
    assert run.code == 0 and codes == [0]
    assert run.songs() == [(None, None, None), (2, DRUM, 8)]
    assert run.query("SELECT new_best FROM play ORDER BY id") == [(None,), (1,)]
    assert run.sessions() == ["done"] * 2


def test_teaching_and_recording_at_the_same_time(teaching, result):
    failures = []

    def record():
        try:
            for _ in range(30):
                store.record(eligible(uid=2))
        except Exception as error:
            failures.append(error)

    with closing(Store(teaching.out / DATABASE)) as store:
        thread = threading.Thread(target=record)
        thread.start()
        codes = [teaching.run(title, STAMP, "--overwrite")[0] for title in (DRUM, FLUTE) * 5]
        thread.join()
        assert failures == [] and codes == [0] * 10
        assert store.counts()[2] == 30
        assert store.find_title(extract_title(result)) == FLUTE
        assert store.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_the_same_title_changes_nothing(teaching):
    assert teaching.run()[0] == 0
    before = teaching.files()
    for options in ((), ("--overwrite",)):
        code, out, err = teaching.run(DRUM, STAMP, *options)
        assert (code, err) == (0, "") and "もう覚えている" in out and DRUM in out
        assert teaching.files() == before


def test_another_title_is_replaced_only_with_overwrite(teaching):
    assert teaching.run(FLUTE)[0] == 0
    err = teaching.refused()
    assert FLUTE in err and "--overwrite" in err
    assert teaching.run(DRUM, STAMP, "--overwrite")[0] == 0
    assert teaching.titles() == [DRUM]


def test_overwrite_leaves_one_title_and_other_images(teaching, result):
    mask = extract_title(result)
    other = extract_title(result_screen(FULL, balloon="normal", title="Flute"))
    with closing(Store(teaching.out / DATABASE)) as store:
        for title, shape in ((DRUM, mask), (FLUTE, mask), (FLUTE, other)):
            store.remember_title(title, shape)
    assert FLUTE in teaching.refused()  # 2 つの曲名で覚えていると、どちらにも決まらない
    assert teaching.run(DRUM, STAMP, "--overwrite")[0] == 0
    assert teaching.titles() == [DRUM, FLUTE]
    with closing(Store(teaching.out / DATABASE)) as store:
        assert (store.find_title(mask), store.find_title(other)) == (DRUM, FLUTE)


@pytest.mark.parametrize("title", ["Kakuu Song", "ｋａｋｕｕ\u3000ｓｏｎｇ", "KAKUUSONG"])
def test_differences_in_writing_are_allowed(teaching, title):
    teaching.songs.write_text("title\tsubtitle\nKakuu Song\t\nKakuu Song\t別の副題\n", encoding="utf-8")
    assert teaching.run(title)[0] == 0
    assert teaching.titles() == ["Kakuu Song"]


def test_titles_that_differ_only_in_writing_are_shown(teaching):
    teaching.songs.write_text("title\nKakuu\nＫＡＫＵＵ\n", encoding="utf-8")
    err = teaching.refused("kakuu")
    assert "  Kakuu\n" in err and "  ＫＡＫＵＵ\n" in err
    assert teaching.run("ＫＡＫＵＵ")[0] == 0
    assert teaching.titles() == ["ＫＡＫＵＵ"]


@pytest.mark.parametrize("title", ["リストに無い曲", DRUM + "だ", DRUM[:-1], "", " "])
def test_titles_not_in_the_list_are_refused(teaching, title):
    assert "曲リストに無い" in teaching.refused(title)


@pytest.mark.parametrize("stamp", [
    "", ".", "..", f"../{STAMP}", f"..\\{STAMP}", f"x/{STAMP}", f"/{STAMP}", f"C:{STAMP}", f"{STAMP}.png",
    f"{STAMP}\n", f"{STAMP}\0", "２０２６０１０２-030405"])
def test_stamps_cannot_point_outside_shots(teaching, result, stamp):
    save_shot(teaching.out / f"{STAMP}.png", result)
    assert "stamp" in teaching.refused(DRUM, stamp)


def test_a_missing_image(teaching):
    assert "画像を読めない" in teaching.refused(DRUM, "20260102-030406")


def test_nothing_is_made_without_an_output_folder(empty):
    assert "画像を読めない" in empty.refused()
    assert not empty.out.exists()


def test_unusable_images(teaching):
    path = teaching.out / "shots" / f"{STAMP}.png"
    for data in (b"", b"PNG", cv2.imencode(".png", np.zeros((100, 100, 3), np.uint8))[1].tobytes()):
        path.write_bytes(data)
        assert "画像を使えない" in teaching.refused()
    path.unlink()
    teaching.shot(np.zeros((1080, 1920, 3), np.uint8))
    assert "字が見つからない" in teaching.refused()


def test_a_missing_database(empty, result):
    empty.shot(result)
    assert "ファイルが無い" in empty.refused()


def test_unusable_databases(teaching):
    path = teaching.out / DATABASE
    whole = path.read_bytes()
    for data in (b"", b"not sqlite" * 500, whole[: len(whole) // 2]):
        path.write_bytes(data)
        assert "SQLite に覚えられない" in teaching.refused()


def test_the_song_list_is_checked_and_the_bundled_one_is_the_default(teaching, monkeypatch):
    argv = ["teach-title", str(teaching.out), STAMP, DRUM]
    assert main(argv) == 2  # 架空の曲なので無い
    monkeypatch.setattr(cli, "BUNDLED_SONGS", teaching.songs)
    assert main(argv) == 0
    teaching.capsys.readouterr()
    teaching.songs.unlink()
    assert "曲リストを読めない" in teaching.refused()
