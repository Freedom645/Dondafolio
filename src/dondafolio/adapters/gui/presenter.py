"""ウィンドウに何を出し、いつどのボタンを押せるかを決める。tkinter には触れない。"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from ...domain.screen import ScreenState
from ..monitor import (
    Failed,
    Logged,
    Monitor,
    MonitorEvent,
    MonitorStatus,
    PlayStarted,
    ResultRecorded,
    StateChanged,
    StatusChanged,
)
from ..settings import WatchSettings
from ..songs import BUNDLED_SONGS
from ..watch import result_line
from .records import Records, read_records

LOG_LINES = 1000  # ログに残す行数。超えたら古い行から消す
PLAY_LIMIT = 500  # プレイ履歴に出す件数
POLL_MS = 100  # 監視で起きたことを取りに行く間隔（ミリ秒）
CLOSING = "終了処理中…（完了後に閉じます）"


class SongChoice(StrEnum):
    NONE = "使用しない"
    BUNDLED = "標準"
    FILE = "ファイルを指定"


@dataclass(frozen=True)
class Form:
    """ウィンドウの各欄の値。"""

    folder: str = ""
    title: str = ""
    record: bool = False
    templates: str = ""  # 空なら認識用データを使わない
    song_choice: SongChoice = SongChoice.NONE
    songs: str = ""  # song_choice が FILE のときだけ使う

    def missing(self) -> list[str]:
        """始めるのに足りないもの。"""
        missing = []
        if not self.folder.strip():
            missing.append("保存先フォルダ")
        if not self.title.strip():
            missing.append("ウィンドウタイトル")
        if self.record and self.song_choice == SongChoice.FILE and not self.songs.strip():
            missing.append("楽曲リストのファイル")
        return missing

    def settings(self) -> WatchSettings:
        """足りないものが無いときに呼ぶ。記録しないなら、認識用データと楽曲リストは欄に残っていても使わない。"""
        if not self.record:
            return WatchSettings(Path(self.folder), self.title)
        songs = {SongChoice.NONE: None, SongChoice.BUNDLED: BUNDLED_SONGS, SongChoice.FILE: Path(self.songs)}
        templates = Path(self.templates) if self.templates.strip() else None
        return WatchSettings(Path(self.folder), self.title, True, templates, songs[self.song_choice])


@dataclass(frozen=True)
class Controls:
    """押せるか、変えられるか。"""

    start: bool
    stop: bool
    settings: bool  # 保存先、ウィンドウタイトル、記録するか
    record_settings: bool  # 認識用データと、楽曲リストの選び方
    song_file: bool


class Actions(Protocol):
    """利用者がしたことを、ウィンドウから知らせる先。"""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def close(self) -> None: ...

    def refresh_titles(self) -> None: ...

    def form_changed(self) -> None:
        """記録するかか、楽曲リストの選び方が変わった。"""
        ...

    def folder_changed(self) -> None:
        """保存先フォルダが変わった。同じ値のままで呼んでもよい。"""
        ...

    def reload_records(self) -> None: ...


class Window(Protocol):
    """ウィンドウ。すべて GUI のスレッドで呼ぶ。"""

    def connect(self, actions: Actions) -> None: ...

    def form(self) -> Form: ...

    def show_form(self, form: Form) -> None: ...

    def show_controls(self, controls: Controls) -> None: ...

    def show_status(self, text: str) -> None: ...

    def show_state(self, text: str) -> None: ...

    def show_titles(self, titles: list[str]) -> None:
        """選べるタイトルを入れ替える。入っているタイトルは変えない。"""
        ...

    def update_log(self, removed: int, added: list[str]) -> None:
        """古いほうから removed 行を消し、added を最後に足す。"""
        ...

    def show_records(self, records: Records, best_note: str, play_note: str) -> None:
        """自己ベストとプレイ履歴の行をすべて入れ替え、それぞれの表に添える文を出す。"""
        ...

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
        self, window: Window, monitor: Monitor, titles: Callable[[], list[str]], clock: Callable[[], datetime]
    ) -> None:
        """titles は見えているウィンドウタイトルを返す。取れなければ OSError。"""
        self._window = window
        self._monitor = monitor
        self._titles = titles
        self._clock = clock
        self._status = MonitorStatus.STOPPED  # ウィンドウに出している様子。取り出した知らせに合わせて変える
        self._with_title = False
        self._log_count = 0
        self._records_folder = ""  # 一覧に出しているフォルダ
        self._records_failure: tuple[str, str] | None = None  # 最後に読めなかったフォルダと理由。読めたら None
        self._closing = False
        self._closed = False

    def open(self, form: Form) -> None:
        """始めの値を出し、監視の知らせを取りに行き始める。監視は始めない。"""
        self._window.connect(self)
        self._window.show_form(form)
        self._window.show_state(ScreenState.IDLE)
        self._refresh()
        self.reload_records()
        self._poll()

    def start(self) -> None:
        if self._status != MonitorStatus.STOPPED or self._closing:
            return
        form = self._window.form()
        if missing := form.missing():
            self._log(f"監視を開始できません。未設定: {'、'.join(missing)}")
            return
        settings = form.settings()
        try:
            started = self._monitor.start(settings)
        except RuntimeError as error:  # スレッドを作れない
            self._log(f"監視を開始できません: {error}")
            return
        if started:
            self._with_title = settings.songs is not None
        self._take_events()

    def stop(self) -> None:
        self._monitor.stop()
        self._take_events()

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._monitor.stop()
        self._refresh()
        self._take_events()

    def refresh_titles(self) -> None:
        try:
            titles = list(dict.fromkeys(self._titles()))
        except OSError as error:
            self._log(f"ウィンドウの一覧を取得できません: {error}")
            return
        self._window.show_titles(titles)
        self._log(f"ウィンドウの一覧を更新: {len(titles)} 件")

    def form_changed(self) -> None:
        self._window.show_controls(self._controls())

    def folder_changed(self) -> None:
        if self._window.form().folder != self._records_folder:
            self.reload_records()

    def reload_records(self) -> None:
        self._records_folder = folder = self._window.form().folder
        if not folder.strip():
            note = "保存先フォルダを指定すると表示されます"
            self._window.show_records(Records(), note, note)
            return
        try:
            records = read_records(Path(folder), PLAY_LIMIT)
        except (OSError, sqlite3.Error) as error:
            failure = (folder, getattr(error, "strerror", None) or str(error))
            if failure != self._records_failure:
                self._records_failure = failure
                self._log(f"記録の読み込みに失敗: {failure[1]}")
            note = "記録の読み込みに失敗（詳細は「ログ」タブ）"
            self._window.show_records(Records(), note, note)
            return
        self._records_failure = None
        bests, plays = len(records.bests), len(records.plays)
        limit = f"新しい順に {PLAY_LIMIT} 件まで表示"
        self._window.show_records(
            records,
            f"{bests} 件。ゲーム内の自己ベストとは異なる場合があります" if bests else "自己ベストなし",
            f"{plays} 件。{limit}" if plays else f"プレイ履歴なし。{limit}",
        )

    def _poll(self) -> None:
        try:
            self._take_events()
        finally:  # 途中で失敗しても、ウィンドウを閉じられなくならないように続ける
            if not self._closed:
                self._window.call_later(POLL_MS, self._poll)

    def _take_events(self) -> None:
        events = self._monitor.take_events()
        for event in events:
            self._handle(event)
        if any(isinstance(event, ResultRecorded) for event in events):  # 何件届いても、読むのは 1 回
            self.reload_records()
        if self._closing and self._status == MonitorStatus.STOPPED and not self._closed:
            self._closed = True
            self._window.close()

    def _handle(self, event: MonitorEvent) -> None:
        match event:
            case StatusChanged(status):
                self._status = status
                self._refresh()
            case StateChanged(state):
                self._window.show_state(state)
                self._log(f"状態: {state}")
            case PlayStarted(payload):
                if payload["music"]["title"] is not None:
                    self._log(f"曲名 {payload['music']['title']}")
            case ResultRecorded(payload):
                self._log(result_line(payload, with_title=self._with_title))
            case Logged(text):
                self._log(text)
            case Failed(reason):
                starting = self._status == MonitorStatus.STARTING
                self._log(f"{'監視を開始できません' if starting else '監視が停止'}: {reason}")

    def _refresh(self) -> None:
        self._window.show_status(CLOSING if self._closing else self._status)
        self._window.show_controls(self._controls())

    def _controls(self) -> Controls:
        form = self._window.form()
        editable = self._status == MonitorStatus.STOPPED and not self._closing
        return Controls(
            start=editable,
            stop=self._status in (MonitorStatus.STARTING, MonitorStatus.RUNNING) and not self._closing,
            settings=editable,
            record_settings=editable and form.record,
            song_file=editable and form.record and form.song_choice == SongChoice.FILE,
        )

    def _log(self, text: str) -> None:
        time = f"{self._clock():%Y-%m-%d %H:%M:%S}"
        # 改行を含む文も 1 行ずつ数える
        added = [f"{time} {line}" for line in text.splitlines()][-LOG_LINES:]
        removed = max(0, self._log_count + len(added) - LOG_LINES)
        self._log_count += len(added) - removed
        self._window.update_log(removed, added)
