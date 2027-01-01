"""Window の実物。tkinter の部品を並べ、値を渡すだけ。何を出すかは presenter.py が決める。

tkinter が無い環境があるので、ウィンドウを開くときにだけ import する。
"""
import contextlib
import sys
import tkinter
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import font, ttk

from ...domain.release import Release, Version
from .about_dialog import AboutDialog
from .browser_mark import BrowserMark
from .dialog import PAD, Dialog, SettingsDialog
from .help_line import HelpLine
from .naming_dialog import NamingDialog
from .preferences import Form
from .presenter import (
    INTRO_TAB,
    AboutView,
    Actions,
    Controls,
    MenuItem,
    NamingView,
    SettingsTab,
    SharingView,
    SwitchView,
    UndoView,
    main_help,
    menus,
    row_menu_help,
)
from .records import BEST_COLUMNS, CHART_COLUMNS, INTRO_COLUMNS, PLAY_COLUMNS, ChartView, Records, Row
from .sharing_dialog import SharingDialog
from .table import Column, Table, shorten
from .undo_dialog import UndoDialog
from .update_dialog import InstallDialog, SwitchDialog, UpdateCheckDialog, UpdateDialog, UpdateQuestion

TITLE = "Donderfolio"
ICON = Path(__file__).with_name("icon.ico")  # scripts/make_icon.py が作る
ASK_DELAY = 200  # 起動してすぐには、上に開くためのウィンドウの位置が決まっていない（ミリ秒）
TEXT_WIDTHS = {  # 左にそろえる列
    "日時": 140, "曲名": 220, "リザルトの曲名": 220, "副題": 160, "難易度": 80, "スコアの種類": 90, "王冠": 90,
    "区分": 90, "状態": 140,
}


TAB_HELPS = ("tab_log", "tab_bests", "tab_plays", "tab_intros", "tab_charts")  # helps.MAIN の名前。タブの順


class RecordTable:
    """1 つのタブの中身。添える文、ボタン、表。"""

    def __init__(self, tabs: ttk.Notebook, name: str, columns: Sequence[str]) -> None:
        self._tabs = tabs
        self._page = page = ttk.Frame(tabs)
        tabs.add(page, text=name)
        page.grid_propagate(False)  # すべての列が入る幅まで、ウィンドウを広げない
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        # ボタンの幅でスクロールバーの列が広がらないよう、文と 1 つの枠にまとめて全部の列にまたがらせる
        top = ttk.Frame(page)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.note = ttk.Label(top)
        self._buttons = ttk.Frame(top)
        self._buttons.pack(side="right")  # 先に置いたほうが場所を取る。文が長くても、ボタンは隠れない
        self.note.pack(side="left", padx=PAD, pady=PAD)
        self.table = Table(page, [
            Column(name, TEXT_WIDTHS.get(name) or max(70, len(name) * 13 + 20), name in TEXT_WIDTHS) for name in columns])
        down = ttk.Scrollbar(page, command=self.table.yview)
        across = ttk.Scrollbar(page, orient="horizontal", command=self.table.xview)
        self.table.report_yview(down.set)
        self.table.configure(xscrollcommand=across.set)
        self.table.grid(row=1, column=0, sticky="nsew")
        down.grid(row=1, column=1, sticky="ns")
        across.grid(row=2, column=0, sticky="ew")

    def add_button(self, text: str) -> ttk.Button:
        """表の右上に足す。"""
        button = ttk.Button(self._buttons, text=text)
        button.pack(side="left", padx=PAD, pady=PAD)
        return button

    def show(self, rows: Sequence[Row], note: str) -> None:
        self.table.show(rows)
        self.note.configure(text=note)

    def rename(self, name: str) -> None:
        self._tabs.tab(self._page, text=name)


class SongLine(ttk.Frame):
    """今の曲の 1 行。中の文が求める幅を親に伝えないので、長い曲名でもウィンドウは広がらない。"""

    def __init__(self, parent: tkinter.Misc) -> None:
        super().__init__(parent, width=1)
        self._font = font.nametofont("TkDefaultFont", self)
        self._name = ""
        self._heading = ttk.Label(self, text="楽曲:", font=self._font)
        self.name = ttk.Label(self, font=self._font)
        self.level = ttk.Label(self, font=self._font)
        for part in (self._heading, self.name, self.level):
            part.pack(side="left", padx=PAD)
        self.configure(height=self._heading.winfo_reqheight())
        self.pack_propagate(False)
        self.bind("<Configure>", lambda event: self._fit())

    def show(self, name: str, level: str) -> None:
        self._name = name
        self.level.configure(text=level)
        self._fit()

    def _fit(self) -> None:
        """難易度と★が隠れないよう、残りの幅に曲名を縮める。"""
        heading = self._heading.winfo_reqwidth()
        edge = heading - self._font.measure(str(self._heading.cget("text")))  # ラベルの、字の外側の幅
        used = heading + self.level.winfo_reqwidth() + edge + PAD * 6
        self.name.configure(text=shorten(self._name, self.winfo_width() - used, self._font.measure))


class TkWindow:
    def __init__(self) -> None:
        """ウィンドウを開けなければ OSError。"""
        try:
            self._root = tkinter.Tk()
        except tkinter.TclError as error:
            raise OSError(f"ウィンドウを開けません: {error}") from error
        self._open = True
        self._dialog: SettingsDialog | None = None
        self._naming: NamingDialog | None = None
        self._undo_dialog: UndoDialog | None = None
        self._update: Dialog | None = None  # 更新について尋ねるか、知らせるもの
        self._check: UpdateCheckDialog | None = None
        self._root.title(TITLE)
        if sys.platform == "win32":  # .ico を読めるのは Windows の Tk だけ
            with contextlib.suppress(tkinter.TclError):  # アイコンが無くても使える
                self._root.iconbitmap(default=str(ICON))  # この後に開くダイアログにも付く

        page = ttk.Frame(self._root, padding=PAD * 2)
        page.pack(fill="both", expand=True)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)
        self._controls = Controls(False, False, False)
        self.help = HelpLine(page)
        self.help.grid(row=3, column=0, sticky="ew", padx=PAD, pady=(PAD, 0))
        self._build_monitoring(page)
        self._build_notice(page)
        self._build_tabs(page)
        # 字の大きさに合わせて決まった大きさより小さくすると、欄が切れる
        self._root.update_idletasks()
        self._root.minsize(self._root.winfo_reqwidth(), self._root.winfo_reqheight())
        # 表示の知らせを処理し切る。残したままダイアログを開くと、Tk がダイアログを隠したままにすることがある
        self._root.update()

    def _build_monitoring(self, page: ttk.Frame) -> None:
        top = ttk.Frame(page)
        top.grid(row=0, column=0, sticky="ew", pady=(0, PAD * 2))
        row = ttk.Frame(top)
        row.pack(fill="x")
        self._song = SongLine(top)
        self._song.pack(fill="x", pady=(PAD, 0))
        self._start = ttk.Button(row, text="開始")
        self._stop = ttk.Button(row, text="停止")
        self._settings = ttk.Button(row, text="設定")
        self._status = ttk.Label(row)
        self._state = ttk.Label(row)
        parts = [
            self._start, self._stop, self._settings,
            ttk.Label(row, text="監視:"), self._status, ttk.Label(row, text="ゲームの状態:"), self._state,
        ]
        for part in parts:
            part.pack(side="left", padx=PAD)
        for button, name in ((self._start, "start"), (self._stop, "stop"), (self._settings, "settings")):
            self._explain(button, name)

    def _explain(self, widget: tkinter.Misc, name: str) -> None:
        self.help.attach(widget, lambda: main_help(name, self._controls))

    def _build_notice(self, page: ttk.Frame) -> None:
        self._notice = ttk.Frame(page)
        self._notice.grid(row=1, column=0, sticky="ew", pady=(0, PAD * 2))
        self._notice_text = ttk.Label(self._notice, foreground="#b00020", wraplength=480)
        self._notice_text.pack(side="left", padx=PAD)
        self._open_language = ttk.Button(self._notice, text="Windows の設定を開く")
        self._open_language.pack(side="right", padx=PAD)
        self._explain(self._open_language, "language")
        self._notice.grid_remove()

    def _build_tabs(self, page: ttk.Frame) -> None:
        tabs = ttk.Notebook(page)
        tabs.grid(row=2, column=0, sticky="nsew")
        log = ttk.Frame(tabs)
        tabs.add(log, text="ログ")
        self._log = tkinter.Text(log, width=90, height=15, wrap="char", state="disabled")
        bar = ttk.Scrollbar(log, command=self._log.yview)
        self._log.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self._log.pack(side="left", fill="both", expand=True)
        self._bests = RecordTable(tabs, "自己ベスト", BEST_COLUMNS)
        self._undo = self._bests.add_button("取り込んだ値を取り消す")
        self._plays = RecordTable(tabs, "プレイ履歴", PLAY_COLUMNS)
        self._name = self._plays.add_button("曲名を入力")
        self._intros = RecordTable(tabs, INTRO_TAB, INTRO_COLUMNS)
        self._name_intro = self._intros.add_button("曲名を入力")
        self._charts = RecordTable(tabs, "難易度表", CHART_COLUMNS)
        self._explain(self._undo, "undo")
        self._explain(self._name, "name")
        self._explain(self._name_intro, "name_intro")
        self.help.attach_tabs(tabs, lambda index: main_help(TAB_HELPS[index], self._controls))

    def _build_menus(self, actions: Actions) -> None:
        self._mark = BrowserMark(self._root)
        bar = tkinter.Menu(self._root, tearoff=False)
        self._menus: list[tkinter.Menu] = []
        self._on_menu_select(bar, lambda active: self.help.hide("menu"))
        for place, (name, items) in enumerate(menus(self._controls, actions)):
            menu = tkinter.Menu(bar, tearoff=False)
            self._on_menu_select(menu, lambda active, place=place: self._explain_item(place, active))
            for item in items:
                menu.add_command(label=item.text, command=item.act, accelerator=item.key)
                if item.browser:  # 押せないときは Tk が薄くする。薄い印を渡すと、見えなくなる
                    menu.entryconfigure("end", image=self._mark.normal, compound="right")
                if item.key:
                    self._root.bind(f"<{item.key}>", lambda event, act=item.act: act())
            bar.add_cascade(label=name, menu=menu)
            self._menus.append(menu)
        self._root.configure(menu=bar)
        self._row_menu = tkinter.Menu(self._root, tearoff=False)
        self._row_items: Sequence[MenuItem] = ()  # 出している、行のメニューの項目
        self._on_menu_select(self._row_menu, self._explain_row_item)

    def _on_menu_select(self, menu: tkinter.Menu, act: Callable[[str], None]) -> None:
        """メニューバーに出るのは Tk が作る写しで、選んでいる項目は、知らせの届いた写し（%W）だけが知っている。"""
        menu.tk.call("bind", str(menu), "<<MenuSelect>>", f"{menu.register(act)} [%W index active]")

    def _explain_item(self, place: int, active: str) -> None:
        """左から place 番目のメニューの、active の位置の項目の説明を出す。"""
        index = int(active) if active.isdigit() else self._highlighted_item(place)
        if index is None:
            self.help.hide("menu", str(place))
        else:
            self.help.show("menu", str(place), lambda: menus(self._controls, self._actions)[place][1][index].help)

    def _highlighted_item(self, place: int) -> int | None:
        """押せない項目を選んでいるときの位置。Tk からは分からない。"""
        from ...infra.menus import highlighted_item

        return highlighted_item(int(self._root.wm_frame(), 16), place)

    def _show_row_menu(self, items: Sequence[MenuItem], x: int, y: int) -> None:
        """画面の (x, y) に、右クリックした行のメニューを出す。"""
        menu = self._row_menu
        menu.delete(0, "end")
        for item in items:
            menu.add_command(label=item.text, command=item.act, state="normal" if item.enabled else "disabled")
        self._row_items = items
        self._explain_row_item("none")
        try:
            menu.tk_popup(x, y)  # Windows では、閉じるまで戻らない
        finally:
            menu.grab_release()
            self._row_items = ()
            self.help.hide("menu", "row")

    def _explain_row_item(self, active: str) -> None:
        items = self._row_items
        if not items:  # 閉じた後に届いた
            self.help.hide("menu", "row")
        elif active.isdigit():
            self.help.show("menu", "row", lambda: items[int(active)].help)
        else:
            self.help.show("menu", "row", lambda: row_menu_help(items))

    def _show_menus(self, controls: Controls) -> None:
        for menu, (_, items) in zip(self._menus, menus(controls, self._actions), strict=True):
            for index, item in enumerate(items):
                menu.entryconfigure(index, label=item.text, state="normal" if item.enabled else "disabled")

    # Window として presenter から呼ばれる

    def connect(self, actions: Actions) -> None:
        self._actions = actions
        self._build_menus(actions)
        self._start.configure(command=actions.start)
        self._stop.configure(command=actions.stop)
        self._settings.configure(command=actions.open_settings)
        self._open_language.configure(command=actions.open_language_settings)
        self._undo.configure(command=actions.open_undo)
        self._bests.table.on_select = actions.select_best
        self._name.configure(command=actions.open_naming)
        self._plays.table.on_select = actions.select_play
        self._name_intro.configure(command=actions.open_intro_naming)
        self._intros.table.on_select = actions.select_intro
        for shown, items in (
            (self._bests, actions.best_menu), (self._plays, actions.play_menu), (self._intros, actions.intro_menu),
        ):
            shown.table.ask_on_right_click(lambda x, y, items=items: self._show_row_menu(items(), x, y))
        # ダブルクリックで開くのをやめるなら、この 2 行を消す
        self._bests.table.open_on_double_click(actions.open_best_image)
        self._plays.table.open_on_double_click(actions.open_play_image)
        self._root.protocol("WM_DELETE_WINDOW", actions.close)

    def _open_dialog(self) -> SettingsDialog | None:
        return self._dialog if self._dialog is not None and self._dialog.is_open() else None

    def show_settings(self, form: Form) -> None:
        if dialog := self._open_dialog():
            dialog.raise_up()
        else:
            self._dialog = SettingsDialog(self._root, form, self._actions)

    def show_settings_message(self, text: str, tab: SettingsTab | None = None) -> None:
        if dialog := self._open_dialog():
            dialog.message.configure(text=text)
            if tab is not None:
                dialog.show_tab(tab)

    def is_settings_open(self) -> bool:
        return self._open_dialog() is not None

    def close_settings(self) -> None:
        if dialog := self._open_dialog():
            dialog.close()

    def ask_about_updates(self) -> None:
        def ask() -> None:
            self._update = UpdateQuestion(self._root, self._actions)

        self._root.after(ASK_DELAY, ask)

    def show_update(self, release: Release, current: Version | None, installable: bool) -> None:
        self.close_update()
        self._update = UpdateDialog(self._front(), release, current, installable, self._actions)

    def show_switch(self, view: SwitchView) -> None:
        self.close_update()
        self._update = SwitchDialog(self._front(), view, self._actions)

    def _front(self) -> tkinter.Misc:
        """更新のダイアログを上に開く相手。"""
        dialog = self._open_dialog() or self._open_naming() or self._open_undo()
        return dialog.window if dialog else self._root

    def show_update_progress(self, text: str) -> None:
        if isinstance(self._update, InstallDialog) and self._update.is_open():
            self._update.show_progress(text)

    def show_update_failure(self, text: str) -> None:
        if isinstance(self._update, InstallDialog) and self._update.is_open():
            self._update.show_failure(text)

    def close_update(self) -> None:
        if self._update is not None and self._update.is_open():
            self._update.close()

    def show_update_check(self, text: str) -> None:
        if self._check is not None and self._check.is_open():
            self._check.message.configure(text=text)
        else:
            self._check = UpdateCheckDialog(self._root, text)

    def close_update_check(self) -> None:
        if self._check is not None and self._check.is_open():
            self._check.close()

    def show_about(self, view: AboutView) -> None:
        AboutDialog(self._root, view, self._actions)

    def show_controls(self, controls: Controls) -> None:
        for enabled, button in [
            (controls.start, self._start), (controls.stop, self._stop), (controls.settings, self._settings),
            (controls.undo, self._undo), (controls.name, self._name), (controls.name_intro, self._name_intro),
        ]:
            button.state(["!disabled" if enabled else "disabled"])
        self._name.configure(text="曲名を修正" if controls.rename else "曲名を入力")
        self._show_menus(controls)
        self._controls = controls
        self.help.refresh()

    def show_status(self, text: str, color: str) -> None:
        self._status.configure(text=str(text), foreground=color)

    def show_state(self, text: str, color: str) -> None:
        self._state.configure(text=str(text), foreground=color)

    def show_song(self, name: str, level: str) -> None:
        self._song.show(name, level)

    def show_notice(self, text: str) -> None:
        self._notice_text.configure(text=text)
        if text:
            self._notice.grid()
        else:
            self._notice.grid_remove()

    def show_titles(self, titles: list[str]) -> None:
        if dialog := self._open_dialog():
            dialog.titles.configure(values=titles)

    def update_log(self, removed: int, added: list[str]) -> None:
        at_end = self._log.yview()[1] >= 1  # 上へ戻って読んでいる間は、動かさない
        self._log.configure(state="normal")
        self._log.insert("end", "".join(f"{line}\n" for line in added))
        self._log.delete("1.0", f"{removed + 1}.0")
        self._log.configure(state="disabled")
        if at_end:
            self._log.see("end")

    def show_records(self, records: Records, best_note: str, play_note: str, intro_note: str, intro_tab: str) -> None:
        self._bests.show(records.bests, best_note)
        self._plays.show(records.plays, play_note)
        self._intros.show(records.intros, intro_note)
        self._intros.rename(intro_tab)

    def show_chart_table(self, view: ChartView) -> None:
        self._charts.show(view.rows, view.note)

    def show_sharing(self, view: SharingView) -> None:
        SharingDialog(self._root, view, self._actions)

    def _open_naming(self) -> NamingDialog | None:
        return self._naming if self._naming is not None and self._naming.is_open() else None

    def show_naming(self, view: NamingView) -> None:
        self.close_naming()
        self._naming = NamingDialog(self._root, view, self._actions)

    def show_title_choices(self, titles: list[str]) -> None:
        if dialog := self._open_naming():
            dialog.show_choices(titles)

    def show_naming_message(self, text: str) -> None:
        if dialog := self._open_naming():
            dialog.message.configure(text=text)

    def close_naming(self) -> None:
        if dialog := self._open_naming():
            dialog.close()

    def _open_undo(self) -> UndoDialog | None:
        return self._undo_dialog if self._undo_dialog is not None and self._undo_dialog.is_open() else None

    def show_undo(self, view: UndoView) -> None:
        self.close_undo()
        self._undo_dialog = UndoDialog(self._root, view, self._actions)

    def show_undo_message(self, text: str) -> None:
        if dialog := self._open_undo():
            dialog.message.configure(text=text)

    def close_undo(self) -> None:
        if dialog := self._open_undo():
            dialog.close()

    def call_later(self, milliseconds: int, callback: Callable[[], None]) -> None:
        self._root.after(milliseconds, callback)

    def run(self) -> None:
        self._root.mainloop()

    def close(self) -> None:
        if self._open:
            self._open = False
            self._root.destroy()
