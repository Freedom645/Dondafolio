"""取り込んだ自己ベストを取り消す前に、確かめるダイアログ。tkinter の部品を並べ、値を渡すだけ。"""
import tkinter
from tkinter import ttk

from .dialog import PAD, Dialog
from .presenter import Actions, UndoView

WRAP = 480


class UndoDialog(Dialog):
    def __init__(self, parent: tkinter.Misc, view: UndoView, actions: Actions) -> None:
        super().__init__(parent, "取り込んだ値を取り消す")
        for text in (view.summary, view.explanation):
            ttk.Label(self.page, text=text, wraplength=WRAP).pack(anchor="w", padx=PAD, pady=PAD)
        buttons = ttk.Frame(self.page)
        buttons.pack(side="bottom", anchor="e")
        self.undo = ttk.Button(buttons, text="取り消す", command=actions.undo_import)
        self.cancel = ttk.Button(buttons, text="キャンセル", command=self.close)
        for button in (self.undo, self.cancel):
            button.pack(side="left", padx=PAD, pady=PAD)
        self.message = ttk.Label(self.page, wraplength=WRAP)
        self.message.pack(side="bottom", anchor="w", padx=PAD)
        self.show(parent)
