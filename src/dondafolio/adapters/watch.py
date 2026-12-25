"""画面を見続けて `state.txt` を書き、頼まれればリザルトも記録する。使い方は docs/watch.md。"""
import contextlib
import sqlite3
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Protocol

import numpy as np

from ..application.ports import TextReader, WindowFinder
from ..application.recording import PlayRecorder
from ..application.song_identifying import SongIdentifier
from ..application.watching import ScreenWatcher
from ..domain.play import PlayResult
from ..domain.screen import ScreenState
from .files import FileOutputs
from .recorder import DATABASE, ResultOutput, check_database
from .songs import SongList
from .store import Store
from .vision.result_reader import TemplateResultReader
from .vision.screen_reader import LayoutScreenReader
from .vision.templates import Templates
from .vision.title_ocr import ResultTitleCutter


class Desktop(Protocol):
    """窓のある画面。使えなければ、どのメソッドも OSError。"""

    def titles(self) -> list[str]:
        """見えている窓の題名。"""
        ...

    def finder(self, title: str) -> WindowFinder:
        ...


class WindowsDesktop:
    """Desktop の実物。infra は使うときに読み込む。"""

    def titles(self) -> list[str]:
        from ..infra.windows import WindowsApi

        return [window.title for window in WindowsApi().list_windows()]

    def finder(self, title: str) -> WindowFinder:
        from ..infra.capture import TitledWindowFinder

        return TitledWindowFinder(title)


def open_windows_ocr() -> TextReader:
    """Windows 標準の日本語の OCR。使えなければ OSError。infra は使うときに読み込む。"""
    from ..infra.ocr import JapaneseOcr

    return JapaneseOcr()


class StateOutput:
    """今の状態を `state.txt` と標準出力に出す。書けなかった状態は覚えておき、retry で書き直す。"""

    def __init__(self, files: FileOutputs) -> None:
        self._files = files
        self._state = ScreenState.IDLE  # FileOutputs が作られたときに書いた状態
        self._failure: str | None = None
        _say(self._state)

    def change(self, state: ScreenState) -> None:
        if state == self._state:
            return
        self._state = state
        self.retry()
        _say(state)

    def retry(self) -> None:
        """`state.txt` が今の状態と違えば書く。同じなら何もしない。"""
        try:
            self._files.write_state(self._state)
        except OSError as error:
            failure = f"state.txt に書けない: {error.strerror or error}"
            if failure != self._failure:
                log(failure)
            self._failure = failure
        else:
            self._failure = None


class SpokenResultOutput(ResultOutput):
    """結果を残した後、標準出力に 1 行出す。"""

    def result_decided(self, result: PlayResult, at: datetime, image: np.ndarray) -> dict:
        payload = super().result_decided(result, at, image)
        print(_result_line(payload, with_title=self._identify is not None), flush=True)
        return payload


def watch(
    folder: Path,
    title: str,
    desktop: Desktop,
    wait: Callable[[float], object],
    clock: Callable[[], datetime],
    templates: Templates | None = None,
    songs: SongList | None = None,
    open_ocr: Callable[[], TextReader] = open_windows_ocr,
) -> None:
    """KeyboardInterrupt まで続ける。始められなければ OSError。

    templates を渡すとリザルトも記録する。空なら画像を撮り、見本の要らない項目だけを読む。
    songs は、templates と一緒に渡す曲リスト。渡すと曲名も残す。open_ocr はそのときだけ呼ぶ。
    """
    finder = desktop.finder(title)
    ocr = None if songs is None else open_ocr()
    try:
        files = FileOutputs(folder)
    except OSError as error:
        raise OSError(f"出力先に書けない: {folder}: {error.strerror or error}") from error
    if templates is not None:
        try:
            check_database(folder)
        except (OSError, sqlite3.Error) as error:
            raise OSError(f"SQLite を開けない: {folder}: {error}") from error

    # 登録と逆の順に、どれかが失敗しても全部を行う
    with contextlib.ExitStack() as cleanup:
        identify = None
        if songs is not None:
            try:
                store = Store(folder / DATABASE)
                cleanup.callback(_clean_up, store.close)
                musics = store.register_songs(songs.songs)
            except (OSError, sqlite3.Error) as error:
                raise OSError(f"曲リストを SQLite に登録できない: {folder}: {error}") from error
            if songs.untitled_rows:
                log(f"曲リストに title が空の行があり、使わなかった: {songs.untitled_rows} 行")
            identify = SongIdentifier(ResultTitleCutter(), store, ocr, musics, log).identify
        state_output = StateOutput(files)
        cleanup.callback(state_output.change, ScreenState.IDLE)
        recorder = None
        if templates is not None:
            if not templates:
                log("見本が無いので、画像を撮り、スコアの種類・オート・サポートのほかは空のまま残す。見本の作り方は docs/watch.md")
            results = SpokenResultOutput(folder, files, log, identify)
            cleanup.callback(_clean_up, results.close)
            # 保存の途中で止められると、recorder はもう知らせないので、セッションが開いたまま残る
            cleanup.callback(_clean_up, lambda: results.play_ended_without_result(clock()))
            recorder = PlayRecorder(TemplateResultReader(templates), results, clock, log)
            cleanup.callback(_clean_up, recorder.close)

        def notify(state: ScreenState) -> None:
            state_output.change(state)
            if state == ScreenState.IDLE:
                log(f"題名が「{title}」の窓が無いので、現れるのを待つ")
            if recorder:
                recorder.change_state(state)

        def wait_and_retry(seconds: float) -> None:
            wait(seconds)
            state_output.retry()

        observe = recorder.observe_result if recorder else None
        ScreenWatcher(finder, LayoutScreenReader(), notify, log, observe).run(lambda: False, wait_and_retry)


def _clean_up(step: Callable[[], object]) -> None:
    """失敗しても、止まった元の理由を隠さないよう、例外にせず知らせる。"""
    try:
        step()
    except Exception as error:
        log(f"片付けの一部に失敗: {type(error).__name__}: {error}")


def _result_line(payload: dict, *, with_title: bool) -> str:
    play = payload["play"]
    values = {"曲名": payload["music"]["title"]} if with_title else {}
    values |= {
        "スコア": play["score"],
        "良": play["good"],
        "可": play["ok"],
        "不可": play["bad"],
        "最大コンボ": play["combo"],
        "連打": play["renda"],
        "王冠": payload["crown_name"],
        "難易度": payload["course_name"],
        "スコアの種類": payload["score_type"],
    }
    cells = [f"{name} {'読めない' if value is None else value}" for name, value in values.items()]
    # 偽のときと、分からないか判定していないときは出さない
    marks = {"オート": "auto", "サポート": "support", "自己ベスト更新": "new_best", "王冠更新": "new_crown"}
    cells += [name for name, key in marks.items() if payload[key]]
    return "  ".join([payload["stamp"], *cells])


def log(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _say(state: ScreenState) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {state}", flush=True)
