"""更新のダイアログ。tkinter の部品を並べ、押されたことを知らせるだけ。"""
import tkinter
from collections.abc import Callable
from tkinter import font, ttk

from ...domain.release import Release, Version
from .browser_mark import BrowserMark
from .dialog import PAD, Dialog
from .markdown import DEEPEST, parse
from .presenter import Actions, SwitchView

QUESTION = "起動したときに、新しいバージョンがあるか確認しますか？"
EXPLANATION = (
    "GitHub に最新バージョンを問い合わせます。記録や画像は送りません。\n"
    "この選択は、後から「設定」で変更できます。"
)

DISABLED_TEXT = "#888888"
# ボタンの役割ごとの、ふだん、指したとき、押したときの色と、字の色
COLORS = {
    "Cancel": ("#e1e4e8", "#d0d5db", "#bcc3cb", "#24292f"),
    "Skip": ("#f6c65b", "#eeb63c", "#dda323", "#3d2c00"),
    "Main": ("#0b66c3", "#0957a7", "#07478a", "#ffffff"),
}


def add_button_styles(parent: tkinter.Misc) -> None:
    """Windows の標準のボタンは色を変えられないので、変えられる clam の部品で組む。"""
    style = ttk.Style(parent)
    if "Color.border" not in style.element_names():
        style.element_create("Color.border", "from", "clam", "Button.border")
    for name, (normal, over, pressed, text) in COLORS.items():
        name = f"{name}.TButton"
        style.layout(name, [("Color.border", {"sticky": "nswe", "border": "1", "children": [
            ("Button.focus", {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})]})])
        style.configure(
            name, background=normal, foreground=text, bordercolor=pressed, lightcolor=normal, darkcolor=normal,
            relief="flat", padding=(14, 5), anchor="center")
        shades = [("disabled", "#eeeeee"), ("pressed", pressed), ("active", over)]
        style.map(name, background=shades, lightcolor=shades, darkcolor=shades, foreground=[("disabled", DISABLED_TEXT)])


def show_markdown(field: tkinter.Text, source: str) -> None:
    base = font.nametofont("TkDefaultFont", field)
    family, size = base.actual("family"), abs(base.actual("size"))
    field.configure(font=base, spacing1=2, spacing3=2)
    for level, larger in ((1, 5), (2, 3), (3, 1)):
        field.tag_configure(f"heading{level}", font=(family, size + larger, "bold"), spacing1=8, spacing3=4)
    for depth in range(1, DEEPEST + 1):
        field.tag_configure(f"depth{depth}", lmargin1=depth * 16 - 8, lmargin2=depth * 16 + 4)
    field.tag_configure("code", background="#eceff2")
    field.tag_configure("bold", font=(family, size, "bold"))
    for number, line in enumerate(parse(source)):
        if number:
            field.insert("end", "\n")
        whole = [f"heading{min(line.heading, 3)}"] if line.heading else [f"depth{line.depth}"] if line.depth else []
        for span in line.spans:
            strong = ["bold"] if span.bold and not line.heading else []  # 見出しは、もともと太い
            field.insert("end", span.text, (*whole, *strong, *(["code"] if span.code else [])))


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


class UpdateCheckDialog(Dialog):
    """「更新を確認」の様子と結果。結果が出る前に閉じてもよい。"""

    def __init__(self, parent: tkinter.Misc, text: str) -> None:
        super().__init__(parent, "更新の確認")
        [self.done] = self.add_buttons(("閉じる", lambda: None))
        self.message = ttk.Label(self.page, text=text, width=50, wraplength=400)
        self.message.pack(anchor="w", padx=PAD, pady=PAD)
        self.show(parent)


class InstallDialog(Dialog):
    """入れ替えてよいかを尋ね、始めたら、その進み具合も出す。中身は、作る側が page に並べる。"""

    def __init__(
        self, parent: tkinter.Misc, title: str, release: Release, actions: Actions, start: Callable[[Release], None],
    ) -> None:
        """start は、入れ替えを始めるときに呼ぶ。"""
        super().__init__(parent, title)
        add_button_styles(self.window)
        self._mark = BrowserMark(self.window, COLORS["Main"][-1], DISABLED_TEXT)  # ボタンの字と同じ色
        self._release = release
        self._actions = actions
        self._start = start
        self._dismissed: Callable[[], None] | None = None  # 閉じる操作を、閉じる代わりに知らせる先
        self.message = ttk.Label(self.page, wraplength=500)
        self._row = ttk.Frame(self.page)
        self._row.pack(side="bottom", anchor="e")
        self.message.pack(side="bottom", anchor="w", padx=PAD)

    def show_progress(self, text: str) -> None:
        self.message.configure(text=text)

    def show_failure(self, text: str) -> None:
        """自分でダウンロードする道を残す。公開前の確認用には、知らせるためのページが無い。"""
        self._dismissed = None
        self.message.configure(text=text)
        close = ("閉じる", self.close, "Cancel")
        if self._release.version is None:
            [self.later] = self._offer(close)
            return
        self.later, self.main = self._offer(close, self._download())
        self._mark.put_on(self.main)

    def dismiss(self) -> None:
        (self._dismissed or self.close)()

    def _install(self) -> None:
        self._dismissed = self._cancel
        [self.cancel] = self._offer(("キャンセル", self._cancel, "Cancel"))
        self._start(self._release)

    def _cancel(self) -> None:
        self.cancel.state(["disabled"])
        self.message.configure(text="キャンセルしています…")
        self._actions.cancel_update()

    def _download(self) -> tuple[str, Callable[[], None], str]:
        return "ダウンロードページを開く", self._closing(lambda: self._actions.open_release(self._release.version)), "Main"

    def _closing(self, act: Callable[[], object]) -> Callable[[], None]:
        def run() -> None:
            self.close()
            act()

        return run

    def _offer(self, *buttons: tuple[str, Callable[[], None], str]) -> list[ttk.Button]:
        """ボタンを入れ替える。文字、押したときの動き、COLORS の役割の順に渡す。"""
        for button in self._row.winfo_children():
            button.destroy()
        made = [ttk.Button(self._row, text=text, command=act, style=f"{role}.TButton") for text, act, role in buttons]
        for button in made:
            button.pack(side="left", padx=PAD, pady=PAD)
        return made


class SwitchDialog(InstallDialog):
    """確認用への更新か、正式版に戻す前に、今と入れ替えた後、気をつけることを見せる。"""

    def __init__(self, parent: tkinter.Misc, view: SwitchView, actions: Actions) -> None:
        super().__init__(parent, view.title, view.release, actions, actions.switch_app)
        self.versions = ttk.Label(self.page, text=view.versions)
        self.explanation = ttk.Label(self.page, text=view.explanation, wraplength=500)
        for part in (self.versions, self.explanation):
            part.pack(anchor="w", padx=PAD, pady=PAD)
        self.later, self.main = self._offer(
            ("キャンセル", self.close, "Cancel"), ("入れ替える", self._install, "Main"))
        self.show(parent)


class UpdateDialog(InstallDialog):
    """新しいバージョンと変更点を見せる。"""

    def __init__(
        self, parent: tkinter.Misc, release: Release, current: Version | None, installable: bool, actions: Actions,
    ) -> None:
        """installable なら「更新」で入れ替える。そうでなければ、ダウンロードページを開くだけ。"""
        super().__init__(parent, "新しいバージョン", release, actions, actions.install_update)
        trial = "（試用版）" if release.trial else ""
        self.heading = ttk.Label(
            self.page, text=f"新しいバージョン {release.version}{trial}があります。現在のバージョンは {current} です。")
        self.heading.pack(anchor="w", padx=PAD, pady=PAD)
        ttk.Label(self.page, text="変更点").pack(anchor="w", padx=PAD)
        frame = ttk.Frame(self.page)
        frame.pack(fill="both", expand=True, padx=PAD, pady=PAD)
        self.notes = tkinter.Text(frame, width=70, height=14, wrap="char", padx=8, pady=4)
        bar = ttk.Scrollbar(frame, command=self.notes.yview)
        self.notes.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.notes.pack(side="left", fill="both", expand=True)
        show_markdown(self.notes, release.notes.strip() or "（記載なし）")
        self.notes.configure(state="disabled")

        main = ("更新", self._install, "Main") if installable else self._download()
        self.later, self.skip, self.main = self._offer(
            ("キャンセル", self.close, "Cancel"),
            ("スキップ", self._closing(lambda: actions.skip_update(release.version)), "Skip"), main)
        if not installable:
            self._mark.put_on(self.main)
        self.show(parent)
