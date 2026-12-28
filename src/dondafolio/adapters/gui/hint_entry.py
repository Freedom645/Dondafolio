"""空のときに、薄い字で説明を出す入力欄。Tk 8.6 の ttk.Entry には、この機能が無い。"""
import tkinter
from tkinter import ttk


class HintEntry(ttk.Entry):
    """薄い字は欄に重ねたラベルで、value には入れない。値として読まれることも、保存されることも無い。"""

    def __init__(self, parent: tkinter.Misc, value: tkinter.StringVar, hint: str) -> None:
        super().__init__(parent, textvariable=value)
        self._value = value
        self.hint = tkinter.Label(
            self, text=hint, font="TkTextFont", foreground="#767676", cursor="xterm", borderwidth=0, padx=0, pady=0,
            background=ttk.Style(self).lookup("TEntry", "fieldbackground") or "white")
        self.hint.bind("<Button-1>", lambda event: self.focus_set())  # 薄い字の上を押しても、欄に入力できる
        value.trace_add("write", lambda *_: self._show_hint())
        self._show_hint()

    def _show_hint(self) -> None:
        if self._value.get():
            self.hint.place_forget()
        else:
            self.hint.place(x=6, rely=0.5, anchor="w")  # 左の端に、入力する位置を示す線が見えるようにする
