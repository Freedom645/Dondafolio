"""キー入力の受け取りを 1 つにまとめ、使う側（入力表示とスクリーンショット）へ分けて渡す。

Raw Input の登録は、1 つのプロセスで 1 つだけ。使う側が別々に登録すると、後から登録したほうだけに届き、
片方を止めるともう片方も止まる。
"""
from __future__ import annotations

import contextlib
from collections.abc import Callable, Collection
from typing import Protocol


class Keyboard(Protocol):
    """`infra/keyinput.py` の RawKeyboard のうち、ここで使うもの。"""

    vkeys: Collection[int]  # 受け取るキーの番号。動いている間も入れ替えてよい

    def start(self) -> object:
        """始められなければ例外。"""
        ...

    def stop(self) -> None:
        """start が失敗した後にも呼ぶ。"""
        ...


# 受け取るキーの番号と、キーの上げ下げを受け取る関数。関数は専用のスレッドから呼ばれる
OnKey = Callable[[int, bool], object]
OpenKeyboard = Callable[[Collection[int], OnKey], Keyboard]


def open_raw_keyboard(vkeys: Collection[int], on_key: OnKey) -> Keyboard:
    """本物のキーボード。まだ始めない。"""
    from ..infra.keyinput import RawKeyboard

    return RawKeyboard(vkeys, on_key)


class SharedKeyboard:
    """open で作ったものを、それぞれ Keyboard として始めて止める。始めて止めるのは、1 つのスレッドから。

    最初の 1 つを始めたときに受け取りを始め、最後の 1 つを止めたときにやめる。
    """

    def __init__(self, open_keyboard: OpenKeyboard = open_raw_keyboard) -> None:
        self._open_keyboard = open_keyboard
        self._keyboard: Keyboard | None = None
        self._users: tuple[_KeyUser, ...] = ()  # キーのスレッドが読むので、書き換えずに入れ替える

    def open(self, vkeys: Collection[int], on_key: OnKey) -> Keyboard:
        """OpenKeyboard を満たす。on_key には、vkeys のキーだけを渡す。"""
        return _KeyUser(self, vkeys, on_key)

    def add(self, user: _KeyUser) -> None:
        users = (*self._users, user)
        if self._keyboard is None:
            keyboard = self._open_keyboard(_all_keys(users), self._deliver)
            try:
                keyboard.start()
            except BaseException:
                with contextlib.suppress(Exception):  # 始められなかった理由のほうを伝える
                    keyboard.stop()
                raise
            self._keyboard = keyboard
        else:
            self._keyboard.vkeys = _all_keys(users)
        self._users = users

    def remove(self, user: _KeyUser) -> None:
        """始まっていなければ何もしない。"""
        if user not in self._users:
            return
        self._users = tuple(other for other in self._users if other is not user)
        if self._users:
            self._keyboard.vkeys = _all_keys(self._users)
        else:
            keyboard, self._keyboard = self._keyboard, None
            keyboard.stop()

    def _deliver(self, vkey: int, pressed: bool) -> None:
        for user in self._users:
            if vkey in user.vkeys:
                with contextlib.suppress(Exception):  # 片方の失敗で、もう片方を止めない
                    user.on_key(vkey, pressed)


class _KeyUser:
    def __init__(self, shared: SharedKeyboard, vkeys: Collection[int], on_key: OnKey) -> None:
        self._shared = shared
        self.vkeys = frozenset(vkeys)
        self.on_key = on_key

    def start(self) -> None:
        self._shared.add(self)

    def stop(self) -> None:
        self._shared.remove(self)


def _all_keys(users: tuple[_KeyUser, ...]) -> frozenset[int]:
    return frozenset().union(*(user.vkeys for user in users))
