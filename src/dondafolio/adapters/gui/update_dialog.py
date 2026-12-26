"""更新のダイアログ。tkinter の部品を並べ、押されたことを知らせるだけ。"""
import tkinter
from tkinter import ttk

from ...domain.release import Release, Version
from .dialog import PAD, Dialog
from .presenter import Actions

QUESTION = "起動したときに、新しいバージョンがあるか確認しますか？"
EXPLANATION = (
    "GitHub に最新バージョンを問い合わせます。記録や画像は送りません。\n"
    "この選択は、後から「設定」で変更できます。"
)


class UpdateQuestion(Dialog):
    """起動時に確認してよいかを尋ねる。答えずに閉じたら、何も知らせない。"""

    def __init__(self, parent: tkinter.Misc, actions: Actions) -> None:
        super().__init__(parent, "更新の確認")
        ttk.Label(self.page, text=QUESTION).pack(anchor="w", padx=PAD, pady=PAD)
        ttk.Label(self.page, text=EXPLANATION).pack(anchor="w", padx=PAD, pady=PAD)
        self.yes, self.no = self.add_buttons(
            ("確認する", lambda: actions.answer_about_updates(True)),
            ("確認しない", lambda: actions.answer_about_updates(False)))
        self.show(parent)


class UpdateDialog(Dialog):
    """新しいバージョンと変更点を見せる。"""

    def __init__(self, parent: tkinter.Misc, release: Release, current: Version | None, actions: Actions) -> None:
        super().__init__(parent, "新しいバージョン")
        trial = "（試用版）" if release.trial else ""
        self.heading = ttk.Label(
            self.page, text=f"新しいバージョン {release.version}{trial}があります。現在のバージョンは {current} です。")
        self.heading.pack(anchor="w", padx=PAD, pady=PAD)
        ttk.Label(self.page, text="変更点").pack(anchor="w", padx=PAD)
        frame = ttk.Frame(self.page)
        self.later, self.skip, self.download = self.add_buttons(
            ("後で", lambda: None),
            ("このバージョンをスキップ", lambda: actions.skip_update(release.version)),
            ("ダウンロードページを開く", lambda: actions.open_release(release.version)))
        frame.pack(fill="both", expand=True, padx=PAD, pady=PAD)
        self.notes = tkinter.Text(frame, width=70, height=14, wrap="word")
        bar = ttk.Scrollbar(frame, command=self.notes.yview)
        self.notes.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.notes.pack(side="left", fill="both", expand=True)
        self.notes.insert("1.0", "\n".join(release.notes.splitlines()).strip() or "（記載なし）")
        self.notes.configure(state="disabled")
        self.show(parent)
