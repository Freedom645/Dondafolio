"""曲名を入力するか、変更するダイアログ。tkinter の部品を並べ、値を渡すだけ。"""
import base64
import tkinter
from collections.abc import Sequence
from tkinter import ttk

from .dialog import PAD, Dialog
from .presenter import Actions, NamingView

WRAP = 640


class NamingDialog(Dialog):
    def __init__(self, parent: tkinter.Misc, view: NamingView, actions: Actions) -> None:
        super().__init__(parent, view.heading)
        page = self.page
        ttk.Label(page, text=view.summary).pack(anchor="w", padx=PAD, pady=PAD)
        self.picture: tkinter.PhotoImage | None = None  # 持っていないと、表示が消える
        if view.picture:
            self.picture = tkinter.PhotoImage(master=self.window, data=base64.b64encode(view.picture))
            ttk.Label(page, image=self.picture).pack(anchor="w", padx=PAD, pady=PAD)
        ttk.Label(page, text=view.explanation, wraplength=WRAP).pack(anchor="w", padx=PAD, pady=PAD)

        row = ttk.Frame(page)
        row.pack(fill="x")
        ttk.Label(row, text="検索").pack(side="left", padx=PAD, pady=PAD)
        self.text = tkinter.StringVar(self.window)
        entry = ttk.Entry(row, textvariable=self.text)
        entry.pack(side="left", fill="x", expand=True, padx=PAD, pady=PAD)
        self.text.trace_add("write", lambda *_: actions.search_titles(self.text.get()))

        buttons = ttk.Frame(page)
        buttons.pack(side="bottom", anchor="e")
        self.save = ttk.Button(buttons, text="記録", command=lambda: actions.name_play(self.chosen()))
        self.cancel = ttk.Button(buttons, text="キャンセル", command=self.close)
        for button in (self.save, self.cancel):
            button.pack(side="left", padx=PAD, pady=PAD)
        self.message = ttk.Label(page, wraplength=WRAP)
        self.message.pack(side="bottom", anchor="w", padx=PAD)

        frame = ttk.Frame(page)
        frame.pack(fill="both", expand=True, padx=PAD, pady=PAD)
        # ほかの欄で字を選んでも、選んだ曲名が外れないようにする
        self.choices = tkinter.Listbox(frame, height=12, exportselection=False)
        bar = ttk.Scrollbar(frame, command=self.choices.yview)
        self.choices.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.choices.pack(side="left", fill="both", expand=True)
        self.show_choices(view.titles)
        self.show(parent)
        entry.focus_set()

    def show_choices(self, titles: Sequence[str]) -> None:
        """一覧を入れ替える。選んでいた曲名が残っていれば、選んだままにする。"""
        chosen = self.chosen()
        self._titles = list(titles)
        self.choices.delete(0, "end")
        self.choices.insert("end", *titles)
        if chosen in titles:
            index = self._titles.index(chosen)
            self.choices.selection_set(index)
            self.choices.see(index)

    def chosen(self) -> str | None:
        selected = self.choices.curselection()
        return self._titles[selected[0]] if selected else None
