"""import-scores をコマンドの入口から確かめる。曲名は架空のもの。"""
import sqlite3
from contextlib import closing

import pytest

from donderfolio.adapters import cli
from donderfolio.adapters.cli import main
from donderfolio.adapters.files import write_scores
from donderfolio.adapters.protocol import record_object
from donderfolio.adapters.recorder import DATABASE
from donderfolio.adapters.songs import load_songs
from donderfolio.adapters.store import Store
from donderfolio.domain.records import Best
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_store import eligible
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FLUTE, SONGS, FakeOcr, SongRecording, templates  # noqa: F401

HEADER = "title\tsubtitle\tcourse\tscore\tgood\tok\tbad\tcombo\trenda\tcrown\tscore_type"
DRUM_ROW = f"{DRUM}\t架空の副題\t3\t800000\t200\t60\t20\t700\t50\t2\t真打"
FLUTE_ROW = f"{FLUTE}\t\t3\t700000\t1\t2\t3\t4\t5\t0\t通常"
UNKNOWN_ROW = "リストに無い曲\t\t3\t1000\t\t\t\t\t\t2\t通常"
DRUM_BEST = Best(2, 3, 800000, 200, 60, 20, 700, 50, 2, 0, "真打")
FLUTE_BEST = Best(1, 3, 700000, 1, 2, 3, 4, 5, 0, 0, "通常")


class Importing:
    def __init__(self, folder, capsys):
        self.out = folder / "out"
        self.scores = folder / "scores.tsv"
        self.songs = folder / "songs.tsv"
        self.songs.write_text(SONGS, encoding="utf-8")
        self.capsys = capsys

    def run(self, *lines, options=()):
        """lines を書いて取り込む。(終了コード, 標準出力, 標準エラー)"""
        if lines:
            self.scores.write_text("\n".join(lines) + "\n", encoding="utf-8")
        before = self.scores.read_bytes()
        code = main(["import-scores", str(self.out), str(self.scores), "--songs", str(self.songs), *options])
        assert self.scores.read_bytes() == before
        printed = self.capsys.readouterr()
        return code, printed.out, printed.err

    def refused(self, *lines, options=()):
        code, out, err = self.run(*lines, options=options)
        assert (code, out) == (2, "") and err
        return err

    def store(self):
        return closing(Store(self.out / DATABASE))

    def bests(self):
        with self.store() as store:
            return [best for kind in ("通常", "真打") for best in store.tables(kind)[1].values()]

    def query(self, sql):
        with closing(sqlite3.connect(self.out / DATABASE)) as db:
            return db.execute(sql).fetchall()

    def done(self):
        return [kind for (kind,) in self.query("SELECT score_type FROM best_import ORDER BY score_type")]

    def dump(self):
        with closing(sqlite3.connect(self.out / DATABASE)) as db:
            return list(db.iterdump())


@pytest.fixture
def importing(tmp_path, capsys):
    return Importing(tmp_path, capsys)


def test_a_file_without_score_type_needs_the_option(importing):
    lines = ["title\tsubtitle\tcourse\tscore\tcrown", f"{DRUM}\t架空の副題\t3\t800000\t2"]
    assert "--score-type" in importing.refused(*lines)
    assert not importing.out.exists()
    code, out, err = importing.run(*lines, options=["--score-type", "真打"])
    assert (code, err) == (0, "") and "真打: 1 譜面" in out
    assert importing.bests() == [Best(2, 3, 800000, crown=2, score_type="真打")]


def test_the_option_is_refused_when_the_file_has_score_type(importing):
    assert "列 score_type" in importing.refused(HEADER, DRUM_ROW, options=["--score-type", "真打"])
    assert not importing.out.exists()


def test_the_output_of_write_scores(importing, tmp_path):
    with closing(Store(tmp_path / "other.sqlite3")) as other:
        drum = other.register_songs(load_songs(importing.songs).songs)[1]
        for kind in ("通常", "真打"):
            other.record(eligible(kind, uid=drum.uid))
        write_scores(importing.scores, other.bests())
    code, out, _ = importing.run()
    assert code == 0 and "通常: 1 譜面" in out and "真打: 1 譜面" in out
    assert importing.bests() == [Best(2, 3, 900000, 500, 50, 5, 300, 40, 2, 0, kind) for kind in ("通常", "真打")]
    assert importing.query("SELECT COUNT(*) FROM play") == [(0,)]
    assert set(importing.done()) == {"通常", "真打"}


def test_the_bundled_song_list_is_the_default(importing, monkeypatch):
    importing.scores.write_text(f"{HEADER}\n{DRUM_ROW}\n", encoding="utf-8")
    argv = ["import-scores", str(importing.out), str(importing.scores)]
    assert main(argv) == 2  # 架空の曲なので決まらない
    monkeypatch.setattr(cli, "BUNDLED_SONGS", importing.songs)
    assert main(argv) == 0


@pytest.mark.parametrize(("score", "expected"), [(800000, (800000, 876540, 1, 0)), (900000, (900000, 900000, 0, 0))])
def test_watch_compares_with_the_imported_best(importing, templates, score, expected):  # noqa: F811
    assert importing.run(HEADER, DRUM_ROW.replace("800000", str(score)).replace("\t2\t真打", "\t3\t真打"))[0] == 0
    result = result_screen(FULL, balloon="normal", title="Drum gji")
    images = [*[playing_screen()] * 2, *[result] * 4, *[song_list_screen()] * 2]
    run = SongRecording(importing.out, images, importing.songs, FakeOcr(), "--templates", templates).run()
    assert run.code == 0
    assert run.query("SELECT best_before, best_after, new_best, new_crown FROM play") == [expected]
    assert run.written()["new_best"] is bool(expected[2])
    [best] = importing.bests()
    assert (best.score, best.play_count) == (expected[1], 1)


@pytest.mark.parametrize(("score", "crown", "expected"), [
    (950000, 0, Best(2, 3, 950000, 1, None, 3, 4, 5, 2, 1, "通常")),
    (900000, 4, Best(2, 3, 900000, 500, 50, 5, 300, 40, 4, 1, "通常")),  # 同点なら、すでにある内訳
    (1, 3, Best(2, 3, 900000, 500, 50, 5, 300, 40, 3, 1, "通常")),
    ("", 0, Best(2, 3, 900000, 500, 50, 5, 300, 40, 2, 1, "通常")),
])
def test_the_better_score_and_crown_are_kept_separately(importing, score, crown, expected):
    with importing.store() as store:
        store.register_songs(load_songs(importing.songs).songs)
        store.record(eligible(uid=2))
    row = f"{DRUM}\t架空の副題\t3\t{score}\t1\t\t3\t4\t5\t{crown}\t通常"
    assert importing.run(HEADER, row)[0] == 0
    assert importing.bests() == [expected]
    assert importing.query("SELECT COUNT(*) FROM play") == [(1,)]


def test_each_score_type_is_imported_only_once(importing):
    assert importing.run(HEADER, DRUM_ROW)[0] == 0
    before = importing.dump()
    assert "真打" in importing.refused(HEADER, FLUTE_ROW, DRUM_ROW.replace("800000", "900000"))
    assert importing.dump() == before
    assert importing.run(HEADER, FLUTE_ROW)[0] == 0
    assert importing.bests() == [FLUTE_BEST, DRUM_BEST]


def test_unplayed_rows_are_ignored_and_blanks_stay_unknown(importing):
    unplayed = [f"{FLUTE}\t\t{course}\t{score}\t\t\t\t\t\t{crown}\t通常"
                for course, (score, crown) in enumerate([("", ""), ("0", "-1"), ("0", ""), ("", "-1")])]
    code, out, _ = importing.run(
        HEADER, *unplayed, "\t\t\t\t\t\t\t\t\t\t", "", "リストに無い未プレイの曲\t\t\t\t\t\t\t\t\t-1\t",
        f"{FLUTE}\t\t4\t0\t0\t\t\t\t\t0\t通常",  # 0 点の未クリアは、遊んだ記録
        f"{DRUM}\t架空の副題\t2\t5\t\t0\t\t\t\t-1\t通常",
        f"{DRUM}\t架空の副題\t3\t\t\t\t\t\t\t3\t通常")
    assert code == 0 and "通常: 3 譜面" in out
    imported = importing.bests()
    assert imported == [Best(1, 4, 0, 0, crown=0, score_type="通常"), Best(2, 2, 5, ok=0, score_type="通常"),
                        Best(2, 3, crown=3, score_type="通常")]
    # play_count が 0 でも、遊んだ譜面として配信に出る
    assert all(best.played and record_object(best) for best in imported)


def test_only_unplayed_rows_are_refused(importing):
    row = f"{FLUTE}\t\t3\t0\t\t\t\t\t\t-1\t通常"
    assert "インポートできる行がありません" in importing.refused(HEADER, row, options=["--skip-unknown"])
    assert "インポートできる行がありません" in importing.refused(HEADER)
    assert not importing.out.exists()


@pytest.mark.parametrize(("title", "subtitle"), [(DRUM, "書き方の違う副題"), (DRUM, ""), (f" {DRUM} ", "架空の副題")])
def test_a_song_written_differently_is_found(importing, title, subtitle):
    assert importing.run(HEADER, DRUM_ROW.replace(f"{DRUM}\t架空の副題", f"{title}\t{subtitle}"))[0] == 0
    assert importing.bests() == [DRUM_BEST]


def test_songs_with_the_same_title_are_not_guessed(importing):
    importing.songs.write_text(SONGS + f"{DRUM}\t\t3\t9\n", encoding="utf-8")
    assert f"2 行目: {DRUM}" in importing.refused(HEADER, DRUM_ROW.replace("架空の副題", "違う副題"))
    # 副題の列が無ければ、副題の空の曲とも決めない
    assert f"2 行目: {DRUM}" in importing.refused(
        "title\tcourse\tscore\tcrown\tscore_type", f"{DRUM}\t3\t1\t2\t通常")
    assert importing.run(HEADER, DRUM_ROW)[0] == 0


def test_two_subtitles_in_the_file_are_not_guessed(importing):
    other = f"{DRUM}\t別の曲の副題\t2\t0\t\t\t\t\t\t-1\t真打"  # 未プレイの行でも、別の曲があると分かる
    assert "違う副題" in importing.refused(HEADER, DRUM_ROW.replace("架空の副題", "違う副題"), other)
    assert importing.run(HEADER, DRUM_ROW, other)[0] == 0


def test_similar_titles_are_not_guessed(importing):
    assert "架空の太鼓だ" in importing.refused(HEADER, DRUM_ROW.replace(DRUM, "架空の太鼓だ"))


def test_unknown_rows_stop_the_import_unless_skipped(importing):
    lines = [HEADER, DRUM_ROW, UNKNOWN_ROW]
    err = importing.refused(*lines)
    assert "scores.tsv 3 行目: リストに無い曲" in err and "--skip-unknown" in err
    assert not importing.out.exists()
    code, out, err = importing.run(*lines, options=["--skip-unknown"])
    assert (code, err) == (0, "") and "scores.tsv 3 行目: リストに無い曲" in out
    assert importing.bests() == [DRUM_BEST]
    # 除いた行だけの種類も済んだことになり、後から足せない
    assert "通常" in importing.refused(HEADER, FLUTE_ROW)


def test_nothing_to_import_is_refused_even_when_skipping(importing):
    assert "リストに無い曲" in importing.refused(HEADER, UNKNOWN_ROW, options=["--skip-unknown"])
    assert not importing.out.exists()


def changed(column, value):
    cells = dict(zip(HEADER.split("\t"), DRUM_ROW.split("\t"), strict=True)) | {column: value}
    return "\t".join(cells.values())


@pytest.mark.parametrize(("row", "column"), [
    *[(changed(column, value), column) for column in ("score", "good", "ok", "bad", "combo", "renda")
      for value in ("-1", "1.5", "1,000", " ")],
    (changed("course", "5"), "course"), (changed("course", "-1"), "course"), (changed("course", "おに"), "course"),
    (changed("crown", "1"), "crown"), (changed("crown", "-2"), "crown"), (changed("crown", "5"), "crown"),
    (changed("score_type", "しんうち"), "score_type"),
    (changed("title", ""), "title"), (changed("title", " "), "title"),
    (changed("course", ""), "course"), (changed("score_type", ""), "score_type"),
    (changed("score", "1"), "score_type"),  # 重複
    (changed("title", f"{DRUM} "), "title"),  # 前の行と同じ曲に決まる
])
def test_wrong_values_are_refused_with_the_place(importing, row, column):
    with importing.store():
        pass
    before = importing.dump()
    err = importing.refused(HEADER, FLUTE_ROW, DRUM_ROW, row, options=["--skip-unknown"])
    assert "scores.tsv 4 行目: 列 " in err and column in err
    assert importing.dump() == before


@pytest.mark.parametrize("column", ["title", "course", "score", "crown"])
def test_required_columns(importing, column):
    assert f"1 行目: 列 {column} がありません" in importing.refused(HEADER.replace(column, "x", 1), DRUM_ROW)


def test_unreadable_files(importing, tmp_path):
    importing.scores.write_bytes(b"\xff\xfe")
    assert "UTF-8" in importing.refused()
    assert main(["import-scores", str(importing.out), str(tmp_path / "missing.tsv")]) == 2
    assert "missing.tsv" in importing.capsys.readouterr().err
    importing.songs.write_text("title\n", encoding="utf-8")
    assert "使用できない楽曲リストです" in importing.refused(HEADER, DRUM_ROW)
    assert not importing.out.exists()


def test_an_unusable_database(importing):
    importing.out.write_text("フォルダではない", encoding="utf-8")
    assert "データベースにインポートできません" in importing.refused(HEADER, DRUM_ROW)
    importing.out.unlink()
    importing.out.mkdir()
    (importing.out / DATABASE).write_text("SQLite ではない" * 100, encoding="utf-8")
    assert "データベースにインポートできません" in importing.refused(HEADER, DRUM_ROW)


@pytest.mark.parametrize("when", ["best WHEN NEW.course=2", "best_import WHEN NEW.score_type='真打'"])
def test_nothing_is_left_when_writing_fails_halfway(importing, when):
    lines = [HEADER, FLUTE_ROW, DRUM_ROW, changed("course", "2")]
    with importing.store() as store:
        table, _, condition = when.partition(" ")
        store.db.execute(f"CREATE TRIGGER fail BEFORE INSERT ON {table} {condition}"
                         " BEGIN SELECT RAISE(ABORT, 'わざと'); END")
    before = importing.dump()
    assert "わざと" in importing.refused(*lines)
    assert importing.dump() == before
    assert importing.bests() == [] and importing.done() == []
    with importing.store() as store:
        store.db.execute("DROP TRIGGER fail")
    assert importing.run(*lines)[0] == 0
    assert len(importing.bests()) == 3 and len(importing.done()) == 2
