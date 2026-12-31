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


def test_a_double_click_opens_the_row_once(table):
    opened = []
    table.open_on_double_click(lambda: opened.append(table.selected))
    table.show(numbered(3))
    row = table._line * 2 + 3
    click(table, 10, row)
    assert opened == [] and table.selected == 1
    for _ in range(3):  # 続けて 4 回押しても 1 回だけ
        click(table, 10, row)
    assert opened == [1]


@pytest.mark.parametrize("index", [10, 11])  # 間の行と、最後の行
def test_a_double_click_on_a_partly_hidden_row_opens_that_row(table, index):
    """1 回目で表が動き、2 回目には同じ所に別の行がある。"""
    height = table._line * 7 + table._line // 2
    table.master.geometry(f"150x{height}")
    table.master.update()
    assert table.winfo_height() == height
    opened = []
    table.open_on_double_click(lambda: opened.append(table.selected))
    table.show(numbered(12))
    table.yview("moveto", str((index - 6) / 12))
    top, y = table._top, height - 2
    assert top + y // table._line - 1 == index
    click(table, 10, y)
    assert table._top == top + 1 and table.selected == index
    click(table, 10, y)
    assert opened == [index] and table.selected == index


def test_a_double_click_elsewhere_opens_nothing(table):
    opened = []
    table.open_on_double_click(lambda: opened.append(table.selected))
    table.show(numbered(3))
    table.select(0)
    for x, y in ((10, 5), (100, 5), (10, table._line * 5)):  # 見出し、境目、行の無い所
        click(table, x, y)
        click(table, x, y)
    click(table, 10, table._line * 2 + 3)
    table.show(numbered(3))  # 1 回目の後に行が入れ替わった
    click(table, 10, table._line * 2 + 3)
    assert opened == []


def test_a_right_click_chooses_the_row_first(table):
    asked = []
    table.ask_on_right_click(lambda x, y: asked.append((table.selected, x - table.winfo_rootx(), y - table.winfo_rooty())))
    table.show(numbered(3))
    table.select(0)
    for y in (table._line * 3 + 3, 5, table._line * 5):  # 行、見出し、行の無い所
        table.event_generate("<Button-3>", x=10, y=y, rootx=table.winfo_rootx() + 10, rooty=table.winfo_rooty() + y)
    assert asked == [(2, 10, table._line * 3 + 3)] and table.selected == 2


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


@pytest.fixture
def window():
    from donderfolio.adapters.gui.window import TkWindow

    made = TkWindow()
    yield made
    made.close()
    del made
    gc.collect()


def assert_aligned(shown):
    """表、スクロールバー、タブの中の端がそろい、ボタンがすべて見えている。"""
    from tkinter import ttk

    page, table = shown._page, shown.table
    page.update()
    bars = {str(bar.cget("orient")): bar for bar in page.winfo_children() if isinstance(bar, ttk.Scrollbar)}
    down, across = bars["vertical"], bars["horizontal"]
    assert table.winfo_ismapped() and table.winfo_x() == 0
    assert table.winfo_width() == down.winfo_x()
    assert down.winfo_width() == down.winfo_reqwidth()
    assert down.winfo_x() + down.winfo_width() == page.winfo_width()
    assert (across.winfo_x(), across.winfo_width()) == (table.winfo_x(), table.winfo_width())
    note_end = shown.note.winfo_rootx() + shown.note.winfo_width()
    for button in shown._buttons.winfo_children():
        assert button.winfo_ismapped() and button.winfo_width() >= button.winfo_reqwidth()
        assert note_end <= button.winfo_rootx()
        assert button.winfo_rootx() + button.winfo_width() <= page.winfo_rootx() + page.winfo_width()


@pytest.mark.parametrize("name", ["_bests", "_plays", "_intros", "_charts"])
def test_the_scrollbars_touch_the_table_and_the_edge_of_the_tab(window, name):
    shown = getattr(window, name)
    shown._tabs.select(shown._page)
    assert_aligned(shown)
    root, before = window._root, shown._page.winfo_width()
    width, height = root.winfo_width(), root.winfo_height()
    root.geometry(f"{width + 40}x{height}")  # 狭い画面（幅 1024）にも入る幅
    assert_aligned(shown)
    assert shown._page.winfo_width() == before + 40
    root.geometry(f"{width}x{height}")
    assert_aligned(shown)
    assert shown._page.winfo_width() == before
    shown.note.configure(text="とても長い架空の説明の文。" * 50)
    assert_aligned(shown)
    shown.add_button("後から足した、文言の長いボタン")
    assert_aligned(shown)
