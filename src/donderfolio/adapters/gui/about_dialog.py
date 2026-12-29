"""バージョン情報のダイアログ。tkinter の部品を並べ、値を渡すだけ。"""
import tkinter
from tkinter import ttk

from .browser_mark import BrowserMark
from .dialog import PAD, Dialog
from .presenter import AboutView, Actions


class AboutDialog(Dialog):
    def __init__(self, parent: tkinter.Misc, view: AboutView, actions: Actions) -> None:
        super().__init__(parent, "バージョン情報")
        self.notes, self.done = self.add_buttons(
            ("リリースノートを開く", actions.open_release_notes), ("閉じる", lambda: None))
        self._mark = BrowserMark(self.window)
        self._mark.put_on(self.notes)
        self.notes.state(["!disabled" if view.notes else "disabled"])
        for line in view.lines:
            ttk.Label(self.page, text=line).pack(anchor="w", padx=PAD, pady=PAD)
        self.show(parent)
