"""画面を見続けて `state.txt` を書く。使い方は docs/watch.md。"""
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from ..application.ports import WindowFinder
from ..application.watching import ScreenWatcher
from ..domain.screen import ScreenState
from .files import FileOutputs
from .vision.screen_reader import LayoutScreenReader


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


def watch(folder: Path, title: str, desktop: Desktop, wait: Callable[[float], object]) -> None:
    """KeyboardInterrupt まで続ける。始められなければ OSError。"""
    finder = desktop.finder(title)
    try:
        output = StateOutput(FileOutputs(folder))
    except OSError as error:
        raise OSError(f"出力先に書けない: {folder}: {error.strerror or error}") from error

    def notify(state: ScreenState) -> None:
        output.change(state)
        if state == ScreenState.IDLE:
            log(f"題名が「{title}」の窓が無いので、現れるのを待つ")

    def wait_and_retry(seconds: float) -> None:
        wait(seconds)
        output.retry()

    try:
        ScreenWatcher(finder, LayoutScreenReader(), notify, log).run(lambda: False, wait_and_retry)
    finally:
        output.change(ScreenState.IDLE)


def log(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _say(state: ScreenState) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {state}", flush=True)
