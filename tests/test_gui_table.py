"""見えている行だけを描く表。"""
import gc
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")


@pytest.fixture
def table():
    import tkinter

    from donderfolio.adapters.gui.table import Column, Table

    root = tkinter.Tk()
    made = Table(root, [Column("曲名", 100, True), Column("値", 80, False)])
    made.pack(fill="both", expand=True)
    root.geometry("150x200")
    root.update()
    yield made
    root.destroy()
    del made, root
    gc.collect()  # Tcl は作ったスレッドで片付ける


def shown(table):
    return [table.itemcget(cells[1], "text") for cells in table._pool if table.itemcget(cells[1], "text")]


def numbered(count):
    return [("架空の曲", str(index)) for index in range(count)]


def click(table, x, y):
    table.event_generate("<Button-1>", x=x, y=y)
    table.event_generate("<ButtonRelease-1>", x=x, y=y)


def test_only_visible_rows_are_drawn(table):
    table.show(numbered(1000))
    assert shown(table)[0] == "0" and len(table._pool) < 20
    table.yview("moveto", "1.0")
    assert table.yview()[1] == 1.0 and "999" in shown(table)
    table.yview("scroll", "-1", "units")
    assert table.yview()[1] < 1.0


def test_every_row_can_be_reached_after_resizing(table):
    table.show(numbered(30))
    table.yview("moveto", "1.0")
    table.master.geometry("150x420")
    table.master.update()
    assert table.yview()[1] == 1.0 and shown(table)[-1] == "29"
    assert table.xview()[1] < 1.0  # 横にはみ出した列へ動かせる


def test_new_rows_keep_the_position_and_drop_the_selection(table):
    table.show(numbered(100))
    table.select(50)
    top = table.yview()[0]
    assert top > 0
    table.show(numbered(100))
    assert table.yview()[0] == top and table.selected is None
    table.show(numbered(1))
    assert shown(table) == ["0"] and table.yview() == (0, 1.0)


def test_rows_are_chosen_with_the_mouse_and_the_keys(table):
    told = []
    table.on_select = told.append
    table.show(numbered(3))
    click(table, 10, table._line * 2 + 3)
    click(table, 10, table._line * 5)  # 行の無いところ
    table.focus_force()
    table.update()
    for key in ("Down", "Down", "Home", "End"):
        table.event_generate(f"<{key}>")
    assert told == [1, 2, 2, 0, 2]


def test_the_wheel_adds_up_small_turns(table):
    table.show(numbered(100))
    for _ in range(4):
        table.event_generate("<MouseWheel>", delta=-30)
    assert shown(table)[0] == "3"


def test_a_column_is_widened_by_its_edge(table):
    table.show([("とても長い架空の曲名のうた", "1")])
    first = table._pool[0][0]
    assert table.itemcget(first, "text").endswith("…")
    table.event_generate("<Button-1>", x=100, y=5)
    table.event_generate("<B1-Motion>", x=400, y=5)
    table.event_generate("<ButtonRelease-1>", x=400, y=5)
    assert table.itemcget(first, "text") == "とても長い架空の曲名のうた" and table.selected is None
