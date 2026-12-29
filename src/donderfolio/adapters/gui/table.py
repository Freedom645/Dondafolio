"""行の多い表。見えている行だけを Canvas に描く。

ttk.Treeview は、見えているマスを描き直すだけで 0.1 秒前後かかり、動かすと目に見えて引っかかる。
"""
import tkinter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from tkinter import font, ttk

MARGIN = 6  # マスの端から字まで
EDGE = 4  # 見出しの境目をつかめる幅
NARROWEST = 30
WHEEL_NOTCH = 120  # ホイール 1 目盛りの delta
WHEEL_ROWS = 3
WHEEL_PIXELS = 60


@dataclass
class Column:
    name: str
    width: int
    left_aligned: bool


def shorten(text: str, room: int, measure: Callable[[str], int]) -> str:
    """room に入らなければ、終わりを「…」にする。measure は字の幅を測る。"""
    if measure(text) <= room:
        return text
    short, long = 0, len(text)  # 入る字数を挟み込む
    while long - short > 1:
        middle = (short + long) // 2
        if measure(text[:middle] + "…") <= room:
            short = middle
        else:
            long = middle
    return text[:short] + "…"


class Table(tkinter.Canvas):
    """縦は行の単位で、横は画素の単位で動く。"""

    def __init__(self, parent: tkinter.Misc, columns: Sequence[Column]) -> None:
        style = ttk.Style(parent)
        super().__init__(
            parent, width=200, height=100, highlightthickness=0, takefocus=True, xscrollincrement=1,
            background=style.lookup("Treeview", "background") or "white")
        self._colors = {
            False: style.lookup("Treeview", "foreground") or "black",
            True: style.lookup("Treeview", "foreground", ("selected",)) or "white",
        }
        self._columns = list(columns)
        self._font = font.nametofont("TkDefaultFont", parent)
        self._line = self._font.metrics("linespace") + 6
        self._rows: list[Sequence[str]] = []
        self._chosen: int | None = None
        self._top = 0  # 一番上に見えている行
        self._pool: list[list[int]] = []  # 見えている行ごとの、マスの字
        self._drawn: list[list[tuple[str, bool] | None]] = []  # いま描いてあるもの。同じなら触らない
        self._fitted: dict[tuple[str, int], str] = {}
        self._report: Callable[[float, float], object] = lambda first, last: None
        self.on_select: Callable[[int], object] = lambda index: None  # 行を選んだことを知らせる先
        self._dragged: tuple[int, float] | None = None  # 幅を変えている列と、その左端
        self._turned = 0  # 1 行に満たないホイールの動き
        self._clicked: int | None = None  # 最後に押した行。行の無い所なら None

        self._band = self.create_rectangle(
            0, 0, 0, 0, width=0, state="hidden",
            fill=style.lookup("Treeview", "background", ("selected",)) or "#0078d7")
        self._rule = self.create_line(0, self._line, 0, self._line, fill="#d0d0d0")
        self._heads = [
            (self.create_text(0, 0, text=column.name, font=self._font, fill=self._colors[False]),
             self.create_line(0, 0, 0, 0, fill="#d0d0d0"))
            for column in self._columns
        ]
        self._place_columns()

        self.bind("<Configure>", lambda event: self._resized())
        self.bind("<Button-1>", self._pressed)
        self.bind("<B1-Motion>", self._moved)
        self.bind("<ButtonRelease-1>", lambda event: self._released())
        self.bind("<Motion>", self._pointed)
        self.bind("<MouseWheel>", self._wheeled)
        self.bind("<Shift-MouseWheel>", lambda event: self.xview_scroll(-event.delta * WHEEL_PIXELS // WHEEL_NOTCH, "units"))
        for key, step in (("Up", lambda: -1), ("Down", lambda: 1), ("Prior", lambda: -self._page()), ("Next", self._page),
                          ("Home", lambda: -len(self._rows)), ("End", lambda: len(self._rows))):
            self.bind(f"<{key}>", lambda event, step=step: self._step(step()))
        for key, distance in (("Left", -WHEEL_PIXELS), ("Right", WHEEL_PIXELS)):
            self.bind(f"<{key}>", lambda event, distance=distance: self.xview_scroll(distance, "units"))

    # 中身と選択

    @property
    def rows(self) -> Sequence[Sequence[str]]:
        return tuple(self._rows)

    @property
    def selected(self) -> int | None:
        """選んでいる行の、上からの位置。"""
        return self._chosen

    def show(self, rows: Sequence[Sequence[str]]) -> None:
        """入れ替える。見ている位置は保ち、選択は消す。"""
        self._rows = list(rows)
        self._chosen = None
        self._fitted.clear()
        self._scroll_to(self._top)

    def select(self, index: int) -> None:
        """選び、見える位置まで動かして、on_select に知らせる。"""
        self._chosen = index
        self.see(index)
        self.on_select(index)

    def see(self, index: int) -> None:
        self._scroll_to(min(max(self._top, index - self._page() + 1), index))

    def open_on_double_click(self, act: Callable[[], object]) -> None:
        """行をダブルクリックしたら、その行を選んだまま act を呼ぶ。"""
        def pressed_again(event: tkinter.Event) -> None:
            # 1 回目で表が動くと、同じ所に別の行が来る。2 回目の位置ではなく、1 回目に押した行を使う
            if event.y >= self._line and self._clicked is not None and self._clicked == self._chosen:
                act()
            else:
                self._pressed(event)

        self.bind("<Double-Button-1>", pressed_again)
        self.bind("<Triple-Button-1>", self._pressed)  # 無いと、3 回目からも <Double-Button-1> になる

    def ask_on_right_click(self, act: Callable[[int, int], object]) -> None:
        """行を右クリックしたら、その行を選んでから、画面の上の位置を渡して act を呼ぶ。"""
        def asked(event: tkinter.Event) -> None:
            if (index := self._row_at(event)) is not None:
                self.focus_set()
                self.select(index)
                act(event.x_root, event.y_root)

        self.bind("<Button-3>", asked)

    # 縦のスクロールバーとのやり取り。Canvas のものを置き換える

    def report_yview(self, report: Callable[[float, float], object]) -> None:
        self._report = report

    def yview(self, *how: str) -> tuple[float, float]:
        if how and how[0] == "moveto":
            self._scroll_to(round(float(how[1]) * len(self._rows)))
        elif how:
            self._scroll_to(self._top + int(how[1]) * (self._page() if how[2].startswith("page") else 1))
        total = max(1, len(self._rows))
        return self._top / total, min(1.0, (self._top + self._page()) / total)

    def yview_moveto(self, fraction: float) -> None:
        self.yview("moveto", str(fraction))

    def yview_scroll(self, number: int, what: str) -> None:
        self.yview("scroll", str(number), what)

    def _page(self) -> int:
        """すべてが見えている行の数。"""
        return max(1, self.winfo_height() // self._line - 1)

    def _scroll_to(self, top: int) -> None:
        self._top = max(0, min(top, len(self._rows) - self._page()))
        self._draw()
        self._report(*self.yview())

    # 描く

    def _place_columns(self) -> None:
        """見出しと列の位置を合わせる。"""
        self._edges = [0]
        for column, (text, line) in zip(self._columns, self._heads, strict=True):
            left = self._edges[-1]
            self._edges.append(right := left + column.width)
            self._place(text, column, left, 0)
            self.itemconfigure(text, text=self._fit(column.name, column.width))
            self.coords(line, right, 0, right, self._line)
        for index, cells in enumerate(self._pool):
            self._place_row(index, cells)
        self._resized()

    def _place(self, item: int, column: Column, left: int, top: int) -> None:
        x = left + MARGIN if column.left_aligned else left + column.width - MARGIN
        self.coords(item, x, top + self._line // 2)
        self.itemconfigure(item, anchor="w" if column.left_aligned else "e")

    def _place_row(self, index: int, cells: list[int]) -> None:
        for column, left, item in zip(self._columns, self._edges, cells, strict=False):
            self._place(item, column, left, (index + 1) * self._line)

    def _resized(self) -> None:
        self._width = max(self._edges[-1], self.winfo_width())
        self.configure(scrollregion=(0, 0, self._edges[-1], self.winfo_height()))
        self.coords(self._rule, 0, self._line, self._width, self._line)
        while len(self._pool) * self._line < self.winfo_height():
            cells = [self.create_text(0, 0, font=self._font) for _ in self._columns]
            self._place_row(len(self._pool), cells)
            self._pool.append(cells)
            self._drawn.append([None] * len(cells))
        self._scroll_to(self._top)

    def _draw(self) -> None:
        for line, (cells, drawn) in enumerate(zip(self._pool, self._drawn, strict=True)):
            index = self._top + line
            row = self._rows[index] if index < len(self._rows) else [""] * len(cells)
            chosen = index == self._chosen
            for place, (item, value, column) in enumerate(zip(cells, row, self._columns, strict=True)):
                wanted = self._fit(value, column.width), chosen
                if drawn[place] != wanted:
                    self.itemconfigure(item, text=wanted[0], fill=self._colors[chosen])
                    drawn[place] = wanted
        shown = self._chosen is not None and self._chosen >= self._top
        if shown:
            top = (self._chosen - self._top + 1) * self._line
            self.coords(self._band, 0, top, self._width, top + self._line)
        self.itemconfigure(self._band, state="normal" if shown else "hidden")

    def _fit(self, text: str, width: int) -> str:
        """width に入らない字を「…」にする。"""
        if not text:
            return text
        if (known := self._fitted.get((text, width))) is not None:
            return known
        self._fitted[text, width] = fitted = shorten(text, width - MARGIN * 2, self._font.measure)
        return fitted

    # 利用者の操作

    def _edge_at(self, event: tkinter.Event) -> int | None:
        """つかめる境目の、左の列。"""
        if event.y >= self._line:
            return None
        x = self.canvasx(event.x)
        return next((index for index, edge in enumerate(self._edges[1:]) if abs(x - edge) <= EDGE), None)

    def _row_at(self, event: tkinter.Event) -> int | None:
        index = self._top + event.y // self._line - 1
        return index if event.y >= self._line and index < len(self._rows) else None

    def _pressed(self, event: tkinter.Event) -> None:
        self.focus_set()
        self._clicked = self._row_at(event)
        if (column := self._edge_at(event)) is not None:
            self._dragged = column, self._edges[column]
        elif self._clicked is not None:
            self.select(self._clicked)

    def _moved(self, event: tkinter.Event) -> None:
        if self._dragged:
            column, left = self._dragged
            self._columns[column].width = max(NARROWEST, int(self.canvasx(event.x) - left))
            self._place_columns()

    def _released(self) -> None:
        self._dragged = None
        self._fitted.clear()  # 途中の幅のものは、もう使わない

    def _pointed(self, event: tkinter.Event) -> None:
        self.configure(cursor="" if self._edge_at(event) is None else "sb_h_double_arrow")

    def _wheeled(self, event: tkinter.Event) -> None:
        self._turned -= event.delta * WHEEL_ROWS
        rows = int(self._turned / WHEEL_NOTCH)
        self._turned -= rows * WHEEL_NOTCH
        if rows:
            self._scroll_to(self._top + rows)

    def _step(self, distance: int) -> None:
        if self._rows:
            start = self._chosen if self._chosen is not None else -1 if distance > 0 else 0
            self.select(max(0, min(start + distance, len(self._rows) - 1)))
