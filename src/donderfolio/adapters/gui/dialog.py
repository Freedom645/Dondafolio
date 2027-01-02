"""ダイアログの土台と、設定のダイアログ。tkinter の部品を並べ、値を渡すだけ。"""
import tkinter
from collections.abc import Callable
from dataclasses import replace
from tkinter import filedialog, ttk

from ...domain.keys import KeyScene
from ..program import installed_version
from ..updates import SwitchTarget
from .help_line import HelpLine
from .hint_entry import HintEntry
from .preferences import Form
from .presenter import (
    BACKUP_AUTO_TEXT,
    BACKUP_FOLDER_TEXT,
    BACKUP_IMAGES_TEXT,
    BACKUP_NOTE,
    DEVELOPER_TEXT,
    SAVE_ALWAYS_TEXT,
    SAVE_BEST_TEXT,
    SAVE_CROWN_TEXT,
    SAVE_IMAGES_TEXT,
    SAVE_UPDATED_TEXT,
    SCREENSHOT_KEY_CHOICES,
    SCREENSHOT_SOUND_TEXT,
    SCREENSHOT_TEXT,
    STREAM_HIDE_NAME_TEXT,
    STREAM_KEYS_SCENES,
    STREAM_KEYS_TEXT,
    STREAM_LAN_TEXT,
    STREAM_SHOTS_TEXT,
    STREAM_TEXT,
    SWITCH_TEXTS,
    Actions,
    SettingsTab,
    setting_help,
    setting_reasons,
)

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
        self._save_images_updated = tkinter.BooleanVar(window, form.save_images_updated)
        self._save_images_best = tkinter.BooleanVar(window, form.save_images_best)
        self._save_images_crown = tkinter.BooleanVar(window, form.save_images_crown)
        self._import_bests = tkinter.BooleanVar(window, form.import_bests)
        self._backup_folder = tkinter.StringVar(window, form.backup_folder)
        self._backup_images = tkinter.BooleanVar(window, form.backup_images)
        self._backup_auto = tkinter.BooleanVar(window, form.backup_auto)
        self._title = tkinter.StringVar(window, form.title)
        self._songs = tkinter.StringVar(window, form.songs)
        self._templates = tkinter.StringVar(window, form.templates)
        self._chart_table = tkinter.StringVar(window, form.chart_table)
        self._check_updates = tkinter.BooleanVar(window, form.check_updates)
        self._developer = tkinter.BooleanVar(window, form.developer)
        self._stream = tkinter.BooleanVar(window, form.stream)
        self._stream_lan = tkinter.BooleanVar(window, form.stream_lan)
        self._stream_shots = tkinter.BooleanVar(window, form.stream_shots)
        self._stream_hide_name = tkinter.BooleanVar(window, form.stream_hide_name)
        self._stream_keys = tkinter.BooleanVar(window, form.stream_keys)
        self._stream_keys_when = tkinter.StringVar(window, form.stream_keys_when)
        self._key_layout = tkinter.StringVar(window, form.key_layout)
        self._screenshot = tkinter.BooleanVar(window, form.screenshot)
        self._screenshot_key = tkinter.StringVar(window, form.screenshot_key)
        self._screenshot_sound = tkinter.BooleanVar(window, form.screenshot_sound)

        self.help = HelpLine(page, lines=2)  # 選べない理由が続くと、1 行に入らない
        self.tabs = ttk.Notebook(page)  # 大きさは、一番大きいタブに合う
        self.tabs.pack(fill="both", expand=True)
        self.pages = {tab: ttk.Frame(self.tabs, padding=PAD * 2) for tab in SettingsTab}
        for tab, content in self.pages.items():
            self.tabs.add(content, text=tab)
        self.help.attach_tabs(self.tabs, lambda index: setting_help(list(SettingsTab)[index].name, self.form()))
        self._build_recording(self.pages[SettingsTab.RECORDING])
        self._build_stream(self.pages[SettingsTab.STREAM])
        self._build_updates(self.pages[SettingsTab.UPDATES], actions)
        self._build_developer(self.pages[SettingsTab.DEVELOPER], actions)
        self._show_stream()

        self.message = ttk.Label(page)
        self.message.pack(anchor="w", padx=PAD, pady=(PAD, 0))
        bottom = ttk.Frame(page)
        bottom.pack(fill="x")
        self.version = ttk.Label(bottom, text=f"バージョン {installed_version() or '不明'}")  # 不具合の報告に書いてもらう
        self.version.pack(side="left", padx=PAD)
        buttons = ttk.Frame(bottom)
        buttons.pack(side="right")
        self.save = ttk.Button(buttons, text="保存", command=lambda: actions.apply_settings(self.form()))
        self.cancel = ttk.Button(buttons, text="キャンセル", command=self.close)
        for button in (self.save, self.cancel):
            button.pack(side="left", padx=PAD, pady=PAD)
        for part, name in ((self.version, "version"), (self.save, "save"), (self.cancel, "cancel")):
            self._explain(part, name)
        self.help.pack(fill="x", padx=PAD, pady=(PAD, 0))
        window.resizable(True, False)
        self.show(parent)

    def show_tab(self, tab: SettingsTab) -> None:
        self.tabs.select(self.pages[tab])

    def _explain(self, widget: tkinter.Misc, name: str) -> None:
        self.help.attach(widget, lambda: setting_help(name, self.form()))

    def _build_recording(self, page: ttk.Frame) -> None:
        page.columnconfigure(1, weight=1)
        self._place(
            page, 0, "folder", "保存先フォルダ", ttk.Entry(page, textvariable=self._folder, width=60),
            ttk.Button(page, text="参照…", command=lambda: self._choose_folder(self._folder, "保存先フォルダ")))
        self.save_images = ttk.Checkbutton(
            page, text=SAVE_IMAGES_TEXT, variable=self._save_images, command=self._show_choices)
        import_bests = ttk.Checkbutton(page, text="選曲画面から自己ベストを自動で取り込む", variable=self._import_bests)
        self.screenshot = ttk.Checkbutton(
            page, text=SCREENSHOT_TEXT, variable=self._screenshot, command=self._show_choices)
        for row, box, name in (
            (1, self.save_images, "save_images"), (3, import_bests, "import_bests"), (4, self.screenshot, "screenshot"),
        ):
            box.grid(row=row, column=1, columnspan=2, sticky="w", padx=PAD, pady=PAD)
            self._explain(box, name)
        images = ttk.Frame(page)
        images.grid(row=2, column=1, columnspan=2, sticky="w", padx=(PAD * 6, PAD), pady=PAD)
        self.save_always, self.save_updated = (
            ttk.Radiobutton(
                images, text=text, variable=self._save_images_updated, value=updated, command=self._show_choices)
            for text, updated in ((SAVE_ALWAYS_TEXT, False), (SAVE_UPDATED_TEXT, True)))
        self.save_best = ttk.Checkbutton(images, text=SAVE_BEST_TEXT, variable=self._save_images_best)
        self.save_crown = ttk.Checkbutton(images, text=SAVE_CROWN_TEXT, variable=self._save_images_crown)
        for part, name in (
            (self.save_always, "save_images_always"), (self.save_updated, "save_images_updated"),
            (self.save_best, "save_images_best"), (self.save_crown, "save_images_crown"),
        ):
            part.pack(side="left", padx=(0, PAD * 3))
            self._explain(part, name)
        choices = ttk.Frame(page)
        choices.grid(row=5, column=1, columnspan=2, sticky="w", padx=(PAD * 6, PAD), pady=PAD)
        key = ttk.Label(choices, text="キー")
        key.pack(side="left")
        self.screenshot_key = ttk.Combobox(
            choices, textvariable=self._screenshot_key, values=SCREENSHOT_KEY_CHOICES, state="readonly", width=5)
        self.screenshot_key.pack(side="left", padx=(PAD, PAD * 3))
        self.screenshot_sound = ttk.Checkbutton(choices, text=SCREENSHOT_SOUND_TEXT, variable=self._screenshot_sound)
        self.screenshot_sound.pack(side="left")
        for part, name in (
            (key, "screenshot_key"), (self.screenshot_key, "screenshot_key"), (self.screenshot_sound, "screenshot_sound"),
        ):
            self._explain(part, name)
        self._place(
            page, 6, "chart_table", "難易度表", HintEntry(page, self._chart_table, "使わない"),
            ttk.Button(page, text="参照…", command=lambda: self._choose_file(self._chart_table, "難易度表", "*.tsv")))
        self._place(
            page, 7, "backup_folder", BACKUP_FOLDER_TEXT, HintEntry(page, self._backup_folder, "使わない"),
            ttk.Button(
                page, text="参照…", command=lambda: self._choose_folder(self._backup_folder, BACKUP_FOLDER_TEXT)))
        ttk.Label(page, text=BACKUP_NOTE).grid(row=8, column=1, columnspan=2, sticky="w", padx=PAD)
        for row, text, value, name in (
            (9, BACKUP_IMAGES_TEXT, self._backup_images, "backup_images"),
            (10, BACKUP_AUTO_TEXT, self._backup_auto, "backup_auto"),
        ):
            box = ttk.Checkbutton(page, text=text, variable=value)
            box.grid(row=row, column=1, columnspan=2, sticky="w", padx=(PAD * 6, PAD), pady=PAD)
            self._explain(box, name)

    def _build_stream(self, page: ttk.Frame) -> None:
        self.stream = ttk.Checkbutton(
            page, text=STREAM_TEXT, variable=self._stream, command=self._show_stream)
        self.stream.pack(anchor="w", padx=PAD, pady=PAD)
        self.lan = ttk.Checkbutton(page, text=STREAM_LAN_TEXT, variable=self._stream_lan)
        self.lan.pack(anchor="w", padx=(PAD * 6, PAD), pady=PAD)
        self.shots = ttk.Checkbutton(
            page, text=STREAM_SHOTS_TEXT, variable=self._stream_shots, command=self._show_stream)
        self.shots.pack(anchor="w", padx=(PAD * 6, PAD), pady=PAD)
        self.hide_name = ttk.Checkbutton(page, text=STREAM_HIDE_NAME_TEXT, variable=self._stream_hide_name)
        self.hide_name.pack(anchor="w", padx=(PAD * 12, PAD), pady=PAD)
        self.keys = ttk.Checkbutton(
            page, text=STREAM_KEYS_TEXT, variable=self._stream_keys, command=self._show_stream)
        self.keys.pack(anchor="w", padx=(PAD * 6, PAD), pady=PAD)
        self.scenes = {
            scene: ttk.Radiobutton(page, text=text, variable=self._stream_keys_when, value=scene.value)
            for scene, text in STREAM_KEYS_SCENES.items()}
        for part in self.scenes.values():
            part.pack(anchor="w", padx=(PAD * 12, PAD), pady=PAD)
            self._explain(part, "stream_keys_when")
        layout = ttk.Frame(page)
        layout.pack(anchor="w", padx=(PAD * 12, PAD), pady=PAD)
        ttk.Label(layout, text="キー（左縁・左面・右面・右縁）").pack(side="left")
        self.layout = ttk.Entry(layout, textvariable=self._key_layout, width=8)
        self.layout.pack(side="left", padx=PAD)
        for part, name in (
            (self.stream, "stream"), (self.lan, "stream_lan"), (self.shots, "stream_shots"),
            (self.hide_name, "stream_hide_name"), (self.keys, "stream_keys"), (layout, "key_layout"),
        ):
            self._explain(part, name)

    def _build_updates(self, page: ttk.Frame, actions: Actions) -> None:
        automatic = ttk.Checkbutton(page, text="起動時に更新をチェック", variable=self._check_updates)
        self.check = ttk.Button(page, text="更新を確認", command=actions.check_updates)
        for part, name in ((automatic, "check_updates"), (self.check, "check_now")):
            part.pack(anchor="w", padx=PAD, pady=PAD)
            self._explain(part, name)

    def _build_developer(self, page: ttk.Frame, actions: Actions) -> None:
        page.columnconfigure(1, weight=1)
        caution = tkinter.Label(
            page, text="⚠ 通常は変更不要です", background="#fff4ce", foreground="#5c3b00", padx=PAD * 2, pady=PAD,
            highlightthickness=1, highlightbackground="#e0b84c")
        caution.grid(row=0, column=0, columnspan=3, sticky="w", padx=PAD, pady=PAD)
        self.titles = ttk.Combobox(page, textvariable=self._title)
        self.refresh = ttk.Button(page, text="一覧を取得", command=actions.refresh_titles)
        self._place(page, 1, "title", "監視対象のウィンドウ名", self.titles, self.refresh, "refresh")
        self._place(
            page, 2, "songs", "楽曲リスト", HintEntry(page, self._songs, "標準の楽曲リスト"),
            ttk.Button(page, text="参照…", command=lambda: self._choose_file(self._songs, "楽曲リスト", "*.tsv")))
        self._place(
            page, 3, "templates", "認識用データ", HintEntry(page, self._templates, "標準の認識用データ"),
            ttk.Button(page, text="参照…", command=lambda: self._choose_file(self._templates, "認識用データ", "*.npz")))
        self.developer = ttk.Checkbutton(
            page, text=DEVELOPER_TEXT, variable=self._developer, command=self._show_switches)
        self.developer.grid(row=4, column=0, columnspan=3, sticky="w", padx=PAD, pady=PAD)
        self._explain(self.developer, "developer")
        self._switch_row = ttk.Frame(page)
        self._switch_row.grid(row=5, column=0, columnspan=3, sticky="w", padx=(PAD * 6, PAD), pady=PAD)
        self.switches = {
            target: ttk.Button(self._switch_row, text=text, command=lambda target=target: actions.find_switch(target))
            for target, text in SWITCH_TEXTS.items()}
        for button, name in (
            (self.switches[SwitchTarget.PREVIEW], "switch_preview"), (self.switches[SwitchTarget.FORMAL], "switch_formal"),
        ):
            button.pack(side="left", padx=(0, PAD * 2))
            self._explain(button, name)
        self._show_switches()

    def _show_switches(self) -> None:
        if self._developer.get():
            self._switch_row.grid()
        else:
            self._switch_row.grid_remove()

    def form(self) -> Form:
        return replace(
            self._form, folder=self._folder.get(), title=self._title.get(), save_images=self._save_images.get(),
            import_bests=self._import_bests.get(),
            templates=self._templates.get(), songs=self._songs.get(),
            chart_table=self._chart_table.get(), check_updates=self._check_updates.get(),
            stream=self._stream.get(), stream_lan=self._stream_lan.get(),
            stream_keys=self._stream_keys.get(), stream_keys_when=self._stream_keys_when.get(),
            key_layout=self._key_layout.get(),
            screenshot=self._screenshot.get(), screenshot_key=self._screenshot_key.get(),
            screenshot_sound=self._screenshot_sound.get(),
            save_images_updated=self._save_images_updated.get(), save_images_best=self._save_images_best.get(),
            save_images_crown=self._save_images_crown.get(),
            stream_shots=self._stream_shots.get(), stream_hide_name=self._stream_hide_name.get(),
            backup_folder=self._backup_folder.get(), backup_images=self._backup_images.get(),
            backup_auto=self._backup_auto.get(), developer=self._developer.get())

    def _show_choices(self) -> None:
        """ほかの項目によって選べるかが変わる項目に、今の値を反映する。"""
        choices = {
            "save_images_always": self.save_always, "save_images_updated": self.save_updated,
            "save_images_best": self.save_best, "save_images_crown": self.save_crown,
            "screenshot_key": self.screenshot_key, "screenshot_sound": self.screenshot_sound,
            "stream_lan": self.lan, "stream_shots": self.shots, "stream_hide_name": self.hide_name, "stream_keys": self.keys, "key_layout": self.layout,
        }
        parts = {name: [part] for name, part in choices.items()} | {"stream_keys_when": list(self.scenes.values())}
        for name, reason in setting_reasons(self.form()).items():
            for part in parts[name]:
                part.state(["disabled" if reason else "!disabled"])
        self.help.refresh()

    def _show_stream(self) -> None:
        """表示ページを使わないときは、アクセスの許可、画像、入力表示を選べなくし、選んであれば外す。

        画像を見せないときは名前を隠すほうに、入力表示を使わないときは出す場面を「プレイ中だけ」に戻す。
        """
        if not self._stream.get():
            self._stream_lan.set(False)
            self._stream_shots.set(False)
            self._stream_keys.set(False)
        if not self._stream_shots.get():
            self._stream_hide_name.set(True)
        if not self._stream_keys.get():
            self._stream_keys_when.set(KeyScene.PLAYING.value)
        self._show_choices()

    def _place(self, page: ttk.Widget, row: int, name: str, text: str, field: ttk.Widget, button: ttk.Button,
               button_name: str = "") -> None:
        """name と button_name は説明の名前。button_name が無ければ、ボタンにも name の説明を出す。"""
        label = ttk.Label(page, text=text)
        label.grid(row=row, column=0, sticky="w", padx=PAD, pady=PAD)
        field.grid(row=row, column=1, sticky="ew", padx=PAD, pady=PAD)
        button.grid(row=row, column=2, sticky="ew", padx=PAD, pady=PAD)
        for part, part_name in ((label, name), (field, name), (button, button_name or name)):
            self._explain(part, part_name)

    def _choose_folder(self, field: tkinter.StringVar, name: str) -> None:
        if path := filedialog.askdirectory(parent=self.window, title=name):
            field.set(path)

    def _choose_file(self, field: tkinter.StringVar, name: str, pattern: str) -> None:
        kinds = [(name, pattern), ("すべてのファイル", "*")]
        if path := filedialog.askopenfilename(parent=self.window, title=name, filetypes=kinds):
            field.set(path)
