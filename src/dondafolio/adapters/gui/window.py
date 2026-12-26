"""Window の実物。tkinter の部品を並べ、値を渡すだけ。何を出すかは presenter.py が決める。

tkinter が無い環境があるので、ウィンドウを開くときにだけ import する。
"""
import tkinter
from collections.abc import Callable, Sequence
from tkinter import filedialog, ttk

from .presenter import Actions, Controls, Form, SongChoice
from .records import BEST_COLUMNS, PLAY_COLUMNS, Records, Row

TITLE = "Dondafolio"
PAD = 4
FOLDER_WAIT_MS = 500  # 保存先を書いている途中のフォルダを読まないよう、書き終わるのを待つ時間
TEXT_WIDTHS = {"日時": 140, "曲名": 220, "副題": 160, "難易度": 80, "スコアの種類": 90, "王冠": 90}  # 左にそろえる列


class RecordTable:
    """1 つのタブの中身。添える文、読み直すボタン、表。"""

    def __init__(self, tabs: ttk.Notebook, name: str, columns: Sequence[str]) -> None:
        page = ttk.Frame(tabs)
        tabs.add(page, text=name)
        page.grid_propagate(False)  # すべての列が入る幅まで、ウィンドウを広げない
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        self.note = ttk.Label(page)
        self.note.grid(row=0, column=0, sticky="w", padx=PAD, pady=PAD)
        self.reload = ttk.Button(page, text="更新")
        self.reload.grid(row=0, column=1, columnspan=2, padx=PAD, pady=PAD)
        self.rows = ttk.Treeview(page, columns=columns, show="headings", selectmode="browse")
        for column in columns:
            anchor = "w" if column in TEXT_WIDTHS else "e"
            width = TEXT_WIDTHS.get(column) or max(70, len(column) * 13 + 20)
            self.rows.heading(column, text=column, anchor=anchor)
            self.rows.column(column, width=width, anchor=anchor, stretch=False)  # 縮めずに、横へ動かせるようにする
        down = ttk.Scrollbar(page, command=self.rows.yview)
        across = ttk.Scrollbar(page, orient="horizontal", command=self.rows.xview)
        self.rows.configure(yscrollcommand=down.set, xscrollcommand=across.set)
        self.rows.grid(row=1, column=0, columnspan=2, sticky="nsew")
        down.grid(row=1, column=2, sticky="ns")
        across.grid(row=2, column=0, columnspan=2, sticky="ew")

    def show(self, rows: Sequence[Row], note: str) -> None:
        top = self.rows.yview()[0]  # 読んでいる途中で新しくなっても、先頭へ戻さない
        self.rows.delete(*self.rows.get_children())
        for row in rows:
            self.rows.insert("", "end", values=row)
        self.rows.yview_moveto(top)
        self.note.configure(text=note)


class TkWindow:
    def __init__(self) -> None:
        """ウィンドウを開けなければ OSError。"""
        try:
            self._root = tkinter.Tk()
        except tkinter.TclError as error:
            raise OSError(f"ウィンドウを開けません: {error}") from error
        self._open = True
        self._folder_wait: str | None = None  # 保存先が変わったことを知らせる予約
        self._root.title(TITLE)
        self._folder = tkinter.StringVar(self._root)
        self._title = tkinter.StringVar(self._root)
        self._record = tkinter.BooleanVar(self._root)
        self._templates = tkinter.StringVar(self._root)
        self._song_choice = tkinter.StringVar(self._root, SongChoice.NONE.value)
        self._songs = tkinter.StringVar(self._root)
        self._status = tkinter.StringVar(self._root)
        self._state = tkinter.StringVar(self._root)

        page = ttk.Frame(self._root, padding=PAD * 2)
        page.pack(fill="both", expand=True)
        page.columnconfigure(1, weight=1)
        page.rowconfigure(7, weight=1)
        self._build_settings(page)
        self._build_monitoring(page)
        self._build_tabs(page)
        # 字の大きさに合わせて決まった大きさより小さくすると、欄が切れる
        self._root.update_idletasks()
        self._root.minsize(self._root.winfo_reqwidth(), self._root.winfo_reqheight())

    def _build_settings(self, page: ttk.Frame) -> None:
        folder = ttk.Entry(page, textvariable=self._folder)
        choose_folder = ttk.Button(page, text="参照…", command=self._choose_folder)
        self._place(page, 0, "保存先フォルダ", folder, choose_folder)

        self._titles = ttk.Combobox(page, textvariable=self._title)
        self._refresh_titles = ttk.Button(page, text="更新")
        self._place(page, 1, "ウィンドウタイトル", self._titles, self._refresh_titles)

        self._recording = ttk.Checkbutton(page, text="リザルトを記録する", variable=self._record)
        self._place(page, 2, "記録", self._recording)

        templates = ttk.Entry(page, textvariable=self._templates)
        choose_templates = ttk.Button(
            page, text="参照…", command=lambda: self._choose_file(self._templates, "認識用データのファイル", "*.npz"))
        self._place(page, 3, "認識用データのファイル", templates, choose_templates)

        choices = ttk.Frame(page)
        self._choices = [
            ttk.Radiobutton(choices, text=choice.value, value=choice.value, variable=self._song_choice)
            for choice in SongChoice]
        for button in self._choices:
            button.pack(side="left", padx=(0, PAD * 2))
        self._place(page, 4, "楽曲リスト", choices)
        songs = ttk.Entry(page, textvariable=self._songs)
        choose_songs = ttk.Button(
            page, text="参照…", command=lambda: self._choose_file(self._songs, "楽曲リスト", "*.tsv"))
        self._place(page, 5, "楽曲リストのファイル", songs, choose_songs)

        self._setting_parts = [folder, choose_folder, self._titles, self._refresh_titles, self._recording]
        self._record_parts = [templates, choose_templates, *self._choices]
        self._song_file_parts = [songs, choose_songs]

    def _build_monitoring(self, page: ttk.Frame) -> None:
        row = ttk.Frame(page)
        row.grid(row=6, column=0, columnspan=3, sticky="ew", pady=PAD * 2)
        self._start = ttk.Button(row, text="開始")
        self._stop = ttk.Button(row, text="停止")
        parts = [
            self._start, self._stop,
            ttk.Label(row, text="監視:"), ttk.Label(row, textvariable=self._status),
            ttk.Label(row, text="ゲームの状態:"), ttk.Label(row, textvariable=self._state),
        ]
        for part in parts:
            part.pack(side="left", padx=PAD)

    def _build_tabs(self, page: ttk.Frame) -> None:
        tabs = ttk.Notebook(page)
        tabs.grid(row=7, column=0, columnspan=3, sticky="nsew")
        log = ttk.Frame(tabs)
        tabs.add(log, text="ログ")
        self._log = tkinter.Text(log, width=90, height=15, wrap="char", state="disabled")
        bar = ttk.Scrollbar(log, command=self._log.yview)
        self._log.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self._log.pack(side="left", fill="both", expand=True)
        self._bests = RecordTable(tabs, "自己ベスト", BEST_COLUMNS)
        self._plays = RecordTable(tabs, "プレイ履歴", PLAY_COLUMNS)

    @staticmethod
    def _place(page: ttk.Frame, row: int, name: str, field: ttk.Widget, button: ttk.Button | None = None) -> None:
        ttk.Label(page, text=name).grid(row=row, column=0, sticky="w", padx=PAD, pady=PAD)
        field.grid(row=row, column=1, sticky="ew", padx=PAD, pady=PAD)
        if button is not None:
            button.grid(row=row, column=2, sticky="ew", padx=PAD, pady=PAD)

    def _choose_folder(self) -> None:
        if path := filedialog.askdirectory(parent=self._root, title="保存先フォルダ"):
            self._folder.set(path)

    def _choose_file(self, field: tkinter.StringVar, name: str, pattern: str) -> None:
        kinds = [(name, pattern), ("すべてのファイル", "*")]
        if path := filedialog.askopenfilename(parent=self._root, title=name, filetypes=kinds):
            field.set(path)

    # Window として presenter から呼ばれる

    def connect(self, actions: Actions) -> None:
        self._start.configure(command=actions.start)
        self._stop.configure(command=actions.stop)
        self._refresh_titles.configure(command=actions.refresh_titles)
        for part in (self._recording, *self._choices):
            part.configure(command=actions.form_changed)
        for table in (self._bests, self._plays):
            table.reload.configure(command=actions.reload_records)
        self._folder.trace_add("write", lambda *_: self._wait_for_folder(actions.folder_changed))
        self._root.protocol("WM_DELETE_WINDOW", actions.close)

    def _wait_for_folder(self, changed: Callable[[], None]) -> None:
        if self._folder_wait is not None:
            self._root.after_cancel(self._folder_wait)
        self._folder_wait = self._root.after(FOLDER_WAIT_MS, changed)

    def form(self) -> Form:
        return Form(
            self._folder.get(), self._title.get(), self._record.get(), self._templates.get(),
            SongChoice(self._song_choice.get()), self._songs.get())

    def show_form(self, form: Form) -> None:
        self._folder.set(form.folder)
        self._title.set(form.title)
        self._record.set(form.record)
        self._templates.set(form.templates)
        self._song_choice.set(form.song_choice.value)
        self._songs.set(form.songs)

    def show_controls(self, controls: Controls) -> None:
        for enabled, parts in [
            (controls.start, [self._start]),
            (controls.stop, [self._stop]),
            (controls.settings, self._setting_parts),
            (controls.record_settings, self._record_parts),
            (controls.song_file, self._song_file_parts),
        ]:
            for part in parts:
                part.state(["!disabled" if enabled else "disabled"])

    def show_status(self, text: str) -> None:
        self._status.set(str(text))

    def show_state(self, text: str) -> None:
        self._state.set(str(text))

    def show_titles(self, titles: list[str]) -> None:
        self._titles.configure(values=titles)

    def update_log(self, removed: int, added: list[str]) -> None:
        at_end = self._log.yview()[1] >= 1  # 上へ戻って読んでいる間は、動かさない
        self._log.configure(state="normal")
        self._log.insert("end", "".join(f"{line}\n" for line in added))
        self._log.delete("1.0", f"{removed + 1}.0")
        self._log.configure(state="disabled")
        if at_end:
            self._log.see("end")

    def show_records(self, records: Records, best_note: str, play_note: str) -> None:
        self._bests.show(records.bests, best_note)
        self._plays.show(records.plays, play_note)

    def call_later(self, milliseconds: int, callback: Callable[[], None]) -> None:
        self._root.after(milliseconds, callback)

    def run(self) -> None:
        self._root.mainloop()

    def close(self) -> None:
        if self._open:
            self._open = False
            self._root.destroy()
