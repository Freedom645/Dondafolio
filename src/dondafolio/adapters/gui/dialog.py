"""ダイアログの土台と、設定のダイアログ。tkinter の部品を並べ、値を渡すだけ。"""
import tkinter
from collections.abc import Callable
from dataclasses import replace
from tkinter import filedialog, ttk

from ..program import installed_version
from .preferences import Form
from .presenter import Actions

PAD = 4


class Dialog:
    """parent の上に開き、閉じるまで parent を操作できなくする。page に部品を並べた後、show を呼ぶ。"""

    def __init__(self, parent: tkinter.Misc, title: str) -> None:
        self.window = window = tkinter.Toplevel(parent)
        window.withdraw()  # 並べている途中を見せない
        window.title(title)
        window.transient(parent)
        window.bind("<Escape>", lambda event: self.dismiss())
        window.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.page = ttk.Frame(window, padding=PAD * 2)
        self.page.pack(fill="both", expand=True)
        self._before = parent.grab_current()  # 閉じたら操作できるように戻す、先に開いていたダイアログ

    def add_buttons(self, *buttons: tuple[str, Callable[[], object]]) -> list[ttk.Button]:
        """下に、左から順に並べる。押すと閉じてから呼ぶ。"""
        row = ttk.Frame(self.page)
        row.pack(side="bottom", anchor="e")
        made = [ttk.Button(row, text=text, command=lambda act=act: (self.close(), act())) for text, act in buttons]
        for button in made:
            button.pack(side="left", padx=PAD, pady=PAD)
        return made

    def show(self, parent: tkinter.Misc) -> None:
        window = self.window
        window.update_idletasks()
        window.minsize(window.winfo_reqwidth(), window.winfo_reqheight())
        window.geometry(f"+{parent.winfo_rootx() + 30}+{parent.winfo_rooty() + 30}")
        window.deiconify()
        try:
            window.grab_set()
        except tkinter.TclError:
            pass  # まだ表示されていないと失敗する。その間に監視を始めても、設定の保存は presenter が断る
        window.focus_set()

    def is_open(self) -> bool:
        return bool(self.window.winfo_exists())

    def raise_up(self) -> None:
        self.window.lift()
        self.window.focus_set()

    def dismiss(self) -> None:
        """利用者が、ボタンを押さずに閉じようとした。"""
        self.close()

    def close(self) -> None:
        self.window.destroy()
        if self._before is not None and self._before.winfo_exists():
            self._before.grab_set()
            self._before.focus_set()


class SettingsDialog(Dialog):
    def __init__(self, parent: tkinter.Tk, form: Form, actions: Actions) -> None:
        super().__init__(parent, "設定")
        window, page = self.window, self.page
        self._form = form
        self._folder = tkinter.StringVar(window, form.folder)
        self._save_images = tkinter.BooleanVar(window, form.save_images)
        self._import_bests = tkinter.BooleanVar(window, form.import_bests)
        self._title = tkinter.StringVar(window, form.title)
        self._songs = tkinter.StringVar(window, form.songs)
        self._templates = tkinter.StringVar(window, form.templates)
        self._chart_table = tkinter.StringVar(window, form.chart_table)
        self._check_updates = tkinter.BooleanVar(window, form.check_updates)
        self._stream = tkinter.BooleanVar(window, form.stream)
        self._stream_lan = tkinter.BooleanVar(window, form.stream_lan)
        self._stream_keys = tkinter.BooleanVar(window, form.stream_keys)
        self._key_layout = tkinter.StringVar(window, form.key_layout)

        page.columnconfigure(1, weight=1)
        self._place(
            page, 0, "保存先フォルダ", ttk.Entry(page, textvariable=self._folder, width=60),
            ttk.Button(page, text="参照…", command=self._choose_folder))
        ttk.Checkbutton(page, text="リザルト画面の画像を保存する", variable=self._save_images).grid(
            row=1, column=1, columnspan=2, sticky="w", padx=PAD, pady=PAD)
        ttk.Checkbutton(page, text="選曲画面に出るゲームの自己ベストを取り込む", variable=self._import_bests).grid(
            row=2, column=1, columnspan=2, sticky="w", padx=PAD, pady=PAD)
        self.stream = ttk.Checkbutton(
            page, text="OBS 用のページを配信する", variable=self._stream, command=self._show_stream)
        self.stream.grid(row=3, column=1, columnspan=2, sticky="w", padx=PAD, pady=PAD)
        self.lan = ttk.Checkbutton(
            page, text="ほかの PC からも開けるようにする（同じネットワークの誰でもプレイ履歴とログを見られます）",
            variable=self._stream_lan)
        self.lan.grid(row=4, column=1, columnspan=2, sticky="w", padx=(PAD * 6, PAD), pady=PAD)
        self.keys = ttk.Checkbutton(
            page, text="演奏中に叩いたキーも配信する（キーボードで遊ぶとき）", variable=self._stream_keys, command=self._show_stream)
        self.keys.grid(row=5, column=1, columnspan=2, sticky="w", padx=(PAD * 6, PAD), pady=PAD)
        layout = ttk.Frame(page)
        layout.grid(row=6, column=1, columnspan=2, sticky="w", padx=(PAD * 12, PAD), pady=PAD)
        ttk.Label(layout, text="キー（左から カッ・ドン・ドン・カッ）").pack(side="left")
        self.layout = ttk.Entry(layout, textvariable=self._key_layout, width=8)
        self.layout.pack(side="left", padx=PAD)
        self._show_stream()
        ttk.Checkbutton(page, text="起動時に新しいバージョンを確認する", variable=self._check_updates).grid(
            row=7, column=1, sticky="w", padx=PAD, pady=PAD)
        self.check = ttk.Button(page, text="更新を確認", command=actions.check_updates)
        self.check.grid(row=7, column=2, sticky="ew", padx=PAD, pady=PAD)
        self._place(
            page, 8, "難易度表（空欄: 使わない）", ttk.Entry(page, textvariable=self._chart_table),
            ttk.Button(page, text="参照…", command=lambda: self._choose_file(self._chart_table, "難易度表", "*.tsv")))

        developer = ttk.LabelFrame(page, text="開発者向け（通常は変更不要）", padding=PAD)
        developer.grid(row=9, column=0, columnspan=3, sticky="ew", pady=PAD * 2)
        developer.columnconfigure(1, weight=1)
        self.titles = ttk.Combobox(developer, textvariable=self._title)
        self.refresh = ttk.Button(developer, text="更新", command=actions.refresh_titles)
        self._place(developer, 0, "ウィンドウタイトル", self.titles, self.refresh)
        self._place(
            developer, 1, "楽曲リスト（空欄: 標準）", ttk.Entry(developer, textvariable=self._songs),
            ttk.Button(developer, text="参照…", command=lambda: self._choose_file(self._songs, "楽曲リスト", "*.tsv")))
        self._place(
            developer, 2, "認識用データ（空欄: 標準）", ttk.Entry(developer, textvariable=self._templates),
            ttk.Button(
                developer, text="参照…", command=lambda: self._choose_file(self._templates, "認識用データ", "*.npz")))

        self.message = ttk.Label(page)
        self.message.grid(row=10, column=0, columnspan=3, sticky="w", padx=PAD)
        self.version = ttk.Label(page, text=f"バージョン {installed_version() or '不明'}")  # 不具合の報告に書いてもらう
        self.version.grid(row=11, column=0, columnspan=2, sticky="w", padx=PAD)
        buttons = ttk.Frame(page)
        buttons.grid(row=11, column=1, columnspan=2, sticky="e")
        self.save = ttk.Button(buttons, text="保存", command=lambda: actions.apply_settings(self.form()))
        self.cancel = ttk.Button(buttons, text="キャンセル", command=self.close)
        for button in (self.save, self.cancel):
            button.pack(side="left", padx=PAD, pady=PAD)
        window.resizable(True, False)
        self.show(parent)

    def form(self) -> Form:
        return replace(
            self._form, folder=self._folder.get(), title=self._title.get(), save_images=self._save_images.get(),
            import_bests=self._import_bests.get(),
            templates=self._templates.get(), songs=self._songs.get(),
            chart_table=self._chart_table.get(), check_updates=self._check_updates.get(),
            stream=self._stream.get(), stream_lan=self._stream_lan.get(),
            stream_keys=self._stream_keys.get(), key_layout=self._key_layout.get())

    def _show_stream(self) -> None:
        """配信しないときは、公開するかとキー入力を選べなくし、選んであれば外す。"""
        streaming = self._stream.get()
        if not streaming:
            self._stream_lan.set(False)
            self._stream_keys.set(False)
        for box in (self.lan, self.keys):
            box.state(["!disabled" if streaming else "disabled"])
        self.layout.state(["!disabled" if self._stream_keys.get() else "disabled"])

    @staticmethod
    def _place(page: ttk.Widget, row: int, name: str, field: ttk.Widget, button: ttk.Button) -> None:
        ttk.Label(page, text=name).grid(row=row, column=0, sticky="w", padx=PAD, pady=PAD)
        field.grid(row=row, column=1, sticky="ew", padx=PAD, pady=PAD)
        button.grid(row=row, column=2, sticky="ew", padx=PAD, pady=PAD)

    def _choose_folder(self) -> None:
        if path := filedialog.askdirectory(parent=self.window, title="保存先フォルダ"):
            self._folder.set(path)

    def _choose_file(self, field: tkinter.StringVar, name: str, pattern: str) -> None:
        kinds = [(name, pattern), ("すべてのファイル", "*")]
        if path := filedialog.askopenfilename(parent=self.window, title=name, filetypes=kinds):
            field.set(path)
