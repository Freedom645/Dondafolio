"""ウィンドウに何を出し、いつどのボタンを押せるかを決める。tkinter には触れない。"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from ...domain.keys import SCREENSHOT_KEYS, KeyScene
from ...domain.records import course_name
from ...domain.release import Release, Version
from ...domain.screen import ScreenState
from ...domain.song_match import search_titles
from ..backup import BackupRunner
from ..livestream import ShownSong
from ..monitor import (
    BestImported,
    Failed,
    Logged,
    Monitor,
    MonitorEvent,
    MonitorStatus,
    OcrMissing,
    PlayStarted,
    ResultRecorded,
    SongChanged,
    StateChanged,
    StatusChanged,
)
from ..naming import (
    BestNamed,
    ImportedChart,
    IntroNamed,
    Named,
    Namer,
    NamingFailed,
    PlayToName,
    Target,
    find_shot,
    import_picture,
    intro_picture,
    title_picture,
    undo_import,
)
from ..pages import PageKeeper, PageSettings
from ..program import build_commit, installed_version, release_date
from ..recorder import DATABASE
from ..settings import InputError, read_songs
from ..sharing import TaughtTitle, mark_opened, next_batch, sharing_text
from ..shots import shown_shots
from ..switch_copy import COPIES, keep_copies
from ..update_install import (
    Downloading,
    InstallCancelled,
    InstallEvent,
    InstallFailed,
    Preparing,
    ReadyToClose,
    UpdateInstaller,
)
from ..updates import (
    CheckFailed,
    NoUpdate,
    Outcome,
    SwitchFound,
    SwitchNotFound,
    SwitchTarget,
    UpdateChecker,
    UpdateFound,
)
from ..watch import Desktop, result_line
from . import helps
from .preferences import Form, Preferences
from .records import (
    BEST_COLUMNS,
    PLAY_COLUMNS,
    ChartView,
    Records,
    find_best_image,
    read_chart_view,
    read_records,
    read_tweet,
)

LOG_LINES = 1000  # ログに残す行数。超えたら古い行から消す
PLAY_LIMIT = 500  # プレイ履歴に出す件数
POLL_MS = 100  # 監視で起きたことを取りに行く間隔（ミリ秒）
INTRO_TAB = "曲名の手動登録"  # タブの名前。行があれば、後ろに件数を付ける
CLOSING = "終了処理中…（完了後に閉じます）"
# 字の色。Windows のウィンドウの背景（#f0f0f0）に対して、コントラスト比 4.5:1 以上にする
RED, ORANGE, GREEN, GRAY, BLUE = "#b00020", "#a04000", "#17702a", "#5f5f5f", "#0b57b0"
STATUS_COLORS = {
    MonitorStatus.STOPPED: RED,
    MonitorStatus.STARTING: ORANGE,
    MonitorStatus.RUNNING: GREEN,
    MonitorStatus.STOPPING: ORANGE,
    CLOSING: ORANGE,
}
STATE_COLORS = {
    ScreenState.IDLE: GRAY,
    ScreenState.SELECT: BLUE,
    ScreenState.PLAYING: GREEN,
    ScreenState.RESULT: ORANGE,
}
CLOSING_REASON = "終了処理中です"
STOPPING_REASON = "停止処理中です"
INSTALLING_REASON = "更新の途中です"
OCR_MISSING = "日本語 OCR が使用できないため、曲名と自己ベストを記録できません（学習済みの楽曲を除く）"
SAVE_IMAGES_TEXT = "リザルトを画像保存"
SAVE_ALWAYS_TEXT = "毎回"
SAVE_UPDATED_TEXT = "更新したときだけ"
SAVE_BEST_TEXT = "ベストスコア"
SAVE_CROWN_TEXT = "王冠"
SCREENSHOT_TEXT = "キーを押したときにスクリーンショットを保存"
SCREENSHOT_SOUND_TEXT = "保存したときに音を鳴らす（配信に音が入る場合があります）"
STREAM_TEXT = "OBS・スマホ向けの表示ページを使う"
STREAM_KEYS_TEXT = "入力表示を使用する"
# 入力表示を出す場面の文言。この順に並べる
STREAM_KEYS_SCENES = {
    KeyScene.PLAYING: "プレイ中だけ",
    KeyScene.FRONT: "ゲームにフォーカス中だけ",
    KeyScene.ALWAYS: "常に",
}
STREAM_LAN_TEXT = (
    "同一ネットワークからのアクセスを許可\n"
    "（アプリを開いている間は、監視していなくても、同じネットワークの誰でもプレイ履歴とログを閲覧できます）"
)
STREAM_SHOTS_TEXT = (
    "リザルト画像も見られるようにする\n"
    "（アクセスを許可している場合、同じネットワークの誰でも画像を閲覧できます。画像にはプレイヤー名が写ります）"
)
STREAM_HIDE_NAME_TEXT = "プレイヤー名を隠す"
BACKUP_FOLDER_TEXT = "バックアップ先フォルダ"
BACKUP_IMAGES_TEXT = "リザルト画像も含める"
BACKUP_AUTO_TEXT = "監視を止めたときに自動で書き出す"
BACKUP_NOTE = "Google ドライブや OneDrive の同期フォルダを選ぶと、クラウドにも保存できます。"
DEVELOPER_TEXT = "開発者向けの機能を使う"
SWITCH_TEXTS = {SwitchTarget.PREVIEW: "確認用（preview）に更新", SwitchTarget.FORMAL: "正式版に戻す"}
SWITCH_WARNINGS = {
    SwitchTarget.PREVIEW: "公開前の確認用のアプリです。不具合が含まれる場合や、記録が正しく保存されない場合があります。",
    SwitchTarget.FORMAL: (
        "確認用で記録の形式が変更されている場合、正式版では記録を使用できないことがあります。"
        "正式版にない設定は、正式版で設定を保存すると初期値に戻ります。"),
}
SWITCH_COPIES = (
    f"入れ替える前に、記録と設定のコピーを、アプリのフォルダの「{COPIES}」に保存します。画像はコピーしません。"
    "コピーできない場合は、入れ替えを中止します。"
)
PREVIEW_RETRY = "確認用のアプリを更新中の可能性があります。しばらく待ってから再度お試しください"
SCREENSHOT_KEY_CHOICES = tuple(SCREENSHOT_KEYS)
NO_CHART_TABLE = "「設定」の「難易度表」で、ファイルを指定すると使用できます。"

NAMING = (
    "画像と同じ曲名を選んでください。同じ楽曲の過去の記録と自己ベストも修正し、次回から曲名を自動で特定できるようにします。"
)
NAMING_WITHOUT_PICTURE = (
    "曲名の画像がないため、この記録のみを修正します。次回以降の曲名の自動での特定には反映されません。"
)
NAMING_INTRO = (
    "画像と同じ曲名を選んでください。次回から、選曲画面やプレイ開始画面で曲名を自動で特定できるようにします。過去の記録は変更されません。\n"
    "誤った曲名を選ぶと、次回以降の記録にも誤った曲名が付く場合があります。"
    "文字が欠けている場合や、文字以外のものが写っている場合は、選ばずに「キャンセル」を押してください。"
)
NAMING_BEST = (
    "画像と同じ曲名を選んでください。選曲画面から取り込んだ値を、前の楽曲から選んだ楽曲へ移し、両方の自己ベストを再計算します。"
    "次回からは、選んだ楽曲に取り込みます。\n"
    "・同じ画像の曲名で、前の楽曲のほかの難易度やスコアの種類に取り込んだ値も、あわせて移します。\n"
    "・同じ曲名の楽曲が 2 つ以上ある場合は、楽曲を特定できないため、前の楽曲から除くのみとなります。"
    "選曲画面でその譜面を選ぶと、再度取り込まれます。"
)
UNDO = (
    "別の楽曲の値が誤って取り込まれた場合に使用します。\n"
    "・削除されるもの: 選曲画面から取り込んだ、この譜面のこのスコアの種類の値と「ゲームの王冠」\n"
    "・残るもの: プレイ履歴と、もう一方のスコアの種類で取り込んだ値\n"
    "残った記録から自己ベストを再計算します。ほかに記録がない場合、この行は削除されます。\n"
    "元に戻すボタンはありませんが、選曲画面でこの譜面を選ぶと、再度取り込まれます。"
)
SHARING = (
    "曲名を入力した楽曲のデータを開発者へ送ると、ほかの利用者のアプリでも、その曲名を自動で特定できるようにするのに役立ちます。\n"
    "協力は任意です。送らない場合も、アプリはこれまでどおり使用できます。\n\n"
    "・送られる情報は、アプリのバージョン、曲名、曲名の文字を粗い数値に変換したデータのみです\n"
    "・画像、プレイヤー名、スコアは送られません\n"
    "・内容を確認したうえで、次のバージョンのアプリに含めて公開する場合があります\n"
    "・誰が送ったかを記録しないため、送った後の取り消しはできません\n\n"
    "「フォームを開く」を押すと、データを入力済みの Google フォームをブラウザで開きます。"
    "開いた時点で、データは Google に渡ります。開発者に届くのは、フォームで「送信」を押した後です。"
)


class SettingsTab(StrEnum):
    """設定のダイアログのタブの名前。この順に並べ、開いたときは最初のものを出す。"""

    RECORDING = "記録"
    STREAM = "OBS・スマホ表示"
    UPDATES = "更新と通信"
    DEVELOPER = "開発者向け"


def song_texts(song: ShownSong) -> tuple[str, str]:
    """ウィンドウの上に出す、曲名と副題、難易度と★。分からない曲名は「—」にし、ほかは空にする。"""
    name = [song.title or "—", song.subtitle]
    level = [course_name(song.course), f"★{song.star}" if song.star else None]
    return "  ".join(part for part in name if part), " ".join(part for part in level if part)


def setting_reasons(form: Form) -> dict[str, str]:
    """設定のダイアログで、ほかの項目によっては選べない項目と、選べない理由。空なら選べる。"""
    no_images = "" if form.save_images else f"「{SAVE_IMAGES_TEXT}」をオンにしてください"
    no_updated = "" if form.save_images_updated else f"「{SAVE_UPDATED_TEXT}」を選んでください"
    no_screenshot = "" if form.screenshot else f"「{SCREENSHOT_TEXT}」をオンにしてください"
    no_stream = "" if form.stream else f"「{STREAM_TEXT}」をオンにしてください"
    no_shots = "" if form.stream_shots else f"「{STREAM_SHOTS_TEXT.splitlines()[0]}」をオンにしてください"
    no_keys = "" if form.stream_keys else f"「{STREAM_KEYS_TEXT}」をオンにしてください"
    return {
        "save_images_always": no_images,
        "save_images_updated": no_images,
        "save_images_best": no_images or no_updated,
        "save_images_crown": no_images or no_updated,
        "screenshot_key": no_screenshot,
        "screenshot_sound": no_screenshot,
        "stream_lan": no_stream,
        "stream_shots": no_stream,
        "stream_hide_name": no_stream or no_shots,
        "stream_keys": no_stream,
        "stream_keys_when": no_stream or no_keys,
        "key_layout": no_stream or no_keys,
    }


def setting_help(name: str, form: Form) -> str:
    """設定のダイアログのヘルプ欄に出す文。name は helps.SETTINGS のもの。"""
    return _explained(helps.SETTINGS[name], setting_reasons(form).get(name, ""))


def main_help(name: str, controls: Controls) -> str:
    """メインウィンドウのヘルプ欄に出す文。name は helps.MAIN のもの。"""
    return _explained(helps.MAIN[name], controls.reasons.get(name, ""))


def _explained(text: str, reason: str) -> str:
    return text + reason


Describe = Callable[[], str]


class HelpChoice:
    """ヘルプ欄に、どの部品の説明を出すか。

    カーソル（pointer）、キーボード（keyboard）、メニュー（menu）のうち、最後に選んだものを出す。
    """

    def __init__(self) -> None:
        self._shown: dict[str, tuple[str, Describe]] = {}  # 選んだ順

    def show(self, kind: str, owner: str, describe: Describe) -> None:
        self._shown.pop(kind, None)
        self._shown[kind] = owner, describe

    def hide(self, kind: str, owner: str | None = None) -> None:
        """owner があれば、それを出しているときだけ。離れた知らせは、次を選んだ知らせより後に届くことがある。"""
        if kind in self._shown and owner in (None, self._shown[kind][0]):
            del self._shown[kind]

    def text(self) -> str:
        if not self._shown:
            return ""
        _, describe = list(self._shown.values())[-1]
        return describe()


@dataclass(frozen=True)
class Controls:
    """押せるか。Presenter は decided で作り、押せないものには必ず理由を付ける。"""

    start: bool
    stop: bool
    settings: bool
    name: bool = False  # 「プレイ履歴」の「曲名を入力」
    rename: bool = False  # そのボタンを「曲名を修正」にするか
    tweet: bool = False  # 「成果をツイート」
    share: bool = False  # 「曲名認識の改善に協力する」
    name_best: bool = False  # 「自己ベスト」の行のメニューの「曲名を修正」
    undo: bool = False  # 「自己ベスト」の行のメニューの「削除」
    name_intro: bool = False  # 「曲名の手動登録」の「曲名を入力」
    stream: bool = False  # 「OBS・スマホ向けページを開く」
    backup: bool = False  # 「今すぐバックアップ」
    reasons: Mapping[str, str] = field(default_factory=dict, compare=False)  # 上の名前と、押せない理由

    @classmethod
    def decided(cls, rename: bool, **reasons: str) -> Controls:
        """理由が空のものだけを押せるようにする。"""
        return cls(rename=rename, reasons=reasons, **{name: not reason for name, reason in reasons.items()})


@dataclass(frozen=True)
class MenuItem:
    """メニューの 1 項目。text と enabled と help のほかは、いつも同じ。"""

    text: str
    act: Callable[[], None]
    help: str  # ヘルプ欄に出す文。押せなければ、その理由も入る
    enabled: bool = True
    browser: bool = False  # ブラウザを開く。印を付ける
    key: str = ""  # 同じことをするキー
    reason: str = ""  # 押せない理由。行のメニューの項目でだけ入れる
    group: str = ""  # いつも一緒に押せなくなる項目の、まとめた呼び名。row_menu_help を 1 行に収めるため


def row_menu_help(items: Sequence[MenuItem]) -> str:
    """行のメニューで、どの項目も選んでいないときにヘルプ欄に出す文。

    押せない項目に当てていることは Tk からは分からないので、押せない理由はここでまとめて出す。
    """
    names: dict[str, list[str]] = {}  # 理由が同じ項目は、1 つにまとめる
    for item in items:
        if not item.enabled:
            same, name = names.setdefault(item.reason, []), item.group or f"「{item.text}」"
            if name not in same:
                same.append(name)
    return "。".join(f"{''.join(same)}は選べません: {reason}" for reason, same in names.items())


@dataclass(frozen=True)
class NamingView:
    """曲名を入力するダイアログに出すもの。"""

    summary: str  # どの記録か
    picture: bytes | None  # 画面の曲名の部分の PNG
    explanation: str
    titles: list[str]  # 選べる曲名
    heading: str = "曲名を入力"


@dataclass(frozen=True)
class UndoView:
    """取り込んだ値を削除する前に見せるもの。"""

    summary: str  # どの値か
    explanation: str


@dataclass(frozen=True)
class SharingView:
    """教えた曲名のデータを送る前に見せるもの。"""

    summary: str
    explanation: str
    text: str  # フォームに入れる文


@dataclass(frozen=True)
class AboutView:
    """バージョン情報のダイアログに出すもの。"""

    lines: tuple[str, ...]
    notes: bool  # 「リリースノートを開く」を押せるか


@dataclass(frozen=True)
class SwitchView:
    """確認用への更新か、正式版に戻す前に見せるもの。"""

    title: str
    versions: str  # 今と、入れ替えた後
    explanation: str
    release: Release


class Actions(Protocol):
    """利用者がしたことを、ウィンドウから知らせる先。"""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def toggle_monitoring(self) -> None:
        """メニューの「監視を開始」か「監視を停止」を選んだ。"""
        ...

    def close(self) -> None: ...

    def open_folder(self) -> None:
        """「データフォルダを開く」を選んだ。"""
        ...

    def open_settings(self) -> None: ...

    def apply_settings(self, form: Form) -> None:
        """ダイアログで「保存」を押した。使えない値なら、ダイアログを開いたまま理由を出す。"""
        ...

    def refresh_titles(self) -> None: ...

    def reload_records(self) -> None:
        """「記録を読み直す」を選んだか、F5 を押した。"""
        ...

    def back_up(self) -> None:
        """「今すぐバックアップ」を選んだ。"""
        ...

    def select_play(self, index: int | None) -> None:
        """プレイ履歴の上から index 番目（0 から）を選んだ。選んでいなければ None。"""
        ...

    def open_naming(self) -> None:
        """「プレイ履歴」の「曲名を入力」を押した。"""
        ...

    def select_best(self, index: int | None) -> None:
        """自己ベストの上から index 番目（0 から）を選んだ。選んでいなければ None。"""
        ...

    def play_menu(self) -> list[MenuItem]:
        """プレイ履歴の、選んでいる行を右クリックしたメニュー。画像があるかは、呼ばれたときに確かめる。"""
        ...

    def best_menu(self) -> list[MenuItem]:
        """自己ベストの、選んでいる行を右クリックしたメニュー。画像があるかは、呼ばれたときに確かめる。"""
        ...

    def intro_menu(self) -> list[MenuItem]:
        """「曲名の手動登録」の、選んでいる行を右クリックしたメニュー。"""
        ...

    def open_play_image(self) -> None:
        """プレイ履歴の、選んでいる行をダブルクリックした。画像が無ければ何もしない。"""
        ...

    def open_best_image(self) -> None:
        """自己ベストの、選んでいる行をダブルクリックした。画像が無ければ何もしない。"""
        ...

    def open_best_naming(self) -> None:
        """自己ベストの行のメニューの「曲名を修正」を選んだ。対象は選んでいる行。"""
        ...

    def open_undo(self) -> None:
        """自己ベストの行のメニューの「削除」を選んだ。対象は選んでいる行。"""
        ...

    def undo_import(self) -> None:
        """確かめるダイアログで「削除」を押した。"""
        ...

    def open_tweet(self) -> None:
        """「成果をツイート」を選んだ。"""
        ...

    def open_sharing(self) -> None:
        """「曲名認識の改善に協力する」を選んだ。"""
        ...

    def open_sharing_form(self) -> None:
        """送るデータを見せるダイアログで「フォームを開く」を押した。"""
        ...

    def select_intro(self, index: int | None) -> None:
        """「曲名の手動登録」の上から index 番目（0 から）を選んだ。選んでいなければ None。"""
        ...

    def open_intro_naming(self) -> None:
        """「曲名の手動登録」の「曲名を入力」を押した。"""
        ...

    def search_titles(self, text: str) -> None: ...

    def name_play(self, title: str | None) -> None:
        """ダイアログで「記録」を押した。title は一覧で選んだ曲名。"""
        ...

    def open_language_settings(self) -> None: ...

    def open_manual(self) -> None: ...

    def open_stream(self) -> None:
        """「OBS・スマホ向けページを開く」を選んだ。"""
        ...

    def answer_about_updates(self, automatic: bool) -> None:
        """起動時に更新を確認してよいかに答えた。"""
        ...

    def check_updates(self) -> None:
        """設定かメニューの「更新を確認」を押した。"""
        ...

    def open_report_form(self) -> None:
        """「不具合を報告」を選んだ。"""
        ...

    def open_about(self) -> None:
        """「バージョン情報」を選んだ。"""
        ...

    def open_release_notes(self) -> None:
        """バージョン情報の「リリースノートを開く」を押した。"""
        ...

    def skip_update(self, version: Version) -> None: ...

    def open_release(self, version: Version) -> None: ...

    def install_update(self, release: Release) -> None:
        """「更新」を押した。ダウンロードを始める。"""
        ...

    def cancel_update(self) -> None: ...

    def find_switch(self, target: SwitchTarget) -> None:
        """設定の「確認用（preview）に更新」か「正式版に戻す」を押した。調べて、確かめるダイアログを出す。"""
        ...

    def switch_app(self, release: Release) -> None:
        """そのダイアログで「入れ替える」を押した。"""
        ...


def menus(controls: Controls, actions: Actions) -> list[tuple[str, list[MenuItem]]]:
    """メニューバーに左から並べるメニューの名前と、上から並べる項目。項目の数と順番は変わらない。"""
    def explain(name: str) -> str:
        return main_help(name, controls)

    return [
        ("ファイル", [
            MenuItem("監視を停止" if controls.stop else "監視を開始", actions.toggle_monitoring,
                     explain("stop" if controls.stop else "start"), controls.start or controls.stop),
            MenuItem("データフォルダを開く", actions.open_folder, explain("open_folder")),
            MenuItem("記録を読み直す", actions.reload_records, explain("reload"), key="F5"),
            MenuItem("今すぐバックアップ", actions.back_up, explain("backup"), controls.backup),
            MenuItem("設定", actions.open_settings, explain("settings"), controls.settings),
            MenuItem("終了", actions.close, explain("close")),
        ]),
        ("ツール", [
            MenuItem("OBS・スマホ向けページを開く", actions.open_stream, explain("stream"), controls.stream, browser=True),
            MenuItem("成果をツイート", actions.open_tweet, explain("tweet"), controls.tweet, browser=True),
            MenuItem("曲名認識の改善に協力する…", actions.open_sharing, explain("share"), controls.share),
        ]),
        ("ヘルプ", [
            MenuItem("使い方", actions.open_manual, explain("manual"), browser=True),
            MenuItem("不具合を報告", actions.open_report_form, explain("report"), browser=True),
            MenuItem("更新を確認", actions.check_updates, explain("check_updates")),
            MenuItem("バージョン情報", actions.open_about, explain("about")),
        ]),
    ]


class Window(Protocol):
    """ウィンドウ。すべて GUI のスレッドで呼ぶ。"""

    def connect(self, actions: Actions) -> None: ...

    def show_settings(self, form: Form) -> None:
        """設定のダイアログを開く。開いていれば、前に出すだけ。"""
        ...

    def show_settings_message(self, text: str, tab: SettingsTab | None = None) -> None:
        """設定のダイアログに 1 行を出し、tab があればそのタブに切り替える。開いていなければ何もしない。"""
        ...

    def is_settings_open(self) -> bool: ...

    def close_settings(self) -> None: ...

    def show_controls(self, controls: Controls) -> None:
        """ボタンと、メニューの項目（menus）に反映する。"""
        ...

    def show_status(self, text: str, color: str) -> None: ...

    def show_state(self, text: str, color: str) -> None: ...

    def show_song(self, name: str, level: str) -> None:
        """今の曲の、曲名と副題、難易度と★。name は、入らなければ縮める。"""
        ...

    def show_notice(self, text: str) -> None:
        """見落とすと困る知らせを、言語の設定を開くボタンと一緒に出し続ける。空なら消す。"""
        ...

    def ask_about_updates(self) -> None:
        """起動時に更新を確認してよいかを尋ねる。答えずに閉じてもよい。"""
        ...

    def show_update(self, release: Release, current: Version | None, installable: bool) -> None:
        """新しいバージョンを、前に出して知らせる。installable なら「更新」を押せる。"""
        ...

    def show_switch(self, view: SwitchView) -> None:
        """番号の新しさに関係なく入れ替えてよいかを尋ねる。様子は、show_update と同じものに出す。"""
        ...

    def show_update_progress(self, text: str) -> None:
        """「更新」か「入れ替える」を押した後の様子を、同じダイアログに出す。"""
        ...

    def show_update_failure(self, text: str) -> None: ...

    def close_update(self) -> None: ...

    def show_update_check(self, text: str) -> None:
        """更新を確認している様子か結果を、ダイアログに出す。開いていれば、文だけを入れ替える。"""
        ...

    def close_update_check(self) -> None: ...

    def show_about(self, view: AboutView) -> None: ...

    def show_titles(self, titles: list[str]) -> None:
        """設定のダイアログで選べるタイトルを入れ替える。入っているタイトルは変えない。"""
        ...

    def update_log(self, removed: int, added: list[str]) -> None:
        """古いほうから removed 行を消し、added を最後に足す。"""
        ...

    def show_records(self, records: Records, best_note: str, play_note: str, intro_note: str, intro_tab: str) -> None:
        """自己ベスト、プレイ履歴、曲名の手動登録の行をすべて入れ替え、それぞれの表に添える文を出す。

        intro_tab は、曲名の手動登録のタブの名前。
        """
        ...

    def show_chart_table(self, view: ChartView) -> None:
        """難易度表の行をすべて入れ替え、添える文を出す。"""
        ...

    def show_sharing(self, view: SharingView) -> None:
        """送るデータを見せ、フォームを開くかを尋ねる。"""
        ...

    def show_naming(self, view: NamingView) -> None:
        """曲名を入力するダイアログを開く。"""
        ...

    def show_title_choices(self, titles: list[str]) -> None:
        """曲名を入力するダイアログの一覧を入れ替える。"""
        ...

    def show_naming_message(self, text: str) -> None:
        """曲名を入力するダイアログに 1 行を出す。開いていなければ何もしない。"""
        ...

    def close_naming(self) -> None: ...

    def show_undo(self, view: UndoView) -> None:
        """取り込んだ値を削除してよいかを尋ねる。"""
        ...

    def show_undo_message(self, text: str) -> None:
        """そのダイアログに 1 行を出す。開いていなければ何もしない。"""
        ...

    def close_undo(self) -> None: ...

    def call_later(self, milliseconds: int, callback: Callable[[], None]) -> None: ...

    def run(self) -> None:
        """ウィンドウが閉じるまで戻らない。"""
        ...

    def close(self) -> None:
        """すぐに閉じる。何度呼んでもよい。"""
        ...


class Presenter:
    """Actions の実物。監視を待って止まることは無い。"""

    def __init__(
        self, window: Window, monitor: Monitor, desktop: Desktop, clock: Callable[[], datetime],
        preferences: Preferences, updates: UpdateChecker, installer: UpdateInstaller,
        namer: Namer | None = None, pages: PageKeeper | None = None, backup: BackupRunner | None = None,
    ) -> None:
        self._window = window
        self._monitor = monitor
        self._desktop = desktop
        self._clock = clock
        self._preferences = preferences
        self._updates = updates
        self._installer = installer
        self._namer = namer or Namer()
        self._pages = pages or PageKeeper(clock)
        self._backup = backup or BackupRunner(clock)
        self._backup_due = False  # 監視で記録したものを、まだ自動で書き出していない
        self._pages_running = False  # ウィンドウに出している、表示ページを開けるか
        self._naming = False  # 曲名を記録していて、結果を待っている
        self._records = Records()  # 表に出しているもの
        self._selected: int | None = None  # プレイ履歴で選んでいる位置
        self._selected_best: int | None = None  # 自己ベストで選んでいる位置
        self._undoing: tuple[Path, ImportedChart, str] | None = None  # 削除するか尋ねている値と、その保存先と曲名
        self._selected_intro: int | None = None  # 曲名の手動登録で選んでいる位置
        self._target: tuple[Path, Target] | None = None  # 曲名を入力しているものと、その保存先
        self._titles: list[str] = []  # 入力できる曲名
        self._sharing: tuple[Path, list[TaughtTitle]] | None = None  # 見せている、送るデータとその保存先
        self._installing = False
        self._retry_note = ""  # 入れ替えられなかったときに、理由の後ろに続ける文
        self._handing_over = False  # 表示ページを閉じ終えたら、入れ替えを頼む
        self._asked_for_updates = False  # 利用者が「更新を確認」を押し、結果を待っている
        self._new_release: Release | None = None  # 見つけたが、まだ見せていない
        self._status = MonitorStatus.STOPPED  # ウィンドウに出している様子。取り出した知らせに合わせて変える
        self._log_count = 0
        self._records_failure: tuple[str, str] | None = None  # 最後に読めなかったフォルダと理由。読めたら None
        self._chart_failure: tuple[str, ...] | None = None  # 最後に難易度表を読めなかった設定と理由。読めたら None
        self._closing = False
        self._closed = False

    def open(self, form: Form, notice: str = "") -> None:
        """form の設定で始め、知らせを取りに行き始める。監視は始めない。notice は最初にログへ出す文。"""
        self._form = form
        self._window.connect(self)
        self._window.show_state(ScreenState.IDLE, STATE_COLORS[ScreenState.IDLE])
        self._window.show_song(*song_texts(ShownSong()))
        self._refresh()
        if notice:
            self._log(notice)
        self.reload_records()
        self._show_pages()
        if form.check_updates:
            self._updates.start()
        elif not form.updates_asked:
            self._window.ask_about_updates()
        self._poll()

    def start(self) -> None:
        if not self._is_editable():
            return
        self._backup.stop()  # 残りは次の回に写す。終わるのは待たない
        try:
            self._monitor.start(self._form.settings())
        except RuntimeError as error:  # スレッドを作れない
            self._log(f"監視を開始できません: {error}")
            return
        self._take_events()

    def stop(self) -> None:
        self._monitor.stop()
        self._take_events()

    def toggle_monitoring(self) -> None:
        if self._controls().stop:
            self.stop()
        else:
            self.start()

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._installing:
            self._installer.cancel()
        self._backup.stop()
        self._monitor.stop()
        self._refresh()
        self._take_events()

    def open_folder(self) -> None:
        folder = Path(self._form.folder)
        try:
            if folder.is_dir():
                self._desktop.open_folder(folder)
            else:
                self._log(f"データフォルダはまだありません。監視を開始すると作成されます: {folder}")
        except OSError as error:
            self._log(f"データフォルダを開けません: {error.strerror or error}")

    def open_settings(self) -> None:
        if self._is_editable():
            self._window.show_settings(self._form)

    def apply_settings(self, form: Form) -> None:
        if not self._is_editable():
            self._window.show_settings_message("監視中は設定を変更できません")
            return
        if not form.folder.strip():
            self._window.show_settings_message("保存先フォルダを指定してください", SettingsTab.RECORDING)
            return
        form = form.normalized()
        try:
            form.check_images()
            form.check_backup()
        except ValueError as error:
            self._window.show_settings_message(str(error), SettingsTab.RECORDING)
            return
        try:
            form.check()
        except ValueError as error:  # 残りは、キーの割り当てだけ
            self._window.show_settings_message(str(error), SettingsTab.STREAM)
            return
        before = self._form
        self._form = replace(  # ダイアログに無い項目は、開いている間に変わったかもしれない今の値を使う
            form, updates_asked=before.updates_asked or form.check_updates,
            skipped_version=before.skipped_version)
        self._window.close_settings()
        self._show_pages()
        self._refresh()
        try:
            self._preferences.save(self._form)
        except OSError as error:
            self._log(f"設定を保存できません（終了するまでは有効）: {error.strerror or error}")
        else:
            self._log("設定を保存")
        if self._form.folder != before.folder:
            self.reload_records()
        elif (self._form.chart_table, self._form.songs) != (before.chart_table, before.songs):
            self._reload_chart_table()

    def refresh_titles(self) -> None:
        try:
            titles = list(dict.fromkeys(self._desktop.titles()))
        except OSError as error:
            self._window.show_settings_message(f"ウィンドウの一覧を取得できません: {error}")
            return
        self._window.show_titles(titles)
        self._window.show_settings_message(f"ウィンドウの一覧を取得: {len(titles)} 件")

    def open_language_settings(self) -> None:
        try:
            self._desktop.open_language_settings()
        except OSError as error:
            self._log(f"Windows の設定を開けません: {error.strerror or error}")

    def open_manual(self) -> None:
        try:
            self._desktop.open_manual()
        except OSError as error:
            self._log(f"使い方のページを開けません: {error.strerror or error}")

    def open_stream(self) -> None:
        try:
            self._desktop.open_stream()
        except OSError as error:
            self._log(f"OBS・スマホ向けページを開けません: {error.strerror or error}")

    def open_tweet(self) -> None:
        try:
            if text := read_tweet(Path(self._form.folder)):
                self._desktop.open_tweet(text)
        except (OSError, sqlite3.Error) as error:
            self._log(f"ツイートの画面を開けません: {getattr(error, 'strerror', None) or error}")

    def open_sharing(self) -> None:
        if not self._can_share():
            return
        batch = next_batch(self._records.taught)
        self._sharing = Path(self._form.folder), batch
        again = "（以前にもフォームを開いた楽曲です。送信済みの場合、再度送る必要はありません）" if batch[0].opened else ""
        rest = sum(not taught.opened for taught in self._records.taught) - len(batch)
        summary = f"{len(batch)} 曲{again}" + (f"。残りの {rest} 曲は、次回開いたときに送れます" if rest > 0 else "")
        self._window.show_sharing(SharingView(summary, SHARING, sharing_text(batch)))

    def open_sharing_form(self) -> None:
        if self._sharing is None:
            return
        (folder, batch), self._sharing = self._sharing, None
        try:
            self._desktop.open_sharing_form(sharing_text(batch))
        except OSError as error:
            self._log(f"データを送るフォームを開けません: {error.strerror or error}")
            return
        self._log(f"{len(batch)} 曲のデータを入力済みのフォームを開きました。ブラウザで「送信」を押すまで、開発者には届きません")
        try:
            mark_opened(folder, batch)
        except OSError as error:
            self._log(f"フォームを開いたことを記録できません: {error.strerror or error}")
        self.reload_records()

    def answer_about_updates(self, automatic: bool) -> None:
        self._amend(check_updates=automatic, updates_asked=True)
        if automatic:
            self._updates.start()

    def check_updates(self) -> None:
        if self._closing or self._installing:  # 結果を知らせられないか、更新のダイアログの邪魔になる
            return
        self._asked_for_updates = True
        self._answer_check("更新を確認中…")
        self._updates.start()

    def _answer_check(self, text: str) -> None:
        """「更新を確認」への答えを、設定を開いていればそこに、いなければダイアログに出す。"""
        if self._window.is_settings_open():
            self._window.close_update_check()
            self._window.show_settings_message(text)
        else:
            self._window.show_update_check(text)

    def open_report_form(self) -> None:
        try:
            self._desktop.open_report_form(installed_version())
        except OSError as error:
            self._log(f"不具合を報告するフォームを開けません: {error.strerror or error}")

    def open_about(self) -> None:
        version, released = installed_version(), release_date()
        lines = ["Donderfolio", f"バージョン {version or '不明'}"]
        if commit := build_commit():
            lines.append(f"公開前の確認用 {commit}")
        elif released:
            lines.append(f"リリース日 {released}")
        self._window.show_about(AboutView(tuple(lines), notes=version is not None))

    def open_release_notes(self) -> None:
        if (version := installed_version()) is None:
            return
        try:
            self._desktop.open_release(version)
        except OSError as error:
            self._log(f"リリースノートを開けません: {error.strerror or error}")

    def skip_update(self, version: Version) -> None:
        self._amend(skipped_version=str(version))
        self._log(f"バージョン {version} の更新をスキップ")

    def open_release(self, version: Version) -> None:
        try:
            self._desktop.open_release(str(version))
        except OSError as error:
            self._log(f"ダウンロードページを開けません: {error.strerror or error}")

    def install_update(self, release: Release) -> None:
        self._install(release)

    def find_switch(self, target: SwitchTarget) -> None:
        if not self._installer.available:
            self._window.show_settings_message("配布版のアプリでのみ使用できます")
            return
        if reason := self._why_busy("監視中は入れ替えられません"):
            self._window.show_settings_message(reason)
            return
        self._answer_check(f"{target.value}を確認しています…")
        self._updates.find(target)

    def switch_app(self, release: Release) -> None:
        folder, settings = Path(self._form.folder), self._preferences.path
        self._install(release, lambda root: keep_copies(root, folder, settings, self._clock()))

    def _show_switch(self, release: Release) -> None:
        """release に入れ替えてよいかを尋ねる。確認用が今と同じコミットなら、そのことだけを知らせる。"""
        if not self._is_editable():  # 調べている間に監視を始めた。ゲームの前に出さない
            self._log(f"{release.name} への入れ替えを中止: 確認中に、ほかの操作が開始されました")
            return
        commit = build_commit()
        target = SwitchTarget.PREVIEW if release.version is None else SwitchTarget.FORMAL
        if commit and release.commit.startswith(commit):
            self._answer_check(f"現在のアプリと同じコミット（{commit}）のため、入れ替えません")
            return
        self._window.close_update_check()
        self._window.show_settings_message("")
        current = f"バージョン {installed_version() or '不明'}（{f'確認用 {commit}' if commit else '正式版'}）"
        self._window.show_switch(SwitchView(
            SWITCH_TEXTS[target], f"現在: {current}\n入れ替えた後: {release.name}",
            f"{SWITCH_WARNINGS[target]}\n\n{SWITCH_COPIES}", release))

    def _install(self, release: Release, keep: Callable[[Path], object] | None = None) -> None:
        """keep があれば、入れ替える前に呼ぶ。"""
        if self._naming:
            self._window.show_update_failure("曲名を記録しています。完了後に再度お試しください")
            return
        if not self._is_editable():
            self._window.show_update_failure("監視中は更新できません。「停止」を押してから再度お試しください")
            return
        self._installing = True
        self._refresh()
        self._log(f"{release.name} への更新を開始")
        self._retry_note = f"\n{PREVIEW_RETRY}" if release.version is None else ""
        self._installer.start(release, keep)

    def cancel_update(self) -> None:
        if self._installing:
            self._installer.cancel()

    def back_up(self) -> None:
        if not self._why_not_back_up():
            self._start_backup()

    def _start_backup(self) -> None:
        self._backup_due = False
        if plan := self._form.backup():
            self._backup.start(plan)
            self._refresh()

    def _start_backup_if_due(self) -> None:
        """監視で記録したものがあれば、止まった後に書き出す。"""
        if not self._backup_due or self._status != MonitorStatus.STOPPED or self._backup.running:
            return
        if not self._form.backup_auto:
            self._backup_due = False
        elif self._closing:  # 長く待たせないよう、始めの 1 ファイル（SQLite）だけを写す
            self._start_backup()
            self._backup.stop()
        elif self._is_editable():
            self._start_backup()

    def _take_backup(self) -> None:
        if text := self._backup.take():
            self._log(text)
            self._refresh()
        self._start_backup_if_due()

    def select_play(self, index: int | None) -> None:
        self._selected = index
        self._refresh()

    def open_naming(self) -> None:
        if not self._can_name():
            return
        play, folder = self._records.targets[self._selected], Path(self._form.folder)
        picture = title_picture(folder, play)
        row = dict(zip(PLAY_COLUMNS, self._records.plays[self._selected], strict=True))
        shown = [row["日時"], row["難易度"], f"スコア {row['スコア'] or '不明'}", row["王冠"]]
        if play.title is not None:
            shown.append(f"現在の曲名 {play.title}")
        self._show_naming(
            play, "  ".join(filter(None, shown)), picture, NAMING_WITHOUT_PICTURE if picture is None else NAMING)

    def select_best(self, index: int | None) -> None:
        self._selected_best = index
        self._refresh()

    def play_menu(self) -> list[MenuItem]:
        if self._selected is None:
            return []
        controls = self._controls()
        return [
            *self._image_items(self._play_image(), "この記録の画像がありません"),
            _row_item("曲名を修正" if controls.rename else "曲名を入力", self.open_naming, "name", controls)]

    def best_menu(self) -> list[MenuItem]:
        if self._selected_best is None:
            return []
        return [  # どれも選べないことがある。理由を合わせて、ヘルプ欄の 1 行に入る長さにする
            *self._image_items(self._best_image(), "このスコアの画像がありません"),
            _row_item("曲名を修正", self.open_best_naming, "name_best", self._controls()),
            _row_item("削除", self.open_undo, "undo", self._controls())]

    def intro_menu(self) -> list[MenuItem]:
        if self._selected_intro is None:
            return []
        return [_row_item("曲名を入力", self.open_intro_naming, "name_intro", self._controls())]

    def open_play_image(self) -> None:
        if path := self._play_image():
            self._open_image(path)

    def open_best_image(self) -> None:
        if path := self._best_image():
            self._open_image(path)

    def _play_image(self) -> Path | None:
        if self._selected is None:
            return None
        return find_shot(Path(self._form.folder), self._records.shots[self._selected])

    def _best_image(self) -> Path | None:
        if self._selected_best is None:
            return None
        try:
            return find_best_image(Path(self._form.folder), self._records.scores[self._selected_best])
        except (OSError, sqlite3.Error) as error:
            self._log(f"リザルト画像を探せません: {getattr(error, 'strerror', None) or error}")
            return None

    def _image_items(self, path: Path | None, missing: str) -> list[MenuItem]:
        """path が None なら押せない。監視中は、出している間に行が入れ替わることがあるので、開くものをここで決める。"""
        reason = "" if path else missing

        def item(text: str, act: Callable[[Path], None], name: str) -> MenuItem:
            return MenuItem(text, lambda: act(path), _explained(helps.MAIN[name], reason), path is not None,
                            reason=reason, group="リザルト画像の項目")

        return [item("リザルト画像を開く", self._open_image, "open_image"),
                item("リザルト画像をエクスプローラで表示する", self._show_image, "show_image")]

    def _open_image(self, path: Path) -> None:
        try:
            self._desktop.open_image(path)
        except OSError as error:
            self._log(f"リザルト画像を開けません: {error.strerror or error}")

    def _show_image(self, path: Path) -> None:
        try:
            self._desktop.show_in_folder(path)
        except OSError as error:
            self._log(f"リザルト画像をエクスプローラで表示できません: {error.strerror or error}")

    def open_undo(self) -> None:
        if self._why_not_undo():
            return
        title, summary = self._best_summary()
        self._undoing = Path(self._form.folder), self._records.imports[self._selected_best], title
        self._window.show_undo(UndoView(summary, UNDO))

    def _best_summary(self) -> tuple[str, str]:
        """自己ベストで選んでいる行の、曲名と、ダイアログに出す 1 行。"""
        row = dict(zip(BEST_COLUMNS, self._records.bests[self._selected_best], strict=True))
        crown = f"ゲームの王冠 {row['ゲームの王冠']}" if row["ゲームの王冠"] else ""
        shown = [row["曲名"], row["副題"], row["難易度"], f"{row['スコアの種類']} {row['スコア'] or '不明'}", crown]
        return row["曲名"], "  ".join(filter(None, shown))

    def open_best_naming(self) -> None:
        if self._why_not_name_best():
            return
        folder, chart = Path(self._form.folder), self._records.imports[self._selected_best]
        try:
            picture = import_picture(folder, chart)
        except (OSError, sqlite3.Error) as error:
            self._log(f"曲名の画像を読み込めません: {getattr(error, 'strerror', None) or error}")
            return
        self._show_naming(chart, self._best_summary()[1], picture, NAMING_BEST)

    def undo_import(self) -> None:
        if self._undoing is None:
            return
        if not self._is_editable():
            self._window.show_undo_message("監視中は削除できません")
            return
        folder, chart, title = self._undoing
        try:
            undo_import(folder, chart)
        except InputError as error:
            self._log(f"取り込んだ値を削除できません: {error}")
            self._window.show_undo_message(f"削除できませんでした。{error}")
            return
        self._undoing = None
        self._log(f"取り込んだ値を削除: {title}  {course_name(chart.course)}  {chart.score_type}")
        self._window.close_undo()
        self.reload_records()

    def select_intro(self, index: int | None) -> None:
        self._selected_intro = index
        self._refresh()

    def open_intro_naming(self) -> None:
        if not self._can_name_intro():
            return
        intro = self._records.unread[self._selected_intro]
        seen_at, title = self._records.intros[self._selected_intro]
        summary = f"{seen_at}  {_screen_name(intro.select)}" + (f"  リザルトの曲名 {title}" if title else "")
        self._show_naming(intro, summary, intro_picture(intro), NAMING_INTRO)

    def _show_naming(self, target: Target, summary: str, picture: bytes | None, explanation: str) -> None:
        try:
            songs = read_songs(self._form.settings().songs).songs
        except InputError as error:
            self._log(f"曲名を入力できません: {error}")
            return
        self._target = Path(self._form.folder), target
        self._titles = sorted({music.title for music in songs})
        self._window.show_naming(NamingView(
            summary, picture, explanation, self._titles, "曲名を修正" if _has_title(target) else "曲名を入力"))

    def search_titles(self, text: str) -> None:
        found = search_titles(text, self._titles)
        self._window.show_title_choices(found)
        self._window.show_naming_message("" if found else "該当する楽曲がありません。楽曲リストにない楽曲は記録できません")

    def name_play(self, title: str | None) -> None:
        if self._naming or self._target is None:
            return
        if not self._is_editable():
            self._window.show_naming_message("監視中は曲名を入力できません")
            return
        if title is None:
            self._window.show_naming_message("一覧から曲名を選んでください")
            return
        self._naming = True
        self._refresh()
        self._window.show_naming_message("記録しています…")
        self._namer.start(*self._target, title, self._form.settings().songs)

    def _take_named(self) -> None:
        outcome = self._namer.take() if self._naming else None
        if outcome is None:
            return
        self._naming = False
        match outcome:
            case Named() | IntroNamed() | BestNamed():
                self._target = None
                self._log(_named_line(outcome))
                if not self._closing:
                    self._window.close_naming()
                    self.reload_records()
            case NamingFailed(reason):
                self._log(f"曲名を記録できません: {reason}")
                if not self._closing:
                    self._window.show_naming_message(f"記録できませんでした。{reason}")
        self._refresh()

    def _can_name(self) -> bool:
        return not self._why_not_name()

    def _can_share(self) -> bool:
        return not self._why_not_share()

    def _can_name_intro(self) -> bool:
        return not self._why_not_name_intro()

    # 押せない理由。空なら押せる

    def _why_not_name(self) -> str:
        return self._why_busy("監視中は曲名を入力できません") or (
            "「プレイ履歴」で行を選んでください" if self._selected is None else "")

    def _why_not_undo(self) -> str:
        if busy := self._why_busy("監視中は修正・削除できません"):
            return busy
        if self._selected_best is None:
            return "「自己ベスト」で行を選んでください"
        return "" if self._records.imports[self._selected_best] else "取り込んだ値がありません"

    def _why_not_name_best(self) -> str:
        if reason := self._why_not_undo():
            return reason
        return "" if self._records.imports[self._selected_best].fixable else "曲名の画像がないため、「削除」を使ってください"

    def _why_not_name_intro(self) -> str:
        return self._why_busy("監視中は曲名を入力できません") or (
            f"「{INTRO_TAB}」で行を選んでください" if self._selected_intro is None else "")

    def _why_not_share(self) -> str:
        if busy := self._why_busy("監視中は選べません"):
            return busy
        if not self._desktop.can_share():
            return "データを送るフォームがありません"
        return "" if self._records.taught else "送れる楽曲がありません。曲名を入力すると送れます"

    def _why_not_stop(self) -> str:
        if self._closing:
            return CLOSING_REASON
        if self._status == MonitorStatus.STOPPING:
            return STOPPING_REASON
        return "監視していません" if self._status == MonitorStatus.STOPPED else ""

    def _why_not_tweet(self) -> str:
        if self._closing:
            return CLOSING_REASON
        return "" if self._records.plays else "プレイ履歴がありません"

    def _why_not_stream(self) -> str:
        if self._closing:
            return CLOSING_REASON
        if self._pages_running:
            return ""
        if not self._form.stream:
            return f"設定で「{STREAM_TEXT}」をオンにしてください"
        if self._installing:
            return INSTALLING_REASON
        return "準備中か、開始できませんでした（詳細は「ログ」タブ）"

    def _why_not_back_up(self) -> str:
        if busy := self._why_busy("監視中はバックアップできません"):
            return busy
        if not self._form.backup_folder:
            return f"設定の「{SettingsTab.RECORDING}」で「{BACKUP_FOLDER_TEXT}」を選んでください"
        return "バックアップしています" if self._backup.running else ""

    def _why_busy(self, monitoring: str) -> str:
        """止まっているときだけできることを、今できない理由。monitoring は、監視中のときの理由。"""
        if self._closing:
            return CLOSING_REASON
        if self._installing:
            return INSTALLING_REASON
        if self._naming:
            return "曲名を記録しています"
        if self._status == MonitorStatus.STOPPING:
            return STOPPING_REASON
        return "" if self._status == MonitorStatus.STOPPED else monitoring

    def _amend(self, **values: str | bool) -> None:
        self._form = replace(self._form, **values)
        try:
            self._preferences.amend(**values)
        except (OSError, ValueError) as error:
            self._log(f"設定を保存できません（終了するまでは有効）: {getattr(error, 'strerror', None) or error}")

    def reload_records(self) -> None:
        self._reload_plays()
        self._reload_chart_table()

    def _reload_chart_table(self) -> None:
        """読めなくても、ほかのタブと監視には影響させない。"""
        form = self._form
        if not form.chart_table:
            self._chart_failure = None
            self._window.show_chart_table(ChartView((), NO_CHART_TABLE))
            return
        try:
            view = read_chart_view(Path(form.folder), Path(form.chart_table), form.settings().songs)
        except (InputError, OSError, sqlite3.Error) as error:
            reason = getattr(error, "strerror", None) or str(error)
            failure = (form.folder, form.chart_table, form.songs, reason)
            if failure != self._chart_failure:
                self._chart_failure = failure
                self._log(f"難易度表を表示できません: {reason}")
            self._window.show_chart_table(ChartView((), "難易度表を表示できません（詳細は「ログ」タブ）"))
            return
        self._chart_failure = None
        self._window.show_chart_table(view)

    def _reload_plays(self) -> None:
        folder = self._form.folder
        try:
            records = read_records(Path(folder), PLAY_LIMIT)
        except (OSError, sqlite3.Error) as error:
            failure = (folder, getattr(error, "strerror", None) or str(error))
            if failure != self._records_failure:
                self._records_failure = failure
                self._log(f"記録の読み込みに失敗: {failure[1]}")
            note = "記録の読み込みに失敗（詳細は「ログ」タブ）"
            self._show_records(Records(), note, note, note)
            return
        self._records_failure = None
        bests, plays = len(records.bests), len(records.plays)
        limit = f"最新 {PLAY_LIMIT} 件まで表示"
        self._show_records(
            records,
            f"{bests} 件。ゲーム内の自己ベストとは異なる場合があります。" if bests else "自己ベストなし",
            f"{plays} 件（{limit}）。停止中は曲名を入力・修正できます。" if plays else f"プレイ履歴なし。{limit}",
            f"{len(records.intros)} 件。選曲画面かプレイ開始画面で曲名が不明だった楽曲です。停止中に手動で曲名を入力できます。"
            if records.intros else "選曲画面かプレイ開始画面で曲名が不明だった楽曲なし。該当する楽曲がある場合、ここで手動で曲名を入力できます。",
        )

    def _show_records(self, records: Records, best_note: str, play_note: str, intro_note: str) -> None:
        self._records = records
        self._selected = self._selected_best = self._selected_intro = None  # 行が入れ替わり、選択は消える
        count = len(records.intros)
        self._window.show_records(
            records, best_note, play_note, intro_note, f"{INTRO_TAB} ({count})" if count else INTRO_TAB)
        self._refresh()

    def _show_pages(self) -> None:
        """今の設定で表示ページを出す。変わっていなければ、つながっているページを切らない。"""
        settings = self._form.settings()
        self._pages.show(None if settings.stream_port is None else PageSettings(
            settings.folder / DATABASE, settings.stream_port, settings.stream_lan, shown_shots(settings)))

    def _take_pages(self) -> None:
        for text in self._pages.take_logs():
            self._log(text)
        if self._pages.running != self._pages_running:
            self._refresh()

    def _poll(self) -> None:
        try:
            self._take_pages()
            self._take_named()
            self._take_events()
            self._take_update()
        finally:  # 途中で失敗しても、ウィンドウを閉じられなくならないように続ける
            if not self._closed:
                self._window.call_later(POLL_MS, self._poll)

    def _take_events(self) -> None:
        events = self._monitor.take_events()
        for event in events:
            self._handle(event)
        recorded = any(isinstance(event, ResultRecorded | BestImported) for event in events)
        self._backup_due = self._backup_due or recorded
        # 何件届いても、読むのは 1 回。途中でやめたプレイの、演奏の前の画面は、結果が届かないので、止めたときに出す
        stopped = StatusChanged(MonitorStatus.STOPPED) in events and not self._closing
        if stopped or recorded:
            self.reload_records()
        self._take_backup()
        if self._closing and self._status == MonitorStatus.STOPPED and not self._closed:
            self._pages.close()  # 監視の最後の結果も送れるよう、監視が止まってから閉じる
            if self._pages.stopped and not self._backup.running:
                self._take_pages()
                self._closed = True
                self._window.close()

    def _take_update(self) -> None:
        if self._closing:  # 知らせる相手のウィンドウが、もう無いことがある
            return
        for event in self._installer.take_events() if self._installing else []:
            self._handle_install(event)
        self._hand_over_if_ready()
        if outcome := self._updates.take():
            self._handle_update(outcome)
        if self._new_release and self._is_editable():  # 監視中に出すと、遊んでいるゲームの前に出てしまう
            release, self._new_release = self._new_release, None
            self._window.show_update(release, self._updates.current, self._installer.available)

    def _handle_install(self, event: InstallEvent) -> None:
        match event:
            case Downloading(done, total):
                self._window.show_update_progress(f"ダウンロード中… {done / 2**20:.0f} / {total / 2**20:.0f} MB")
            case Preparing():
                self._window.show_update_progress("更新の準備中…")
            case ReadyToClose():
                self._handing_over = True
                self._pages.close()
                self._hand_over_if_ready()
            case InstallFailed(reason):
                self._end_install()
                self._log(f"更新に失敗: {reason}")
                self._window.show_update_failure(f"更新できませんでした。アプリは元のままです。\n{reason}{self._retry_note}")
                self._refresh()
            case InstallCancelled():
                self._end_install()
                self._log("更新をキャンセル")
                self._window.close_update()
                self._refresh()

    def _hand_over_if_ready(self) -> None:
        """サーバと SQLite を閉じ終えてから、入れ替えを頼む。"""
        if not self._handing_over or not self._pages.stopped:
            return
        self._handing_over = False
        if self._installer.hand_over():
            self._installing = False
            self.close()

    def _end_install(self) -> None:
        """入れ替えなかったので、閉じた表示ページも元に戻す。"""
        self._installing = self._handing_over = False
        self._show_pages()

    def _handle_update(self, outcome: Outcome) -> None:
        match outcome:
            case SwitchFound(release):
                self._show_switch(release)
                return
            case SwitchNotFound(target, reason):
                self._log(text := f"{target.value}に入れ替えられません: {reason}")
                if self._is_editable():
                    self._answer_check(text)
                return
        asked, self._asked_for_updates = self._asked_for_updates, False
        match outcome:
            case UpdateFound(release):
                skipped = Version.parse(self._form.skipped_version)
                if not asked and skipped and release.version <= skipped:
                    return
                text = f"新しいバージョンがあります: {release.version}"
                self._new_release = release
                self._log(text)
            case NoUpdate():
                text = f"新しいバージョンはありません（現在のバージョン: {self._updates.current}）"
            case CheckFailed(reason):
                text = f"更新を確認できません: {reason}"
                self._log(text)
        if not asked:
            return
        if isinstance(outcome, UpdateFound) and not self._window.is_settings_open():
            self._window.close_update_check()  # 代わりに、更新のダイアログを出す。監視中なら、止めてから
        else:
            self._answer_check(text)

    def _handle(self, event: MonitorEvent) -> None:
        match event:
            case StatusChanged(status):
                self._status = status
                if status == MonitorStatus.STARTING:  # 止めた後も残し、始め直したときに確かめ直す
                    self._window.show_notice("")
                if status in (MonitorStatus.STARTING, MonitorStatus.STOPPED):
                    self._window.show_song(*song_texts(ShownSong()))
                self._refresh()
            case StateChanged(state):
                self._window.show_state(state, STATE_COLORS[state])
                self._log(f"状態: {state}")
            case SongChanged(song):  # 曲を選ぶたびに届くので、ログには出さない
                self._window.show_song(*song_texts(song))
            case PlayStarted(payload):
                if payload["music"]["title"] is not None:
                    self._log(f"曲名 {payload['music']['title']}")
            case ResultRecorded(payload):
                self._log(result_line(payload, with_title=True))
            case BestImported(line):
                self._log(line)
            case OcrMissing():
                self._window.show_notice(OCR_MISSING)
            case Logged(text):
                self._log(text)
            case Failed(reason):
                starting = self._status == MonitorStatus.STARTING
                self._log(f"{'監視を開始できません' if starting else '監視が停止'}: {reason}")

    def _refresh(self) -> None:
        self._pages_running = self._pages.running
        status = CLOSING if self._closing else self._status
        self._window.show_status(status, STATUS_COLORS[status])
        self._window.show_controls(self._controls())

    def _is_editable(self) -> bool:
        return not self._why_busy("監視中")

    def _controls(self) -> Controls:
        return Controls.decided(
            rename=self._selected is not None and _has_title(self._records.targets[self._selected]),
            start=self._why_busy("すでに監視しています"),
            stop=self._why_not_stop(),
            settings=self._why_busy("監視中は変更できません"),
            name=self._why_not_name(),
            tweet=self._why_not_tweet(),
            share=self._why_not_share(),
            name_best=self._why_not_name_best(),
            undo=self._why_not_undo(),
            name_intro=self._why_not_name_intro(),
            stream=self._why_not_stream(),
            backup=self._why_not_back_up(),
        )

    def _log(self, text: str) -> None:
        time = f"{self._clock():%Y-%m-%d %H:%M:%S}"
        # 改行を含む文も 1 行ずつ数える
        added = [f"{time} {line}" for line in text.splitlines()][-LOG_LINES:]
        removed = max(0, self._log_count + len(added) - LOG_LINES)
        self._log_count += len(added) - removed
        self._window.update_log(removed, added)


def _has_title(target: Target) -> bool:
    return isinstance(target, ImportedChart) or (isinstance(target, PlayToName) and target.title is not None)


def _screen_name(select: bool) -> str:
    return "選曲画面" if select else "プレイ開始画面"


def _row_item(text: str, act: Callable[[], None], name: str, controls: Controls) -> MenuItem:
    """行のメニューの項目。押せるかと理由を controls に合わせる。name は Controls のもの。"""
    reason = controls.reasons[name]
    return MenuItem(text, act, main_help(name, controls), not reason, reason=reason)


def _named_line(named: Named | IntroNamed | BestNamed) -> str:
    if isinstance(named, IntroNamed):
        return f"{_screen_name(named.select)}の曲名を学習: {named.title}。次回から自動で特定されます"
    if isinstance(named, BestNamed):
        parts = [f"取り込んだ値の曲名を修正: {named.title}（{named.count} 件）", "次回から自動で特定されます"]
        if not named.unique:
            parts.append("同じ曲名の楽曲が 2 つ以上あるため、前の楽曲から除くのみとしました。"
                         "選曲画面でその譜面を選ぶと、再度取り込まれます")
        if named.left:
            parts.append(f"`scores.tsv` の値などが混ざっているため、修正できなかった値が {named.left} 件あります")
        return "。".join(parts)
    parts = [f"曲名を記録: {named.title}（{named.count} 件）"]
    if named.learned:
        parts.append("次回から自動で特定されます")
    if not named.unique:
        parts.append("同じ曲名の楽曲が 2 つ以上あるため、自己ベストには反映されません")
    if named.unread:
        parts.append(f"画像を読み込めず、同じ楽曲か確認できなかった記録が {named.unread} 件あります")
    return "。".join(parts)
