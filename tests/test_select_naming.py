"""選曲画面の曲名の、修正と手動登録。合成した画像と本物の SQLite で確かめる。曲名は架空のもの。"""
import sqlite3
from contextlib import closing
from dataclasses import replace

import numpy as np
import pytest

from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.presenter import NAMING_BEST, NAMING_INTRO, row_menu_help
from donderfolio.adapters.gui.records import read_records
from donderfolio.adapters.naming import (
    BestNamed,
    ImportedChart,
    IntroNamed,
    UnreadIntro,
    name_import,
    name_intro,
)
from donderfolio.adapters.settings import InputError
from donderfolio.adapters.sharing import pick_titles
from donderfolio.adapters.songs import load_songs
from donderfolio.adapters.store import SCREEN_SELECT, Store
from donderfolio.domain.records import Best
from tests.synthetic import (
    course_select_screen,
    draw_best,
    draw_select_song,
    intro_screen,
    playing_screen,
    result_screen,
    song_list_screen,
)
from tests.test_best_panel import digits  # noqa: F401
from tests.test_gui import FakeMonitor, opened
from tests.test_learned_titles import DOT, NAME, course_mask, result_mask
from tests.test_naming import TWIN
from tests.test_undo_import import PLAY, SEEN, Imported
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FLUTE, FakeOcr, SongRecording

UNREADABLE = "■"
GAME = (900000, 300, 40, 5, 200, 60)
AT = "2026-01-02 03:04:05"


class Selected(Imported):
    """選曲画面の字の形と一緒に取り込んだ保存先。"""

    def see(self, title=DRUM, mask=None, course=3, **changes):
        with closing(Store(self.database)) as store:
            [music] = store.register_songs([m for m in load_songs(self.songs).songs if m.title == title])
            assert store.import_game_best(music.uid, course, replace(SEEN, **changes), mask)
        return ImportedChart(music.uid, course, changes.get("score_type", "真打"))

    def correct(self, chart, title=FLUTE):
        return name_import(self.path, chart, title, self.songs)

    def watch(self, *images, answer=UNREADABLE):
        ocr = FakeOcr(answer)
        assert SongRecording(self.path, [image for image in images for _ in range(6)], self.songs, ocr).run().code == 0
        return ocr

    def unread(self):
        return read_records(self.path, 10).unread

    def learned(self, mask):
        with closing(Store(self.database)) as store:
            return store.find_title(mask)

    def tables(self):
        return [self.query(f"SELECT * FROM {table}") for table in ("best", "play", "game_best", "title_image")]


@pytest.fixture
def folder(tmp_path):
    return Selected(tmp_path / "out")


@pytest.fixture(scope="module")
def mask():
    return course_mask()


def listing(text=NAME):
    return draw_select_song(song_list_screen(), text)


def choosing(text=NAME, best=True):
    image = draw_select_song(course_select_screen((1,)), text, place=1)
    return draw_best(image, 1, GAME, 2) if best else image


# ---- 取り込んだ値の曲名を修正する ----

def test_the_value_moves_and_both_songs_are_judged_again(tmp_path, mask):
    folder, clean = Selected(tmp_path / "a" / "out"), Selected(tmp_path / "b" / "out")
    charts = []
    for each, seen in ((folder, DRUM), (clean, FLUTE)):  # clean は、始めから正しく読めていたときの記録
        for title in (DRUM, FLUTE):
            each.record(replace(PLAY, score=700000), title)
        charts.append(each.see(seen, mask))
        for title in (DRUM, FLUTE):
            each.record(replace(PLAY, score=850000, crown=3), title)
    assert folder.updates() != clean.updates()
    assert folder.correct(charts[0]) == BestNamed(FLUTE, 1, 0, True)
    assert folder.updates() == clean.updates() == [(None, 1, 1), (None, 1, 1), (700000, 1, 1), (900000, 0, 0)]
    assert folder.bests() == clean.bests()
    assert folder.learned(mask) == FLUTE and folder.titles() == [DRUM, FLUTE] * 2


def test_other_charts_with_the_same_letters_move_together(folder, mask):
    chart = folder.see(mask=mask)
    folder.see(mask=mask, course=2, score=500000)
    folder.see(mask=mask, score_type="通常", score=400000)
    folder.see(mask=result_mask("WHMN HM"), course=1)  # 正しく読めていた曲
    folder.see(course=0)  # 字の形を残していなかったころのもの
    assert folder.correct(chart).count == 3
    assert sorted((title, score) for title, _, score, *_ in folder.bests()) == sorted(
        [(FLUTE, 900000), (FLUTE, 500000), (FLUTE, 400000), (DRUM, 900000), (DRUM, 900000)])


def test_the_learned_title_is_replaced_and_used_next_time(folder, mask):
    with closing(Store(folder.database)) as store:
        store.teach_title(DRUM, mask)
    folder.watch(choosing())
    assert [best[0] for best in folder.bests()] == [DRUM]
    [target] = read_records(folder.path, 10).imports
    assert target.fixable
    folder.correct(target)
    assert folder.watch(choosing()).count == 0  # OCR を使わずに決まる
    assert [best[0] for best in folder.bests()] == [FLUTE]
    assert folder.query("SELECT title FROM title_image") == [(FLUTE,)]


def test_a_value_without_letters_cannot_be_corrected(folder):
    chart = folder.see()
    assert not read_records(folder.path, 10).imports[0].fixable
    before = folder.tables()
    with pytest.raises(InputError, match="「削除」を使ってください"):
        folder.correct(chart)
    assert folder.tables() == before
    window = opened(FakeMonitor(), Form(str(folder.path), songs=str(folder.songs)))
    window.actions.select_best(0)
    menu = window.actions.best_menu()
    assert [item.enabled for item in menu] == [False, False, False, True]
    assert row_menu_help(menu).endswith("「曲名を修正」は選べません: 曲名の画像がないため、「削除」を使ってください")
    window.actions.open_best_naming()
    assert window.naming is None


@pytest.mark.parametrize("kind", ["真打", "通常"])
def test_a_type_imported_from_scores_is_left_alone(folder, mask, kind):
    chart = folder.see(mask=mask)
    folder.see(mask=mask, score_type="通常", score=400000)
    with closing(Store(folder.database)) as store:
        songs = [m for m in load_songs(folder.songs).songs if m.title == DRUM]
        store.import_bests(songs, [(songs[0], Best(0, 3, 300000, crown=2, score_type=kind))], [kind])
    before = folder.tables()
    if kind == "真打":
        with pytest.raises(InputError, match=r"scores\.tsv"):
            folder.correct(chart)
        assert folder.tables() == before
    else:
        assert folder.correct(chart) == BestNamed(FLUTE, 1, 1, True)
        assert sorted(best[:3] for best in folder.bests()) == [(DRUM, "通常", 400000), (FLUTE, "真打", 900000)]


def test_the_right_song_keeps_what_was_imported_from_scores(folder, mask):
    """正しい曲のほうは、良いほうを残すだけなので、出所の分からない値があっても移せる。"""
    with closing(Store(folder.database)) as store:
        songs = [m for m in load_songs(folder.songs).songs if m.title == FLUTE]
        store.import_bests(songs, [(songs[0], Best(0, 3, 600000, crown=2, score_type="真打"))], [])
    chart = folder.see(mask=mask)
    folder.record(replace(PLAY, score=700000), FLUTE)
    assert folder.updates() == [(600000, 1, 0)]
    folder.correct(chart)
    assert folder.updates() == [(900000, 0, 0)]
    assert [best[:3] for best in folder.bests()] == [(FLUTE, "真打", 900000)]


def test_songs_with_the_same_title_are_taught_and_left_for_the_next_time(folder, mask):
    chart = folder.see(mask=mask)
    assert folder.correct(chart, TWIN) == BestNamed(TWIN, 1, 0, False)
    assert folder.bests() == [] and folder.query("SELECT * FROM game_best") == [] and folder.learned(mask) == TWIN


def test_nothing_changes_when_it_fails(folder, mask, monkeypatch):
    chart = folder.see(mask=mask)
    folder.record(PLAY, DRUM)
    before = folder.tables()

    def fail(path, corrections):
        raise OSError("わざと")

    with monkeypatch.context() as patch:
        patch.setattr("donderfolio.adapters.naming.correct_plays", fail)
        with pytest.raises(InputError, match=r"plays\.tsv を変更できません.*わざと"):
            folder.correct(chart)
    with pytest.raises(InputError, match="今と同じ曲名"):
        folder.correct(chart, DRUM)
    with pytest.raises(InputError, match="楽曲リストにない"):
        folder.correct(chart, "架空の無い曲")
    assert folder.tables() == before


def test_correcting_from_the_window(folder, mask):
    folder.see(mask=mask)
    window = opened(FakeMonitor(), Form(str(folder.path), songs=str(folder.songs)))
    window.actions.select_best(0)
    *_, rename, delete = window.actions.best_menu()
    assert rename.enabled and delete.enabled
    rename.act()
    assert window.naming.heading == "曲名を修正" and window.naming.picture and window.naming.explanation == NAMING_BEST
    assert window.naming.summary == f"{DRUM}  架空の副題  おに  真打 900000  ゲームの王冠 フルコンボ"
    window.actions.name_play(FLUTE)
    window.wait_until(lambda: window.naming is None)
    assert [row[0] for row in window.records.bests] == [FLUTE] and window.records.taught == []
    assert window.log[-1].endswith(f"取り込んだ値の曲名を修正: {FLUTE}（1 件）。次回から自動で特定されます")


# ---- 選曲画面で決まらなかった曲 ----

@pytest.mark.parametrize("best", [True, False])
def test_an_unread_song_can_be_taught_without_playing(folder, best):
    folder.watch(listing())
    assert folder.unread() == []  # 曲の一覧で止まっただけの曲は残さない
    folder.watch(listing(), choosing(best=best), listing("WHMN HM"))
    [intro] = folder.unread()
    assert intro.select and folder.bests() == []
    folder.watch(choosing(best=best))
    assert len(folder.unread()) == 1  # 選び直しても 1 件

    window = opened(FakeMonitor(), Form(str(folder.path), songs=str(folder.songs)))
    assert window.intro_tab == "曲名の手動登録 (1)" and "選曲画面" in window.notes[2]
    window.actions.select_intro(0)
    window.actions.open_intro_naming()
    assert window.naming.summary.endswith("  選曲画面") and window.naming.explanation == NAMING_INTRO
    window.actions.name_play(FLUTE)
    window.wait_until(lambda: window.naming is None)
    assert window.records.intros == [] and "選曲画面の曲名を学習" in window.log[-1]
    assert window.records.taught == [] and not window.controls.share  # 「データを送る」の対象にしない

    folder.watch(listing(), choosing())
    assert [best[:3] for best in folder.bests()] == [(FLUTE, "真打", 900000)] and folder.unread() == []


def test_a_song_read_at_the_course_screen_is_not_listed(folder):
    folder.watch(choosing(best=False), answer=FLUTE)
    assert folder.unread() == []


def test_teaching_one_screen_clears_the_same_song_of_others(folder, mask):
    near, other = result_mask(marks=DOT), result_mask("WHMN HM")
    with closing(Store(folder.database)) as store:
        first = store.keep_intro(mask, AT, learned=False, screen=SCREEN_SELECT)
        assert store.keep_intro(result_mask(), AT) == first  # 写り方の違う同じ字は、1 件にまとめる
        assert store.keep_intro(near, AT) != first  # 粗い升目だけが近い字は、まとめない
        store.keep_intro(other, AT)
    assert len(folder.unread()) == 3
    assert name_intro(folder.path, UnreadIntro(mask, True), FLUTE, folder.songs) == IntroNamed(FLUTE, True)
    [left] = folder.unread()
    assert np.array_equal(left.mask, other)
    with closing(Store(folder.database)) as store:
        assert store.find_title(near) is None  # 粗い升目で決まった字は、覚えない
        assert pick_titles(store) == []
        store.keep_intro(near, AT, learned=False)  # それでも決まらなければ、また出す
    assert len(folder.unread()) == 2


def test_a_song_that_looks_alike_stays_in_the_list(folder, mask):
    folder.songs.write_text(folder.songs.read_text(encoding="utf-8") + "架空の箱\t\t3\t5\n", encoding="utf-8")
    with closing(Store(folder.database)) as store:
        store.keep_intro(result_mask(marks=DOT), AT)
    name_intro(folder.path, UnreadIntro(mask, True), FLUTE, folder.songs)
    assert len(folder.unread()) == 1


# ---- 1 つの画面で教えた曲名を、ほかの画面でも使う ----

@pytest.mark.parametrize("marks", [(), DOT])
@pytest.mark.parametrize("alike", [False, True])
def test_a_title_taught_at_the_course_screen_is_used_for_plays(folder, mask, marks, alike):
    if alike:  # 1 字違いの曲名がリストにある
        folder.songs.write_text(folder.songs.read_text(encoding="utf-8") + "架空の箱\t\t3\t5\n", encoding="utf-8")
    with closing(Store(folder.database)) as store:
        store.teach_title(FLUTE, mask)
    result = result_screen(FULL, balloon="normal", title=NAME, title_marks=marks)
    folder.watch(playing_screen(), result, song_list_screen())
    assert folder.titles() == [None if alike and marks else FLUTE]


def test_a_title_taught_at_the_intro_imports_the_best(folder):
    folder.watch(intro_screen(NAME), playing_screen(), song_list_screen())
    [intro] = folder.unread()
    assert not intro.select
    name_intro(folder.path, intro, FLUTE, folder.songs)
    folder.watch(listing(), choosing())
    assert [best[0] for best in folder.bests()] == [FLUTE] and folder.unread() == []


# ---- 前の版の記録 ----

def drop_added_columns(folder):
    for name in ("width", "height", "bits"):
        folder.query(f"ALTER TABLE game_best DROP COLUMN {name}")
    folder.query("ALTER TABLE unread_intro DROP COLUMN screen")


def test_records_of_an_older_version_are_read_as_they_are(folder, mask):
    folder.see()
    with closing(Store(folder.database)) as store:
        store.keep_intro(mask, AT)
    bests = folder.bests()
    drop_added_columns(folder)
    records = read_records(folder.path, 10)  # 表を直さずに読む
    assert len(records.bests) == 1 and not records.imports[0].fixable and not records.unread[0].select
    assert folder.bests() == bests
    chart = folder.see(mask=mask, score=950000)  # 字の形のある値だけが移る
    folder.correct(chart)
    assert sorted(best[:3] for best in folder.bests()) == [(DRUM, "真打", 900000), (FLUTE, "真打", 950000)]


def test_an_older_version_can_keep_writing(folder, mask):
    """1.1.0 の書き込みは、列の名前を挙げている。足した列を知らなくても書け、字の形は無いものになる。"""
    folder.see(FLUTE, mask)
    values = {"uid": 2, "course": 3, "score_type": "真打", "score": 1, "good": 1, "ok": 0, "bad": 0, "combo": 1, "renda": 0,
              "crown": 2, "seen_at": AT, "play_id": 0}
    with closing(sqlite3.connect(folder.database)) as db, db:
        db.execute(f"INSERT INTO game_best ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", tuple(values.values()))
        height, width = mask.shape
        db.execute("INSERT INTO unread_intro (seen_at, width, height, bits, learned) VALUES (?,?,?,?,?)",
                   (AT, width, height, np.packbits(mask > 0).tobytes(), 0))
    with closing(Store(folder.database)) as store:
        assert store.seen_charts() - store.movable_charts() == {(2, 3, "真打")}
        assert [row["select"] for row in store.unread_intros()] == [False]
