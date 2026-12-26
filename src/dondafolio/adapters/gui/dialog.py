"""設定のダイアログ。tkinter の部品を並べ、値を渡すだけ。"""
import tkinter
from tkinter import filedialog, ttk

from .preferences import Form
from .presenter import Actions

PAD = 4


class SettingsDialog:
    def __init__(self, parent: tkinter.Tk, form: Form, actions: Actions) -> None:
        """parent の上に開く。閉じるまで、parent は操作できない。"""
        self._window = window = tkinter.Toplevel(parent)
        window.title("設定")
        window.transient(parent)
        self._folder = tkinter.StringVar(window, form.folder)
        self._save_images = tkinter.BooleanVar(window, form.save_images)
        self._title = tkinter.StringVar(window, form.title)
        self._songs = tkinter.StringVar(window, form.songs)
        self._templates = tkinter.StringVar(window, form.templates)

        page = ttk.Frame(window, padding=PAD * 2)
        page.pack(fill="both", expand=True)
        page.columnconfigure(1, weight=1)
        self._place(
            page, 0, "保存先フォルダ", ttk.Entry(page, textvariable=self._folder, width=60),
            ttk.Button(page, text="参照…", command=self._choose_folder))
        ttk.Checkbutton(page, text="リザルト画面の画像を保存する", variable=self._save_images).grid(
            row=1, column=1, columnspan=2, sticky="w", padx=PAD, pady=PAD)

        developer = ttk.LabelFrame(page, text="開発者向け（通常は変更不要）", padding=PAD)
        developer.grid(row=2, column=0, columnspan=3, sticky="ew", pady=PAD * 2)
        developer.columnconfigure(1, weight=1)
        self.titles = ttk.Combobox(developer, textvariable=self._title)
        self.refresh = ttk.Button(developer, text="更新", command=actions.refresh_titles)
        self._place(developer, 0, "ウィンドウタイトル", self.titles, self.refresh)
        self._place(
            developer, 1, "楽曲リスト（空欄: 標準）", ttk.Entry(developer, textvariable=self._songs),
            ttk.Button(developer, text="参照…", command=lambda: self._choose_file(self._songs, "楽曲リスト", "*.tsv")))
        self._place(
            developer, 2, "認識用データ（空欄: なし）", ttk.Entry(developer, textvariable=self._templates),
            ttk.Button(
                developer, text="参照…", command=lambda: self._choose_file(self._templates, "認識用データ", "*.npz")))

        self.message = ttk.Label(page)
        self.message.grid(row=3, column=0, columnspan=3, sticky="w", padx=PAD)
        buttons = ttk.Frame(page)
        buttons.grid(row=4, column=0, columnspan=3, sticky="e")
        self.save = ttk.Button(buttons, text="保存", command=lambda: actions.apply_settings(self.form()))
        self.cancel = ttk.Button(buttons, text="キャンセル", command=self.close)
        for button in (self.save, self.cancel):
            button.pack(side="left", padx=PAD, pady=PAD)
        window.bind("<Escape>", lambda event: self.close())
        window.resizable(True, False)
        window.update_idletasks()
        window.minsize(window.winfo_reqwidth(), window.winfo_reqheight())
        window.geometry(f"+{parent.winfo_rootx() + 30}+{parent.winfo_rooty() + 30}")
        try:
            window.grab_set()
        except tkinter.TclError:
            pass  # まだ表示されていないと失敗する。その間に監視を始めても、保存するときに presenter が断る
        window.focus_set()

    def form(self) -> Form:
        return Form(
            self._folder.get(), self._title.get(), self._save_images.get(), self._templates.get(), self._songs.get())

    def is_open(self) -> bool:
        return bool(self._window.winfo_exists())

    def raise_up(self) -> None:
        self._window.lift()
        self._window.focus_set()

    def close(self) -> None:
        self._window.destroy()

    @staticmethod
    def _place(page: ttk.Widget, row: int, name: str, field: ttk.Widget, button: ttk.Button) -> None:
        ttk.Label(page, text=name).grid(row=row, column=0, sticky="w", padx=PAD, pady=PAD)
        field.grid(row=row, column=1, sticky="ew", padx=PAD, pady=PAD)
        button.grid(row=row, column=2, sticky="ew", padx=PAD, pady=PAD)

    def _choose_folder(self) -> None:
        if path := filedialog.askdirectory(parent=self._window, title="保存先フォルダ"):
            self._folder.set(path)

    def _choose_file(self, field: tkinter.StringVar, name: str, pattern: str) -> None:
        kinds = [(name, pattern), ("すべてのファイル", "*")]
        if path := filedialog.askopenfilename(parent=self._window, title=name, filetypes=kinds):
            field.set(path)
