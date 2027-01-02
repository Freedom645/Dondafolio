"""ウィンドウの下のヘルプ欄。説明の付け忘れと、押せるかと理由の食い違いを見つける。"""
import gc
import sys
from dataclasses import fields, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from donderfolio.adapters.gui import helps
from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.presenter import (
    CLOSING_REASON,
    INSTALLING_REASON,
    STOPPING_REASON,
    STREAM_KEYS_SCENES,
    STREAM_LAN_TEXT,
    STREAM_SHOTS_TEXT,
    Controls,
    HelpChoice,
    Presenter,
    SettingsTab,
    main_help,
    menus,
    setting_help,
    setting_reasons,
)
from donderfolio.adapters.gui.records import Records
from donderfolio.adapters.monitor import MonitorStatus, StatusChanged
from donderfolio.adapters.naming import ImportedChart
from donderfolio.adapters.update_install import InstallCancelled
from donderfolio.domain.keys import KeyScene
from donderfolio.domain.release import Release, Version
from tests.test_gui import ALL_OFF, NOW, FakeInstaller, FakeMonitor, FakePages, FakeUpdates, FakeWindow

PRESSABLE = {field.name for field in fields(Controls)} - {"rename", "reasons"}
MANUAL = (Path(__file__).resolve().parents[1] / "site" / "index.html").read_text(encoding="utf-8")
NOT_IN_THE_DIALOG = {"updates_asked", "skipped_version"}
NEW = Release(Version(0, 2, 0), False, "")
PLAYS = Records([], [("1",)], taught=[SimpleNamespace(opened=False)])


class App:
    def __init__(self, form=None):
        self.window, self.monitor, self.installer = FakeWindow(), FakeMonitor(), FakeInstaller()
        self.pages = FakePages()
        self.presenter = Presenter(
            self.window, self.monitor, SimpleNamespace(can_share=lambda: True), lambda: NOW, SimpleNamespace(),
            FakeUpdates(), self.installer, pages=self.pages)
        self.presenter.open(form or Form("live", updates_asked=True))

    def change(self, status):
        self.monitor.events = [StatusChanged(status)]
        self.window.tick()

    def reasons(self):
        """押せないものと、その理由。どの様子でも、押せるものには理由が無く、押せないものには必ずある。"""
        controls = self.window.controls
        assert set(controls.reasons) == PRESSABLE
        for name, reason in controls.reasons.items():
            assert getattr(controls, name) is (not reason), name
            assert main_help(name, controls) == helps.MAIN[name] + reason
        for _, items in menus(controls, self.window.actions):
            for item in items:
                assert item.enabled is (item.help in helps.MAIN.values()), item.text
        return {name: reason for name, reason in controls.reasons.items() if reason}


def test_every_description_is_short():
    for name, text in [*helps.MAIN.items(), *helps.SETTINGS.items()]:
        assert 1 < len(text) <= 61 and text.endswith("。") and "\n" not in text, name


def test_every_menu_item_has_a_description():
    items = [item for _, items in menus(ALL_OFF, FakeActions()) for item in items]
    assert len({item.help for item in items}) == len(items) and all(item.help for item in items)


def test_every_setting_and_tab_has_a_description():
    names = {field.name for field in fields(Form)} - NOT_IN_THE_DIALOG | {tab.name for tab in SettingsTab}
    assert names <= set(helps.SETTINGS)


def test_what_leaves_this_computer_is_told():
    for name, words in {"tweet": "X", "share": "送", "manual": "ブラウザ", "report": "Google", "check_updates": "GitHub"}.items():
        assert words in helps.MAIN[name]
    for name in ("UPDATES", "check_updates", "check_now", "switch_preview", "switch_formal"):
        assert "GitHub" in helps.SETTINGS[name]
    for words in ("同じネットワークの誰でも", "プレイ履歴とログを閲覧できます"):
        assert words in helps.SETTINGS["stream_lan"] and words in STREAM_LAN_TEXT
    for words in ("同じネットワークの誰でも", "画像にはプレイヤー名が写ります"):
        assert words in helps.SETTINGS["stream_shots"] and words in STREAM_SHOTS_TEXT
    assert list(STREAM_KEYS_SCENES) == list(KeyScene)
    for words in ("「常に」", "ほかのアプリで入力した場合も表示"):
        assert words in helps.SETTINGS["stream_keys_when"]
    for words in ("ほかのアプリで打った字", "割り当てたキーと同じ"):  # 細かい条件は、使い方のページで伝える
        assert words in MANUAL


def test_reasons_follow_the_monitoring():
    app = App()
    stopped = app.reasons()
    assert stopped == {
        "stop": "監視していません", "name": "「プレイ履歴」で行を選んでください", "undo": "「自己ベスト」で行を選んでください",
        "name_best": "「自己ベスト」で行を選んでください", "name_intro": "「曲名の手動登録」で行を選んでください", "tweet": "プレイ履歴がありません",
        "share": "送れる楽曲がありません。曲名を入力すると送れます",
        "stream": "設定で「OBS・スマホ向けの表示ページを使う」をオンにしてください",
        "backup": "設定の「記録」で「バックアップ先フォルダ」を選んでください"}
    for status in (MonitorStatus.STARTING, MonitorStatus.RUNNING):
        app.change(status)
        assert app.reasons() == {
            "start": "すでに監視しています", "settings": "監視中は変更できません", "share": "監視中は選べません",
            "name": "監視中は曲名を入力できません", "name_intro": "監視中は曲名を入力できません",
            "undo": "監視中は修正・削除できません", "name_best": "監視中は修正・削除できません", "backup": "監視中はバックアップできません",
            "tweet": stopped["tweet"], "stream": stopped["stream"]}
    app.change(MonitorStatus.STOPPING)
    assert {name for name, reason in app.reasons().items() if reason == STOPPING_REASON} == {
        "start", "stop", "settings", "name", "name_intro", "share", "name_best", "undo", "backup"}
    app.window.actions.close()
    assert set(app.reasons().values()) == {CLOSING_REASON} and set(app.reasons()) == PRESSABLE
    assert app.window.controls == ALL_OFF


def test_reasons_go_when_rows_are_chosen_and_records_exist():
    app = App(Form("live", updates_asked=True, backup_folder="backup"))
    app.presenter._show_records(
        replace(PLAYS, targets=[None], intros=[("1", "")], bests=[("1",), ("2",), ("3",)],
                imports=[None, ImportedChart(1, 3, "真打"), ImportedChart(2, 3, "真打", True)]), "", "", "")
    assert set(app.reasons()) == {"stop", "name_best", "undo", "name", "name_intro", "stream"}
    app.window.actions.select_best(0)
    assert app.reasons()["undo"] == app.reasons()["name_best"] == "取り込んだ値がありません"
    app.window.actions.select_best(1)
    assert "undo" not in app.reasons() and "「削除」を使ってください" in app.reasons()["name_best"]
    app.window.actions.select_best(2)
    app.window.actions.select_play(0)
    assert set(app.reasons()) == {"stop", "name_intro", "stream"}
    app.window.actions.select_intro(0)
    assert set(app.reasons()) == {"stop", "stream"}
    app.window.actions.select_play(None)
    assert app.reasons()["name"] == "「プレイ履歴」で行を選んでください"


def test_reasons_while_updating():
    app = App(Form("live", stream=True, updates_asked=True))
    app.window.actions.install_update(NEW)
    assert {name for name, reason in app.reasons().items() if reason == INSTALLING_REASON} == {
        "start", "settings", "name", "name_intro", "share", "stream", "name_best", "undo", "backup"}
    app.installer.events = [InstallCancelled()]
    app.window.tick()
    assert INSTALLING_REASON not in app.reasons().values()


def test_reasons_of_the_stream_page():
    app = App(Form("live", stream=True, updates_asked=True))
    assert "開始できませんでした" in app.reasons()["stream"]
    app.pages.running = True
    app.window.tick()
    assert "stream" not in app.reasons()


def test_settings_that_depend_on_others_have_reasons():
    everything = Form(
        "live", stream=True, stream_keys=True, stream_shots=True, screenshot=True, save_images_updated=True)
    assert not any(setting_reasons(everything).values())
    assert setting_help("key_layout", everything) == helps.SETTINGS["key_layout"]
    stream = "「OBS・スマホ向けの表示ページを使う」をオンにしてください"
    assert {name: reason for name, reason in setting_reasons(replace(everything, stream=False)).items() if reason} == {
        "stream_lan": stream, "stream_shots": stream, "stream_hide_name": stream, "stream_keys": stream,
        "stream_keys_when": stream, "key_layout": stream}
    assert setting_reasons(replace(everything, stream_shots=False))["stream_hide_name"] == (
        "「リザルト画像も見られるようにする」をオンにしてください")
    for name in ("stream_keys_when", "key_layout"):
        assert setting_reasons(replace(everything, stream_keys=False))[name] == "「入力表示を使用する」をオンにしてください"
    assert setting_help("screenshot_key", Form("live")).endswith(
        "。「キーを押したときにスクリーンショットを保存」をオンにしてください")
    no_images, always = "「リザルトを画像保存」をオンにしてください", "「更新したときだけ」を選んでください"
    kinds = {"save_images_best", "save_images_crown"}
    for form, expected in (
        (replace(everything, save_images=False),
         dict.fromkeys(kinds | {"save_images_always", "save_images_updated"}, no_images)),
        (replace(everything, save_images_updated=False), dict.fromkeys(kinds, always)),
    ):
        assert {name: reason for name, reason in setting_reasons(form).items() if reason} == expected


def test_what_happens_without_an_image_is_told():
    """ヘルプ欄には書かず、使い方のページで伝える。"""
    for words in ("選んだ 1 件だけが直ります", "次からその曲名が自動で記録されるようにはなりません"):
        assert words in MANUAL


def test_the_last_choice_is_shown_until_it_is_left():
    choice, reason = HelpChoice(), ["1"]
    assert choice.text() == ""
    choice.show("pointer", "a", lambda: reason[0])
    assert choice.text() == "1"
    reason[0] = "2"  # 当てたままでも、様子が変われば変わる
    assert choice.text() == "2"
    choice.show("keyboard", "b", lambda: "b")
    choice.show("keyboard", "c", lambda: "c")
    choice.hide("keyboard", "b")  # 前の部品から離れた知らせが、後から届く
    assert choice.text() == "c"
    choice.hide("keyboard", "c")
    assert choice.text() == "2"
    choice.show("menu", "0", lambda: "m")
    assert choice.text() == "m"
    choice.hide("menu")
    choice.hide("pointer", "a")
    assert choice.text() == ""


def test_text_that_does_not_fit_ends_with_dots():
    pytest.importorskip("tkinter")
    from donderfolio.adapters.gui.table import shorten

    assert [shorten("あいうえお", room, len) for room in (5, 4, 2)] == ["あいうえお", "あいう…", "あ…"]
    assert shorten("", 0, len) == ""


def test_long_text_is_wrapped():
    pytest.importorskip("tkinter")
    from donderfolio.adapters.gui.help_line import wrap

    assert [wrap("あいうえお", lines, 3, len) for lines in (1, 2)] == ["あい…", "あいう\nえお"]
    assert wrap("あいう。えお", 2, 3, len) == "あい\nう。…"  # 行の初めに句点を置かない
    assert wrap("あいう", 2, 3, len) == "あいう" and wrap("", 2, 0, len) == ""
    assert wrap("あい", 2, 0, len) == "あ\n…"  # 幅がまだ決まっていない


class FakeActions:
    def __getattr__(self, name):
        return lambda: None


def everything_in(widget):
    return [found for child in widget.winfo_children() for found in (child, *everything_in(child))]


def check_descriptions(help_line, widgets):
    """操作できる部品とタブに、すべて説明がある。"""
    used = 0
    for widget in widgets:
        kind = widget.winfo_class()
        if kind == "TNotebook":
            describe = help_line.attached_tabs[str(widget)]
            assert all(describe(index) for index in range(widget.index("end")))
        elif kind in ("TButton", "TCheckbutton", "TRadiobutton", "TCombobox", "TEntry"):
            assert help_line.attached[str(widget)]()
            used += 1
    return used


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_the_real_help_line(monkeypatch):
    from donderfolio.adapters.gui.window import TkWindow
    from donderfolio.infra import menus as native

    window = TkWindow()
    try:
        monitor = FakeMonitor()
        Presenter(window, monitor, SimpleNamespace(can_share=lambda: True), lambda: NOW, SimpleNamespace(),
                  FakeUpdates(), FakeInstaller(), pages=FakePages()).open(Form("live", updates_asked=True))
        window._root.update()
        line = window.help
        assert check_descriptions(line, everything_in(window._root)) == 6
        size = window._root.winfo_reqwidth(), window._root.winfo_reqheight()

        window._settings.event_generate("<Enter>")
        assert line.choice.text() == helps.MAIN["settings"] and line.cget("text")
        window.show_controls(Controls.decided(False, start="", stop="", settings="わざと"))  # 当てたまま変わる
        assert line.choice.text() == helps.MAIN["settings"] + "わざと"
        window._root.update_idletasks()
        assert (window._root.winfo_reqwidth(), window._root.winfo_reqheight()) == size
        window._settings.event_generate("<Leave>")
        assert line.choice.text() == line.cget("text") == ""

        assert all("index active" in menu.bind("<<MenuSelect>>") for menu in window._menus)
        assert window._highlighted_item(0) is None  # 開いていない
        window._explain_item(0, "1")
        assert line.choice.text() == helps.MAIN["open_folder"]
        window._explain_item(0, "none")
        assert line.choice.text() == ""
        monkeypatch.setattr(native, "highlighted_item", lambda handle, menu: 4)  # 押せない項目
        window._explain_item(0, "none")
        assert line.choice.text() == helps.MAIN["settings"] + "わざと"
        line.hide("menu")

        window.show_settings(Form("live"))
        dialog = window._dialog
        window._root.update()
        assert check_descriptions(dialog.help, everything_in(dialog.window)) == 39
        dialog.save.event_generate("<Enter>")
        assert dialog.help.choice.text() == helps.SETTINGS["save"] and dialog.message.cget("text") == ""
        dialog.save.event_generate("<Leave>")
        assert dialog.help.choice.text() == ""
        describe = dialog.help.attached[str(dialog.lan)]
        assert describe() != helps.SETTINGS["stream_lan"]
        for owner, text in dialog.help.attached.items():  # 選べない理由が続いても、初めの大きさで読める
            dialog.help.show("pointer", owner, text)
            assert dialog.help.cget("text").replace("\n", "") == text()
        dialog.help.hide("pointer")
        dialog.stream.invoke()
        assert describe() == helps.SETTINGS["stream_lan"]
        dialog.close()
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける
