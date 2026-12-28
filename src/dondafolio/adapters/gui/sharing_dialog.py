"""教えた曲名のデータを送る前に、中身を見せるダイアログ。tkinter の部品を並べ、値を渡すだけ。"""
import tkinter
from tkinter import ttk

from .browser_mark import BrowserMark
from .dialog import PAD, Dialog
from .presenter import Actions, SharingView

WRAP = 560


class SharingDialog(Dialog):
    def __init__(self, parent: tkinter.Misc, view: SharingView, actions: Actions) -> None:
        super().__init__(parent, "曲名認識の改善に協力する")
        page = self.page
        ttk.Label(page, text=view.explanation, wraplength=WRAP).pack(anchor="w", padx=PAD, pady=PAD)
        ttk.Label(page, text=view.summary).pack(anchor="w", padx=PAD, pady=PAD)
        self.open_form, self.cancel = self.add_buttons(
            ("フォームを開く", actions.open_sharing_form), ("キャンセル", lambda: None))
        self._mark = BrowserMark(self.window)
        self._mark.put_on(self.open_form)
        frame = ttk.Frame(page)
        frame.pack(fill="both", expand=True, padx=PAD, pady=PAD)
        # 送る文を、そのまま見せる
        self.text = tkinter.Text(frame, width=70, height=min(12, view.text.count("\n") + 2), wrap="none")
        self.text.insert("end", view.text)
        self.text.configure(state="disabled")
        bar = ttk.Scrollbar(frame, command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.show(parent)
