"""難易度表の読み込みと、自己ベストの重ね合わせ（docs/chart-table.md の約束）。曲名と区分は架空のもの。"""
import sqlite3
from contextlib import closing

import pytest

from donderfolio.adapters.chart_table import read_chart_table
from donderfolio.adapters.recorder import DATABASE
from donderfolio.adapters.settings import InputError
from donderfolio.adapters.store import Store
from donderfolio.domain.chart_table import ChartStatus
from donderfolio.domain.records import UID_UNASSIGNED, Best, Music
from tests.test_store import eligible

HEADER = "rank\ttitle\tsubtitle\tcourse"
DRUM, FLUTE, TWIN = "架空の太鼓", "架空の笛 ABC", "架空の双子"
SONGS = f"title\tsubtitle\n{DRUM}\t\n{FLUTE}\t笛の副題\n{TWIN}\t兄\n{TWIN}\t弟\n"
UNKNOWN, NO_RECORD, RECORDED = ChartStatus.UNKNOWN_SONG, ChartStatus.NO_RECORD, ChartStatus.RECORDED


class Table:
    def __init__(self, tmp_path):
        self.folder = tmp_path / "out"
        self.path = tmp_path / "table.tsv"
        self.songs = tmp_path / "songs.tsv"
        self.songs.write_text(SONGS, encoding="utf-8")

    def store(self):
        return closing(Store(self.folder / DATABASE))

    def record(self, title, subtitle, **options):
        with self.store() as store:
            # 番号の順が楽曲リストと違っても、曲名と副題で結び付く
            store.register_songs([Music(UID_UNASSIGNED, "", TWIN, "弟")])
            [music] = store.register_songs([Music(UID_UNASSIGNED, "", title, subtitle)])
            store.record(eligible(uid=music.uid, **options))

    def read(self, *lines):
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return read_chart_table(self.folder, self.path, self.songs)

    def refused(self, *lines):
        with pytest.raises(InputError) as caught:
            self.read(*lines)
        return str(caught.value)


@pytest.fixture
def table(tmp_path):
    return Table(tmp_path)


def test_ranks_keep_the_order_of_first_appearance(table):
    found = table.read(HEADER, f"上位\t{DRUM}\t\t3", f"S\t{TWIN}\t兄\t3", "\t\t\t", "",
                       f"上位\t{DRUM}\t\t2", f"S\t{TWIN}\t弟\t3", f"上位\t{FLUTE}\t笛の副題\t4")
    assert [(e.rank, e.title, e.subtitle, e.course) for e in found.entries] == [
        ("上位", DRUM, "", 3), ("上位", DRUM, "", 2), ("上位", FLUTE, "笛の副題", 4),
        ("S", TWIN, "兄", 3), ("S", TWIN, "弟", 3)]


def test_a_best_is_laid_only_on_its_own_chart(table):
    table.record(TWIN, "兄", course=3, score=810000)
    table.record(DRUM, "", course=4, score=820000)
    found = table.read(HEADER, f"S\t{TWIN}\t兄\t3", f"S\t{TWIN}\t兄\t4", f"S\t{TWIN}\t弟\t3",
                       f"S\t{DRUM}\t\t3", f"S\t{DRUM}\t\t4")
    assert [(e.status, e.best and e.best.score) for e in found.entries] == [
        (RECORDED, 810000), (NO_RECORD, None), (NO_RECORD, None), (NO_RECORD, None), (RECORDED, 820000)]


@pytest.mark.parametrize(("last", "other"), [("通常", "真打"), ("真打", "通常")])
def test_only_the_score_type_of_the_newest_play_is_used(table, last, other):
    table.record(DRUM, "", score_type=other, score=990000)
    table.record(FLUTE, "笛の副題", score_type=other, score=980000)
    table.record(DRUM, "", score_type=last, score=500000)
    found = table.read(HEADER, f"S\t{DRUM}\t\t3", f"S\t{FLUTE}\t笛の副題\t3")
    assert found.score_type == last
    assert [(e.status, e.best and e.best.score) for e in found.entries] == [(RECORDED, 500000), (NO_RECORD, None)]


def test_unknown_values_stay_none_and_the_three_states_differ(table):
    table.record(DRUM, "", score=None, crown=2)
    with table.store() as store:
        [flute] = store.register_songs([Music(UID_UNASSIGNED, "", FLUTE, "笛の副題")])
        store.upsert_bests([Best(flute.uid, 3, score_type="通常")])  # 行はあるが、遊んでいない
    found = table.read(HEADER, f"S\t{DRUM}\t\t3", f"S\t{FLUTE}\t笛の副題\t3", "S\tリストに無い曲\t謎\t3")
    drum, flute, unknown = found.entries
    assert (drum.status, drum.best.score, drum.best.crown) == (RECORDED, None, 2)
    assert (flute.status, flute.best) == (NO_RECORD, None)
    assert (unknown.status, unknown.title, unknown.subtitle, unknown.best) == (UNKNOWN, "リストに無い曲", "謎", None)


def test_without_subtitles_a_shared_title_is_not_decided(table):
    table.record(TWIN, "兄")
    found = table.read("memo\tcourse\ttitle\trank", f"メモ\t3\t{TWIN}\tS", "\t3\t架空の笛\u3000ａｂｃ\tS")
    twin, flute = found.entries
    assert (twin.status, twin.subtitle, twin.best) == (UNKNOWN, None, None)
    assert (flute.status, flute.title, flute.subtitle) == (NO_RECORD, FLUTE, "笛の副題")


def test_an_empty_subtitle_does_not_pick_one_of_the_same_title(table):
    assert table.read(HEADER, f"S\t{TWIN}\t\t3").entries[0].status == UNKNOWN


@pytest.mark.parametrize(("line", "words"), [
    (f"\t{DRUM}\t\t3", ["3 行目", "列 rank"]),
    ("S\t \t\t3", ["3 行目", "列 title"]),
    (f"S\t{DRUM}\t\t", ["3 行目", "列 course"]),
    (f"S\t{DRUM}\t\t5", ["3 行目", "列 course"]),
    (f"S\t{DRUM}\t\t-1", ["3 行目", "列 course"]),
    (f"S\t{DRUM}\t\tおに", ["3 行目", "列 course"]),
    (f"A\t{FLUTE}\t笛の副題\t3", ["3 行目", "2 行目", "重複"]),
])
def test_a_wrong_row_is_refused_with_its_line_number(table, line, words):
    message = table.refused(HEADER, f"S\t{FLUTE}\t笛の副題\t3", line)
    assert all(word in message for word in words), message


def test_two_rows_decided_as_the_same_chart_are_refused(table):
    message = table.refused("rank\ttitle\tcourse", f"S\t{DRUM}\t3", f"S\t{FLUTE}\t3", "A\t架空の笛abc\t3")
    assert "4 行目" in message and "3 行目" in message


@pytest.mark.parametrize(("lines", "reason"), [
    ([HEADER], "使用できる行がありません"),
    ([HEADER, "\t\t\t"], "使用できる行がありません"),
    (["title\tcourse", f"{DRUM}\t3"], "列 rank がありません"),
])
def test_a_table_without_usable_content_is_refused(table, lines, reason):
    assert reason in table.refused(*lines)


def test_unreadable_files_are_input_errors(table):
    with pytest.raises(InputError, match="難易度表を読み込めません"):
        read_chart_table(table.folder, table.path, table.songs)
    table.path.write_bytes(f"{HEADER}\nS\t{DRUM}\t\t3\n".encode("cp932"))
    with pytest.raises(InputError, match="UTF-8"):
        read_chart_table(table.folder, table.path, table.songs)
    table.songs.unlink()
    with pytest.raises(InputError, match="楽曲リスト"):
        read_chart_table(table.folder, table.path, table.songs)


@pytest.mark.parametrize("exists", [True, False])
def test_nothing_is_created_without_a_database(table, tmp_path, exists):
    if exists:
        table.folder.mkdir()
    table.path.touch()
    before = sorted(tmp_path.rglob("*"))
    found = table.read(HEADER, f"S\t{DRUM}\t\t3", "S\tリストに無い曲\t\t3")
    assert found.score_type == "通常"
    assert [e.status for e in found.entries] == [NO_RECORD, UNKNOWN]
    assert sorted(tmp_path.rglob("*")) == before


def test_a_broken_database_is_not_taken_as_no_record(table):
    table.folder.mkdir()
    (table.folder / DATABASE).write_bytes(b"not a database" * 100)
    with pytest.raises(sqlite3.Error):
        table.read(HEADER, f"S\t{DRUM}\t\t3")


def test_reading_does_not_change_the_records(table):
    table.record(DRUM, "")
    before = (table.folder / DATABASE).read_bytes()
    table.read(HEADER, f"S\t{DRUM}\t\t3", f"S\t{FLUTE}\t笛の副題\t3")
    assert (table.folder / DATABASE).read_bytes() == before
