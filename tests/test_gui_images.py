"""一覧の行の右クリックのメニューと、リザルトの画像を開くこと。本物の SQLite で確かめ、画像は開かない。"""
import gc
import sys
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from donderfolio.adapters.gui import presenter as gui
from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.presenter import Presenter, row_menu_help
from donderfolio.adapters.gui.records import BEST_COLUMNS
from donderfolio.adapters.monitor import MonitorStatus, StatusChanged
from donderfolio.adapters.store import Store
from tests.test_gui import STAMP, FakeInstaller, FakeMonitor, FakeUpdates, opened
from tests.test_undo_import import PLAY, Imported
from tests.test_watch import FakeDesktop
from tests.test_watch_songs import DRUM, FLUTE

OPEN = "リザルト画像を開く"


@pytest.fixture
def folder(tmp_path):
    return Imported(tmp_path / "out")


class App:
    def __init__(self, folder):
        self.folder, self.images, self.monitor = folder, [], FakeMonitor()
        self.window = opened(
            self.monitor, Form(str(folder.path), songs=str(folder.songs)), open_image=self.images.append)
        self.actions = self.window.actions

    def press(self, menu, double_click):
        """画像の項目を押し、行をダブルクリックする。どちらでも同じ画像が開くことを確かめ、名前を返す。"""
        item = menu()[0]
        assert item.text == OPEN and item.enabled is (not item.reason) and item.reason in item.help
        if item.enabled:
            item.act()
        chosen, self.images[:] = list(self.images), []
        double_click()
        assert self.images == chosen
        self.images.clear()
        assert all(path.parent == self.folder.path / "shots" for path in chosen)
        return [path.stem for path in chosen]

    def play(self, index):
        self.actions.select_play(index)
        return self.press(self.actions.play_menu, self.actions.open_play_image)

    def best(self, score_type="真打"):
        """「おに」の自己ベストの行で確かめる。"""
        rows = [dict(zip(BEST_COLUMNS, row, strict=True)) for row in self.window.records.bests]
        [index] = [index for index, row in enumerate(rows)
                   if (row["曲名"], row["難易度"], row["スコアの種類"]) == (DRUM, "おに", score_type)]
        self.actions.select_best(index)
        return self.press(self.actions.best_menu, self.actions.open_best_image)


def test_the_image_of_the_chosen_play_is_opened(folder):
    first = folder.record(PLAY, DRUM, drawn="Drum gji")
    folder.record(PLAY, DRUM)
    last = folder.record(PLAY, FLUTE, drawn="FLUTE")
    app = App(folder)
    assert [app.play(index) for index in range(3)] == [[last.stamp], [], [first.stamp]]
    (folder.path / "shots" / f"{first.stamp}.png").unlink()  # 一覧を読んだ後に消しても分かる
    assert app.play(2) == []
    assert app.window.log == []


def test_images_are_looked_for_only_when_asked(folder, monkeypatch):
    folder.record(PLAY, DRUM, drawn="Drum gji")
    asked, find = [], gui.find_shot
    monkeypatch.setattr(gui, "find_shot", lambda *arguments: asked.append(1) or find(*arguments))
    app = App(folder)
    app.actions.reload_records()
    app.actions.select_play(0)
    assert asked == []
    app.actions.play_menu()
    assert asked == [1]


@pytest.mark.parametrize("shot", [
    "../secret.png", "shots/../../secret.png", "{outside}", "secret.png", "shots/../secret.png", "shots\\{stamp}.png",
    "shots/{stamp}.exe", "shots/", "", "shots/sub/{stamp}.png", "screenshots/{stamp}.png",
])
def test_nothing_outside_the_shots_is_opened(folder, shot):
    play = folder.record(PLAY, DRUM, drawn="Drum gji")
    outside = folder.path.parent / "secret.png"
    shots = folder.path / "shots"
    (shots / "sub").mkdir()
    (folder.path / "screenshots").mkdir()
    for path in (outside, folder.path / "secret.png", shots / f"{play.stamp}.exe", shots / "sub" / f"{play.stamp}.png",
                 folder.path / "screenshots" / f"{play.stamp}.png"):
        path.write_bytes(b"")
    app = App(folder)
    assert app.play(0) == app.best() == [play.stamp]
    with closing(Store(folder.database)) as store:
        store.set_shot(play.play_id, shot.format(outside=outside, stamp=play.stamp))
    app.actions.reload_records()
    assert app.play(0) == app.best() == []


def test_the_best_opens_the_oldest_image_left_of_the_same_score(folder):
    folder.record(replace(PLAY, score=700000), DRUM, drawn="Drum gji")
    folder.record(replace(PLAY, support=True), DRUM, drawn="Drum gji")  # 自己ベストの対象ではない
    folder.record(replace(PLAY, course=4), DRUM, drawn="Drum gji")
    folder.record(PLAY, FLUTE, drawn="FLUTE")
    folder.record(PLAY, DRUM)
    first = folder.record(PLAY, DRUM, drawn="Drum gji")
    second = folder.record(PLAY, DRUM, drawn="Drum gji")
    folder.record(replace(PLAY, score_type="通常"), DRUM)
    app = App(folder)
    assert app.best() == app.best() == [first.stamp]
    assert app.best("通常") == []  # もう一方の種類の画像では代えない
    (folder.path / "shots" / f"{first.stamp}.png").unlink()
    assert app.best() == [second.stamp]
    (folder.path / "shots" / f"{second.stamp}.png").unlink()
    assert app.best() == []  # 低いスコアの画像では代えない


def test_an_imported_best_has_no_image_unless_a_play_reached_it(folder):
    folder.record(PLAY, DRUM, drawn="Drum gji")
    folder.see()
    app = App(folder)
    assert app.window.records.bests[0][BEST_COLUMNS.index("スコア")] == "900000"
    assert app.best() == []
    reached = folder.record(replace(PLAY, score=900000), DRUM, drawn="Drum gji")
    app.actions.reload_records()
    assert app.best() == [reached.stamp]


def test_a_best_without_a_score_has_no_image(folder):
    folder.record(replace(PLAY, score=None), DRUM, drawn="Drum gji")
    assert App(folder).best() == []


def test_the_menu_names_the_chosen_play(folder):
    folder.record(PLAY, FLUTE)
    folder.record(PLAY, drawn="Drum gji")
    app = App(folder)
    assert app.actions.play_menu() == app.actions.best_menu() == app.actions.intro_menu() == []  # 選んでいない
    app.actions.open_play_image()
    app.actions.open_best_image()
    assert app.images == []
    app.actions.select_play(1)
    assert [item.text for item in app.actions.play_menu()] == [OPEN, "曲名を修正"]
    app.actions.play_menu()[1].act()
    assert app.window.naming.summary.endswith(FLUTE)
    app.actions.select_play(0)
    image, naming = app.actions.play_menu()
    assert (naming.text, naming.enabled) == ("曲名を入力", True) and row_menu_help([image, naming]) == ""
    naming.act()
    assert app.window.naming.heading == "曲名を入力" and app.window.naming.picture


def test_images_open_while_monitoring_but_naming_waits(folder):
    play = folder.record(PLAY, DRUM, drawn="Drum gji")
    app = App(folder)
    app.actions.select_play(0)
    app.monitor.events = [StatusChanged(MonitorStatus.RUNNING)]
    app.window.tick()
    assert app.play(0) == app.best() == [play.stamp]
    image, naming = app.actions.play_menu()
    assert not naming.enabled
    assert row_menu_help([image, naming]) == "「曲名を修正」は選べません: 監視中は曲名を入力できません"
    app.actions.reload_records()  # メニューを出している間に、結果が 1 件残った
    image.act()
    assert [path.stem for path in app.images] == [play.stamp]


def test_a_failure_to_open_is_explained(folder):
    def fail(path):
        raise OSError("わざと")

    folder.record(PLAY, DRUM, drawn="Drum gji")
    window = opened(FakeMonitor(), Form(str(folder.path)), open_image=fail)
    window.actions.select_play(0)
    window.actions.open_play_image()
    assert window.log == [f"{STAMP}リザルト画像を開けません: わざと"]
    window.actions.select_best(0)
    folder.database.unlink()
    assert not window.actions.best_menu()[0].enabled
    assert "リザルト画像を探せません" in window.log[-1]


@pytest.mark.parametrize("index", [6, 9, 11])  # 下の端の行。11 は最後の行
def test_the_row_pressed_first_is_opened_even_if_the_table_moves(index):
    """画面が無くても、表の判定だけを確かめる。Tk が知らせを届けるところは test_gui_table.py で確かめる。"""
    pytest.importorskip("tkinter")
    from donderfolio.adapters.gui.table import Table

    class Undrawn(Table):
        def __init__(self):  # Canvas は作らない
            self._line, self._rows, self._edges, self._columns = 20, [("架空の曲",)] * 12, [0, 100], []
            self._top, self._chosen, self._clicked, self._dragged = index - 6, None, None, None
            self.on_select = self._report = lambda *arguments: None
            self.handlers = {}

        def bind(self, name, handler):
            self.handlers[name] = handler

        def winfo_height(self):
            return 150  # 見出しと 6 行と、途中までの 1 行

        def canvasx(self, x):
            return x

        def focus_set(self):
            pass

        def _draw(self):
            pass

    table, opened = Undrawn(), []
    table.open_on_double_click(lambda: opened.append(table.selected))
    first, second, third = table._pressed, table.handlers["<Double-Button-1>"], table.handlers["<Triple-Button-1>"]
    bottom, head, edge = (SimpleNamespace(x=x, y=y) for x, y in ((10, 145), (10, 5), (100, 5)))
    first(bottom)
    assert table._top == index - 5 and table.selected == index  # 同じ所に、次の行が来た
    second(bottom)
    assert opened == [index] and table.selected == index
    third(bottom)
    for place in (head, edge):
        first(place)
        second(place)
    first(bottom)
    second(head)  # 境目をまたいだ
    assert opened == [index]


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_the_real_menu(folder):
    from donderfolio.adapters.gui.window import TkWindow

    play = folder.record(PLAY, DRUM, drawn="Drum gji")
    folder.record(PLAY, FLUTE)
    window, desktop = TkWindow(), FakeDesktop()
    try:
        presenter = Presenter(window, FakeMonitor(), desktop, lambda: datetime(2026, 1, 2), SimpleNamespace(),
                              FakeUpdates(), FakeInstaller())
        presenter.open(Form(str(folder.path), songs=str(folder.songs), updates_asked=True))
        window._plays._tabs.select(2)
        window._root.update()
        menu, table, seen = window._row_menu, window._plays.table, []

        def popup(x, y, explain=window._explain_row_item, choice=window.help.choice):  # 本物は、閉じるまで戻らない
            explain("none")
            seen.append(([(menu.entrycget(index, "label"), str(menu.entrycget(index, "state")))
                          for index in range(menu.index("end") + 1)], table.selected, choice.text()))
            explain("1")
            assert choice.text().startswith("選んだ記録の曲名を")
            if len(seen) == 2:
                menu.invoke(0)

        menu.tk_popup = popup
        for line in (1, 2, 0, 3):  # 0 は見出し、3 は行の無い所
            table.event_generate("<Button-3>", x=10, y=table._line * line + 3)
        assert seen == [
            ([(OPEN, "disabled"), ("曲名を修正", "normal")], 0, f"「{OPEN}」は選べません: この記録の画像がありません"),
            ([(OPEN, "normal"), ("曲名を修正", "normal")], 1, "")]
        assert [path.stem for path in desktop.images] == [play.stamp] and window.help.choice.text() == ""
        window._explain_row_item("0")  # 閉じた後に届いた知らせ
        assert window.help.choice.text() == ""
        for _ in range(2):
            table.event_generate("<Button-1>", x=10, y=table._line * 2 + 3)
            table.event_generate("<ButtonRelease-1>", x=10, y=table._line * 2 + 3)
        assert [path.stem for path in desktop.images] == [play.stamp] * 2
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける
