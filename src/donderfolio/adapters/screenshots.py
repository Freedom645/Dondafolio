"""ゲームが前面のままキーを押したときに、そのときの画面を `screenshots/` に残す。

押されたことはキーのスレッドで受け取り、保存は監視のスレッドで行う（`application/watching.py`）。
どれも、失敗しても例外を出さず、理由をログに渡す。監視と記録を止めないため。
"""
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import numpy as np

from ..domain.keys import SCREENSHOT_KEYS, SingleKey
from ..domain.screen import ScreenState
from ..domain.screenshot_name import screenshot_name
from .keyboard import Keyboard, OpenKeyboard
from .recorder import save_shot

SCREENSHOTS = "screenshots"


class Screenshots:
    def __init__(self, folder: Path, find_title: Callable[[ScreenState | None, np.ndarray], str | None],
                 log: Callable[[str], object], play_sound: Callable[[], object] | None) -> None:
        """folder は保存先。find_title は、場面と画像から、画面に出ている曲の曲名を返す。決まっていなければ None。

        play_sound は、保存できたときに呼ぶ。鳴らさないなら None。
        """
        self._folder = folder / SCREENSHOTS
        self._find_title = find_title
        self._log = log
        self._play_sound = play_sound

    def save(self, image: np.ndarray, state: ScreenState | None, at: datetime) -> None:
        """state は、image に確かに出ている場面。at は押した時刻。"""
        try:
            path = self._free_path(at, self._title(state, image))
            save_shot(path, image)
        except Exception as error:  # 何が起きても、記録と監視は続ける
            self.failed(_reason(error))
            return
        self._log(f"スクリーンショットを保存: {path.name}")
        if self._play_sound is None:
            return
        try:
            self._play_sound()
        except Exception as error:
            self._log(f"保存の音を鳴らせません: {_reason(error)}")

    def failed(self, reason: str) -> None:
        self._log(f"スクリーンショットを保存できません: {reason}")

    def _title(self, state: ScreenState | None, image: np.ndarray) -> str | None:
        try:
            return self._find_title(state, image)
        except Exception as error:  # 曲名が無くても、画像は残す
            self._log(f"スクリーンショットの曲名の判定でエラー: {_reason(error)}")
            return None

    def _free_path(self, at: datetime, title: str | None) -> Path:
        number = 1
        while (path := self._folder / screenshot_name(at, title, number)).exists():
            number += 1
        return path


class ScreenshotKey:
    """割り当てたキーを押すたびに pressed を呼ぶ。pressed はキーのスレッドから呼ばれるので、軽い処理だけにする。"""

    def __init__(self, name: str, open_keyboard: OpenKeyboard, pressed: Callable[[], object],
                 log: Callable[[str], object]) -> None:
        """name は SCREENSHOT_KEYS のどれか。"""
        self._name = name
        self._open_keyboard = open_keyboard
        self._pressed = pressed
        self._log = log
        self._keyboard: Keyboard | None = None

    def start(self) -> None:
        try:
            key = SingleKey(SCREENSHOT_KEYS[self._name])

            def on_key(vkey: int, pressed: bool) -> None:
                if key.feed(vkey, pressed):
                    self._pressed()

            keyboard = self._open_keyboard([key.vkey], on_key)
            keyboard.start()
            self._keyboard = keyboard
        except Exception as error:  # 何が起きても、記録と監視は続ける
            self._log(f"スクリーンショットのキーを使えません（監視は続けます）: {_reason(error)}")

    def stop(self) -> None:
        """始まっていなければ何もしない。止められなければ例外。"""
        keyboard, self._keyboard = self._keyboard, None
        if keyboard:
            keyboard.stop()


def _reason(error: Exception) -> str:
    return getattr(error, "strerror", None) or str(error) or type(error).__name__
