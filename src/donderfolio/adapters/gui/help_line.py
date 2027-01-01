"""ウィンドウの下の、1 行か 2 行のヘルプ欄。何を出すかは HelpChoice と、渡された関数が決める。"""
import tkinter
from collections.abc import Callable
from tkinter import font, ttk

from .presenter import Describe, HelpChoice
from .table import shorten

NOT_AT_START = "、。」）…ー"  # 行の初めに置かない字


class HelpLine(tkinter.Label):
    """大きさは字によらず変わらない。ttk.Label では、高さを行の数で決められない。"""

    def __init__(self, parent: tkinter.Misc, lines: int = 1) -> None:
        super().__init__(parent, width=1, height=lines, anchor="nw", justify="left", borderwidth=0, padx=0, pady=0, font="TkDefaultFont")
        self._lines = lines
        self._font = font.nametofont("TkDefaultFont", parent)
        self.choice = HelpChoice()
        # 説明を付けた部品と、タブの並び。付け忘れをテストで見つける
        self.attached: dict[str, Describe] = {}
        self.attached_tabs: dict[str, Callable[[int], str]] = {}
        self.bind("<Configure>", lambda event: self.refresh())

    def refresh(self) -> None:
        """今の様子に合った文にする。押せるかが変わったときにも呼ぶ。"""
        self.configure(text=wrap(self.choice.text(), self._lines, self.winfo_width(), self._font.measure))

    def show(self, kind: str, owner: str, describe: Describe) -> None:
        self.choice.show(kind, owner, describe)
        self.refresh()

    def hide(self, kind: str, owner: str | None = None) -> None:
        self.choice.hide(kind, owner)
        self.refresh()

    def attach(self, widget: tkinter.Misc, describe: Describe) -> None:
        """widget と、今ある中の部品にカーソルを当てるか、Tab キーで選んだときに出す。"""
        owner = str(widget)
        self.attached[owner] = describe
        widget.bind("<Enter>", lambda event: self.show("pointer", owner, describe), add="+")
        self._attach_ends(widget, owner)
        # マウスで押しても選ばれるが、<<TraverseIn>> はキーボードで選んだときだけ届く
        widget.bind("<<TraverseIn>>", lambda event: self.show("keyboard", owner, describe), add="+")
        for child in widget.winfo_children():
            self.attach(child, describe)

    def attach_tabs(self, tabs: ttk.Notebook, describe: Callable[[int], str]) -> None:
        """describe には、タブの左からの位置を渡す。"""
        owner = str(tabs)
        self.attached_tabs[owner] = describe

        def point(event: tkinter.Event) -> None:
            if (index := _tab_at(tabs, event.x, event.y)) is None:
                self.hide("pointer", owner)
            else:
                self.show("pointer", owner, lambda: describe(index))

        def choose(event: tkinter.Event) -> None:
            self.show("keyboard", owner, lambda: describe(tabs.index("current")))

        for name in ("<Enter>", "<Motion>"):
            tabs.bind(name, point, add="+")
        for name in ("<<TraverseIn>>", "<Key>"):  # マウスで選んだ後に、矢印のキーで切り替えることもある
            tabs.bind(name, choose, add="+")
        tabs.bind("<<NotebookTabChanged>>", lambda event: self.refresh(), add="+")
        self._attach_ends(tabs, owner)

    def _attach_ends(self, widget: tkinter.Misc, owner: str) -> None:
        widget.bind("<Leave>", lambda event: self.hide("pointer", owner), add="+")
        widget.bind("<FocusOut>", lambda event: self.hide("keyboard", owner), add="+")


def wrap(text: str, lines: int, room: int, measure: Callable[[str], int]) -> str:
    """room に入る字数ごとに改行する。lines 行に入らなければ、最後の行の終わりを「…」にする。"""
    shown = []
    while len(shown) < lines - 1 and measure(text) > room:
        size = 1
        while measure(text[:size + 1]) <= room:
            size += 1
        while size > 1 and text[size] in NOT_AT_START:
            size -= 1
        shown.append(text[:size])
        text = text[size:]
    return "\n".join([*shown, shorten(text, room, measure)])


def _tab_at(tabs: ttk.Notebook, x: int, y: int) -> int | None:
    try:
        found = str(tabs.tk.call(tabs, "index", f"@{x},{y}"))  # Notebook.index は、タブの外で失敗する
    except tkinter.TclError:
        return None
    return int(found) if found.isdigit() else None
