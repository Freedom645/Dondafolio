"""楽曲リストの読み込み（docs/song-list.md の約束）。曲名は架空のもの。"""
import pytest

from donderfolio.adapters.files import write_scores
from donderfolio.adapters.songs import SongListError, load_songs
from donderfolio.adapters.store import Store
from donderfolio.domain.records import UID_UNASSIGNED, Best, Music


def write(path, text):
    path.write_bytes(text.encode())
    return path


def song(title, subtitle="", stars=(0, 0, 0, 0, 0)):
    return Music(UID_UNASSIGNED, "", title, subtitle, stars=stars)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "songs.tsv"


def test_reads_what_write_scores_wrote(tmp_path, path):
    store = Store(tmp_path / "a.sqlite3")
    store.upsert_musics([Music(7, "x", '架空の "曲"\n改行', "副題", 2, (1, 0, 5, 8, 10)), Music(8, "y", "別の曲")])
    # 9 は曲名の分からない記録。title が空の行になる
    store.upsert_bests([Best(uid, course, score_type=score_type) for uid, course, score_type in [
        (7, 2, "通常"), (7, 3, "通常"), (7, 3, "真打"), (7, 4, "真打"), (8, 3, "通常"), (8, 3, "真打"), (9, 3, "通常")]])
    write_scores(path, store.bests())
    store.close()
    loaded = load_songs(path)
    assert sorted(loaded.songs, key=lambda m: m.subtitle) == [
        song("別の曲"), song('架空の "曲"\n改行', "副題", (0, 0, 5, 8, 10))]
    assert loaded.untitled_rows == 1


@pytest.mark.parametrize(("first", "second"), [("8", "8"), ("8", ""), ("0", "8")])
def test_rows_of_both_score_types_are_one_chart(path, first, second):
    write(path, f"title\tcourse\tstar\tscore_type\n曲\t3\t{first}\t通常\n曲\t3\t{second}\t真打\n")
    assert load_songs(path).songs == [song("曲", stars=(0, 0, 0, 8, 0))]


def test_only_titles(path):
    loaded = load_songs(write(path, "title\n曲い\n\n曲あ\n"))
    assert loaded.songs == [song("曲い"), song("曲あ")]
    assert loaded.untitled_rows == 1


def test_bom_crlf_column_order_and_extra_columns(path):
    write(path, "\ufeffstar\tmemo\tcourse\tuid\ttitle\tsubtitle\r\n"
                "8\tメモ\t3\tx\t曲\t副題\r\n\t\t2\t\t曲\t副題\r\n5\t\t\t\t曲\t\r\n")
    assert load_songs(path).songs == [song("曲", "副題", (0, 0, 0, 8, 0)), song("曲")]
    assert load_songs(write(path, "\ufefftitle\n曲\n")).songs == [song("曲")]


def test_untitled_rows_are_counted_and_not_checked(path):
    loaded = load_songs(write(path, "title\tcourse\n曲\t3\n\tx\n \t9\n"))
    assert (loaded.songs, loaded.untitled_rows) == ([song("曲")], 2)


@pytest.mark.parametrize(("text", "message"), [
    ("", "列 title がありません"),
    ("subtitle\n副題\n", "列 title がありません"),
    ("title\ttitle\n曲\t曲\n", "列 title が重複"),
    ("title\n", "使用できる曲がありません"),
    ("title\tstar\n\t8\n", "使用できる曲がありません"),
    ("title\n曲\n曲\n", "3 行目: 列 title・subtitle・course "),
    ("title\tsubtitle\tcourse\n曲\t副\t3\n曲\t\t3\n曲\t副\t3\n", "4 行目: 列 title・subtitle・course "),
    ("title\tcourse\tscore_type\n曲\t3\t真打\n曲\t3\t通常\n曲\t3\t真打\n", "4 行目: 列 title・subtitle・course "),
    ("title\tcourse\tstar\tscore_type\n曲\t3\t8\t通常\n曲\t3\t9\t真打\n", "3 行目: 列 star "),
    ("title\tcourse\n曲\t3\n別\n","3 行目: 列 course の値がありません"),
    ("title\n曲\n別\t3\n", "3 行目: 列数がヘッダーより"),
    ('title\n曲\n"別\n', "3 行目: TSV"),
])
def test_broken_list(path, text, message):
    with pytest.raises(SongListError, match=message):
        load_songs(write(path, text))


@pytest.mark.parametrize(("column", "value"), [
    ("course", "5"), ("course", "-1"), ("course", "おに"), ("course", "3.0"),
    ("star", "11"), ("star", "-1"), ("star", "８"), ("star", " 8"),
])
def test_bad_number_tells_line_and_column(path, column, value):
    row = {"title": "曲", "course": "3", "star": "8", column: value}
    write(path, "title\tcourse\tstar\n別\t3\t8\n" + "\t".join(row.values()) + "\n")
    with pytest.raises(SongListError, match=f"3 行目: 列 {column} "):
        load_songs(path)


def test_not_utf8(path):
    path.write_bytes("title\n曲\n".encode("cp932"))
    with pytest.raises(SongListError, match="UTF-8"):
        load_songs(path)
