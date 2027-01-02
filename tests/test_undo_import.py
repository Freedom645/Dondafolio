"""選曲画面から取り込んだ自己ベストの削除。本物の SQLite と plays.tsv で確かめる。曲名は架空のもの。"""
import gc
import sys
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.presenter import Presenter, row_menu_help
from donderfolio.adapters.monitor import MonitorStatus, StatusChanged
from donderfolio.adapters.naming import ImportedChart, undo_import
from donderfolio.adapters.settings import InputError
from donderfolio.adapters.songs import load_songs
from donderfolio.adapters.store import Store
from donderfolio.domain.game_best import GameBest
from donderfolio.domain.records import Best
from tests.test_gui import FakeInstaller, FakeMonitor, FakeUpdates, opened
from tests.test_naming import Folder
from tests.test_watch import FakeDesktop
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FLUTE

PLAY = replace(FULL, course=3, score_type="真打", support=False, auto=False, crown=2, score=800000)
SEEN = GameBest("真打", 900000, 300, 40, 5, 200, 60, 3)


class Imported(Folder):
    def see(self, title=DRUM, **changes):
        with closing(Store(self.database)) as store:
            [music] = store.register_songs([m for m in load_songs(self.songs).songs if m.title == title])
            assert store.import_game_best(music.uid, 3, replace(SEEN, **changes))
        return ImportedChart(music.uid, 3, changes.get("score_type", "真打"))

    def bests(self):
        with closing(Store(self.database)) as store:
            return [(best["title"], best["score_type"], best["score"], best["crown"], best["play_count"],
                     best["game_crown_name"]) for best in store.bests()]

    def updates(self):
        """履歴と plays.tsv の判定。両方が同じことも確かめる。"""
        found = self.query("SELECT best_before, new_best, new_crown FROM play ORDER BY id")
        assert [tuple("" if value is None else str(value) for value in row) for row in found] == [
            (row["best_before"], row["new_best"], row["new_crown"]) for row in self.rows()]
        return found


@pytest.fixture
def folder(tmp_path):
    return Imported(tmp_path / "out")


def test_without_plays_the_row_disappears_and_can_be_imported_again(folder):
    other = folder.see(FLUTE)
    undo_import(folder.path, folder.see())
    assert folder.bests() == [(FLUTE, "真打", 900000, None, 0, "フルコンボ")]
    folder.see(score=700000, crown=2)  # 誤った値より低くても入る
    assert (DRUM, "真打", 700000, None, 0, "クリア") in folder.bests()
    assert folder.see(FLUTE, score=910000) == other


def test_plays_are_judged_as_if_it_had_not_been_imported(tmp_path):
    folder, clean = Imported(tmp_path / "a" / "out"), Imported(tmp_path / "b" / "out")
    for each in (folder, clean):
        each.record(replace(PLAY, score=700000), DRUM)
        if each is folder:
            chart = each.see()
        each.record(PLAY, DRUM)
        each.record(replace(PLAY, score=850000, crown=3), DRUM)
    assert folder.updates() != clean.updates()
    undo_import(folder.path, chart)
    assert folder.updates() == clean.updates() == [(None, 1, 1), (700000, 1, 0), (800000, 1, 1)]
    assert folder.bests() == clean.bests() == [(DRUM, "真打", 850000, 3, 3, None)]
    assert folder.titles() == [DRUM] * 3


def test_the_other_score_type_keeps_its_values_but_not_the_crown(folder):
    folder.see(score_type="通常", score=500000, crown=1)
    chart = folder.see(crown=4)
    folder.record(replace(PLAY, score_type="通常", crown=3), DRUM)
    assert folder.updates() == [(500000, 1, 0)]
    undo_import(folder.path, chart)
    assert folder.updates() == [(500000, 1, 1)]
    [row] = folder.bests()
    assert row[1:5] == ("通常", 800000, 3, 1)


@pytest.mark.parametrize("kind", ["真打", "通常"])
def test_a_type_imported_from_scores_is_left_alone(folder, kind):
    chart = folder.see(crown=4)
    with closing(Store(folder.database)) as store:
        songs = [m for m in load_songs(folder.songs).songs if m.title == DRUM]
        store.import_bests(songs, [(songs[0], Best(0, 3, 600000, crown=2, score_type=kind))], [kind])
    before = folder.contents()
    if kind == "真打":
        with pytest.raises(InputError, match=r"scores\.tsv"):
            undo_import(folder.path, chart)
        assert folder.contents() == before
    else:
        undo_import(folder.path, chart)
        assert folder.bests() == [(DRUM, "通常", 600000, 2, 0, None)]


def test_nothing_changes_when_the_file_cannot_be_written(folder, monkeypatch):
    chart = folder.see()
    folder.record(PLAY, DRUM)
    before = folder.query("SELECT * FROM best"), folder.query("SELECT * FROM play"), folder.query("SELECT * FROM game_best")

    def fail(path, corrections):
        raise OSError("わざと")

    monkeypatch.setattr("donderfolio.adapters.naming.correct_plays", fail)
    with pytest.raises(InputError, match=r"plays\.tsv を変更できません.*わざと"):
        undo_import(folder.path, chart)
    assert before == (
        folder.query("SELECT * FROM best"), folder.query("SELECT * FROM play"), folder.query("SELECT * FROM game_best"))


def test_only_an_imported_value_can_be_undone(folder, tmp_path):
    folder.record(PLAY, DRUM)
    with pytest.raises(InputError, match="取り込んだ値がありません"):
        undo_import(folder.path, ImportedChart(1, 3, "真打"))
    with pytest.raises(InputError, match="記録がありません"):
        undo_import(tmp_path / "none", ImportedChart(1, 3, "真打"))


# ---- ここから下は GUI ----

def show(folder, monitor=None):
    return opened(monitor or FakeMonitor(), Form(str(folder.path), songs=str(folder.songs)))


def test_undoing_from_the_window(folder):
    folder.record(PLAY, FLUTE)
    folder.see()
    window = show(folder)
    titles = [row[0] for row in window.records.bests]
    window.actions.open_undo()
    assert window.undo is None and window.actions.best_menu() == []  # 選んでいない
    window.actions.select_best(titles.index(FLUTE))
    window.actions.open_undo()
    assert window.undo is None and not window.controls.undo
    *images, rename, delete = window.actions.best_menu()
    assert (rename.text, rename.enabled, delete.text, delete.enabled) == ("曲名を修正", False, "削除", False)
    assert row_menu_help([*images, rename, delete]).endswith("。「曲名を修正」「削除」は選べません: 取り込んだ値がありません")
    window.actions.select_best(titles.index(DRUM))
    delete = window.actions.best_menu()[-1]
    assert (delete.text, delete.enabled, delete.reason) == ("削除", True, "")
    before = folder.contents()
    delete.act()
    assert window.undo.summary == f"{DRUM}  架空の副題  おに  真打 900000  ゲームの王冠 フルコンボ"
    for words in ("削除されるもの: 選曲画面から取り込んだ", "「ゲームの王冠」", "残るもの: プレイ履歴"):
        assert words in window.undo.explanation
    assert folder.contents() == before and len(folder.bests()) == 2  # 尋ねただけ
    window.actions.undo_import()
    assert window.undo is None and [row[0] for row in window.records.bests] == [FLUTE]
    assert window.log[-1].endswith(f"取り込んだ値を削除: {DRUM}  おに  真打") and not window.controls.undo
    window.actions.undo_import()  # 続けて押しても 1 回だけ
    assert folder.titles() == [FLUTE]


def test_a_failure_is_shown_and_can_be_tried_again(folder, monkeypatch):
    folder.see()
    folder.record(PLAY, DRUM)
    window = show(folder)
    window.actions.select_best(0)
    window.actions.open_undo()
    with monkeypatch.context() as patch:
        patch.setattr("donderfolio.adapters.naming.correct_plays", lambda path, rows: (_ for _ in ()).throw(OSError("わざと")))
        window.actions.undo_import()
    assert window.undo and "わざと" in window.undo_message and "削除できません" in window.log[-1]
    window.actions.undo_import()
    assert window.undo is None and window.records.bests[0][5] == "800000" and folder.bests()[0][2] == 800000


def test_undoing_is_refused_while_monitoring(folder):
    folder.see()
    monitor = FakeMonitor()
    window = show(folder, monitor)
    window.actions.select_best(0)
    window.actions.open_undo()
    monitor.events = [StatusChanged(MonitorStatus.RUNNING)]
    window.tick()
    window.actions.undo_import()
    assert "監視中" in window.undo_message and len(folder.bests()) == 1
    *images, rename, delete = window.actions.best_menu()
    assert not rename.enabled and not delete.enabled
    assert row_menu_help([*images, rename, delete]).endswith("。「曲名を修正」「削除」は選べません: 監視中は修正・削除できません")


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_real_undo_dialog(folder):
    from donderfolio.adapters.gui.window import TkWindow

    folder.record(PLAY, FLUTE)
    folder.see()
    window = TkWindow()
    try:
        presenter = Presenter(window, FakeMonitor(), FakeDesktop(), lambda: datetime(2026, 1, 2), SimpleNamespace(),
                              FakeUpdates(), FakeInstaller())
        presenter.open(Form(str(folder.path), songs=str(folder.songs), updates_asked=True))
        window._bests._tabs.select(1)
        window._root.update()
        menu, table, states = window._row_menu, window._bests.table, []
        titles = [row[0] for row in table.rows]

        def popup(x, y):  # 本物は、閉じるまで戻らない
            last = menu.index("end")
            assert menu.entrycget(last, "label") == "削除"
            states.append(str(menu.entrycget(last, "state")))
            menu.invoke(last)

        def choose(title):
            table.event_generate("<Button-3>", x=10, y=table._line * (titles.index(title) + 1) + 3)

        menu.tk_popup = popup
        choose(FLUTE)
        assert states == ["disabled"] and window._undo_dialog is None
        choose(DRUM)
        assert states == ["disabled", "normal"] and table.selected == titles.index(DRUM)
        window._undo_dialog.cancel.invoke()
        assert not window._undo_dialog.is_open() and len(folder.bests()) == 2
        choose(DRUM)
        assert window._undo_dialog.undo.cget("text") == "削除"
        window.show_undo_message("だめ")
        assert window._undo_dialog.message.cget("text") == "だめ"
        window._undo_dialog.undo.invoke()
        assert not window._undo_dialog.is_open() and [row[0] for row in table.rows] == [FLUTE]
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける
    assert [row[0] for row in folder.bests()] == [FLUTE] and folder.titles() == [FLUTE]
