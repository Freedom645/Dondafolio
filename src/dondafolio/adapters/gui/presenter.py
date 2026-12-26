"""ウィンドウに何を出し、いつどのボタンを押せるかを決める。tkinter には触れない。"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from ...domain.screen import ScreenState
from ..monitor import (
    Failed,
    Logged,
    Monitor,
    MonitorEvent,
    MonitorStatus,
    OcrMissing,
    PlayStarted,
    ResultRecorded,
    StateChanged,
    StatusChanged,
)
from ..watch import result_line
from .preferences import Form
from .records import Records, read_records

LOG_LINES = 1000  # ログに残す行数。超えたら古い行から消す
PLAY_LIMIT = 500  # プレイ履歴に出す件数
POLL_MS = 100  # 監視で起きたことを取りに行く間隔（ミリ秒）
CLOSING = "終了処理中…（完了後に閉じます）"
OCR_MISSING = "日本語 OCR が使用できないため、曲名と自己ベストを記録できません（学習済みの楽曲を除く）"


@dataclass(frozen=True)
class Controls:
    """押せるか。"""

    start: bool
    stop: bool
    settings: bool


class Actions(Protocol):
    """利用者がしたことを、ウィンドウから知らせる先。"""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def close(self) -> None: ...

    def open_settings(self) -> None: ...

    def apply_settings(self, form: Form) -> None:
        """ダイアログで「保存」を押した。使えない値なら、ダイアログを開いたまま理由を出す。"""
        ...

    def refresh_titles(self) -> None: ...

    def reload_records(self) -> None: ...

    def open_language_settings(self) -> None: ...

    def open_manual(self) -> None: ...


class Window(Protocol):
    """ウィンドウ。すべて GUI のスレッドで呼ぶ。"""

    def connect(self, actions: Actions) -> None: ...

    def show_settings(self, form: Form) -> None:
        """設定のダイアログを開く。開いていれば、前に出すだけ。"""
        ...

    def show_settings_message(self, text: str) -> None:
        """設定のダイアログに 1 行を出す。開いていなければ何もしない。"""
        ...

    def close_settings(self) -> None: ...

    def show_controls(self, controls: Controls) -> None: ...

    def show_status(self, text: str) -> None: ...

    def show_state(self, text: str) -> None: ...

    def show_notice(self, text: str) -> None:
        """見落とすと困る知らせを、言語の設定を開くボタンと一緒に出し続ける。空なら消す。"""
        ...

    def show_titles(self, titles: list[str]) -> None:
        """設定のダイアログで選べるタイトルを入れ替える。入っているタイトルは変えない。"""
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
        self, window: Window, monitor: Monitor, titles: Callable[[], list[str]], clock: Callable[[], datetime],
        save: Callable[[Form], None], open_language_settings: Callable[[], None],
        open_manual: Callable[[], None],
    ) -> None:
        """titles は見えているウィンドウタイトルを返す。取れなければ OSError。save は設定を残す。残せなければ OSError。

        open_language_settings は Windows の設定を、open_manual は使い方のページを開く。開けなければ OSError。
        """
        self._window = window
        self._monitor = monitor
        self._titles = titles
        self._clock = clock
        self._save = save
        self._open_language_settings = open_language_settings
        self._open_manual = open_manual
        self._status = MonitorStatus.STOPPED  # ウィンドウに出している様子。取り出した知らせに合わせて変える
        self._log_count = 0
        self._records_failure: tuple[str, str] | None = None  # 最後に読めなかったフォルダと理由。読めたら None
        self._closing = False
        self._closed = False

    def open(self, form: Form, notice: str = "") -> None:
        """form の設定で始め、監視の知らせを取りに行き始める。監視は始めない。notice は最初にログへ出す文。"""
        self._form = form
        self._window.connect(self)
        self._window.show_state(ScreenState.IDLE)
        self._refresh()
        if notice:
            self._log(notice)
        self.reload_records()
        self._poll()

    def start(self) -> None:
        if not self._is_editable():
            return
        try:
            self._monitor.start(self._form.settings())
        except RuntimeError as error:  # スレッドを作れない
            self._log(f"監視を開始できません: {error}")
            return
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

    def open_settings(self) -> None:
        if self._is_editable():
            self._window.show_settings(self._form)

    def apply_settings(self, form: Form) -> None:
        if not self._is_editable():
            self._window.show_settings_message("監視中は設定を変更できません")
            return
        if not form.folder.strip():
            self._window.show_settings_message("保存先フォルダを指定してください")
            return
        before, self._form = self._form, form.normalized()
        self._window.close_settings()
        try:
            self._save(self._form)
        except OSError as error:
            self._log(f"設定を保存できません（終了するまでは有効）: {error.strerror or error}")
        else:
            self._log("設定を保存")
        if self._form.folder != before.folder:
            self.reload_records()

    def refresh_titles(self) -> None:
        try:
            titles = list(dict.fromkeys(self._titles()))
        except OSError as error:
            self._window.show_settings_message(f"ウィンドウの一覧を取得できません: {error}")
            return
        self._window.show_titles(titles)
        self._window.show_settings_message(f"ウィンドウの一覧を更新: {len(titles)} 件")

    def open_language_settings(self) -> None:
        try:
            self._open_language_settings()
        except OSError as error:
            self._log(f"Windows の設定を開けません: {error.strerror or error}")

    def open_manual(self) -> None:
        try:
            self._open_manual()
        except OSError as error:
            self._log(f"使い方のページを開けません: {error.strerror or error}")

    def reload_records(self) -> None:
        folder = self._form.folder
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
                if status == MonitorStatus.STARTING:  # 止めた後も残し、始め直したときに確かめ直す
                    self._window.show_notice("")
                self._refresh()
            case StateChanged(state):
                self._window.show_state(state)
                self._log(f"状態: {state}")
            case PlayStarted(payload):
                if payload["music"]["title"] is not None:
                    self._log(f"曲名 {payload['music']['title']}")
            case ResultRecorded(payload):
                self._log(result_line(payload, with_title=True))
            case OcrMissing():
                self._window.show_notice(OCR_MISSING)
            case Logged(text):
                self._log(text)
            case Failed(reason):
                starting = self._status == MonitorStatus.STARTING
                self._log(f"{'監視を開始できません' if starting else '監視が停止'}: {reason}")

    def _refresh(self) -> None:
        self._window.show_status(CLOSING if self._closing else self._status)
        self._window.show_controls(self._controls())

    def _is_editable(self) -> bool:
        return self._status == MonitorStatus.STOPPED and not self._closing

    def _controls(self) -> Controls:
        editable = self._is_editable()
        return Controls(
            start=editable,
            stop=self._status in (MonitorStatus.STARTING, MonitorStatus.RUNNING) and not self._closing,
            settings=editable,
        )

    def _log(self, text: str) -> None:
        time = f"{self._clock():%Y-%m-%d %H:%M:%S}"
        # 改行を含む文も 1 行ずつ数える
        added = [f"{time} {line}" for line in text.splitlines()][-LOG_LINES:]
        removed = max(0, self._log_count + len(added) - LOG_LINES)
        self._log_count += len(added) - removed
        self._window.update_log(removed, added)
