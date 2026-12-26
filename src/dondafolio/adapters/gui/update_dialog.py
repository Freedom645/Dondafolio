"""更新のダイアログ。tkinter の部品を並べ、押されたことを知らせるだけ。"""
import tkinter
from collections.abc import Callable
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
    """新しいバージョンと変更点を見せる。更新を始めたら、その進み具合も出す。"""

    def __init__(
        self, parent: tkinter.Misc, release: Release, current: Version | None, installable: bool, actions: Actions,
    ) -> None:
        """installable なら「更新」で入れ替える。そうでなければ、ダウンロードページを開くだけ。"""
        super().__init__(parent, "新しいバージョン")
        self._release = release
        self._actions = actions
        self._dismissed: Callable[[], None] | None = None  # 閉じる操作を、閉じる代わりに知らせる先
        trial = "（試用版）" if release.trial else ""
        self.heading = ttk.Label(
            self.page, text=f"新しいバージョン {release.version}{trial}があります。現在のバージョンは {current} です。")
        self.heading.pack(anchor="w", padx=PAD, pady=PAD)
        ttk.Label(self.page, text="変更点").pack(anchor="w", padx=PAD)
        self.message = ttk.Label(self.page, wraplength=500)
        self._row = ttk.Frame(self.page)
        self._row.pack(side="bottom", anchor="e")
        self.message.pack(side="bottom", anchor="w", padx=PAD)
        frame = ttk.Frame(self.page)
        frame.pack(fill="both", expand=True, padx=PAD, pady=PAD)
        self.notes = tkinter.Text(frame, width=70, height=14, wrap="word")
        bar = ttk.Scrollbar(frame, command=self.notes.yview)
        self.notes.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.notes.pack(side="left", fill="both", expand=True)
        self.notes.insert("1.0", "\n".join(release.notes.splitlines()).strip() or "（記載なし）")
        self.notes.configure(state="disabled")

        main = ("更新", self._install) if installable else self._download()
        self.later, self.skip, self.main = self._offer(
            ("後で", self.close), ("このバージョンをスキップ", self._closing(lambda: actions.skip_update(release.version))), main)
        self.show(parent)

    def show_progress(self, text: str) -> None:
        self.message.configure(text=text)

    def show_failure(self, text: str) -> None:
        """自分でダウンロードする道を残す。"""
        self._dismissed = None
        self.message.configure(text=text)
        self.later, self.main = self._offer(("閉じる", self.close), self._download())

    def dismiss(self) -> None:
        (self._dismissed or self.close)()

    def _install(self) -> None:
        self._dismissed = self._cancel
        [self.cancel] = self._offer(("キャンセル", self._cancel))
        self._actions.install_update(self._release)

    def _cancel(self) -> None:
        self.cancel.state(["disabled"])
        self.message.configure(text="キャンセルしています…")
        self._actions.cancel_update()

    def _download(self) -> tuple[str, Callable[[], None]]:
        return "ダウンロードページを開く", self._closing(lambda: self._actions.open_release(self._release.version))

    def _closing(self, act: Callable[[], object]) -> Callable[[], None]:
        def run() -> None:
            self.close()
            act()

        return run

    def _offer(self, *buttons: tuple[str, Callable[[], None]]) -> list[ttk.Button]:
        """ボタンを入れ替える。"""
        for button in self._row.winfo_children():
            button.destroy()
        made = [ttk.Button(self._row, text=text, command=act) for text, act in buttons]
        for button in made:
            button.pack(side="left", padx=PAD, pady=PAD)
        return made
