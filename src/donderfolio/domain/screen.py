"""ゲームの状態。語は docs/file-output.md の `state.txt` のとおり。"""
from enum import StrEnum

# 切り替わりの途中で一瞬だけ見える別の画面を拾わないために、続けて同じ判定になるのを待つ回数
CONFIRM_COUNT = 2


class ScreenState(StrEnum):
    SELECT = "選曲画面"
    PLAYING = "プレイ中"
    RESULT = "プレイ終了"
    IDLE = "待機"  # ゲームのウィンドウが無い。画像からは判定しない


class ScreenStateTracker:
    """1 枚ごとの判定から、ゲームの状態を確定する。

    observe と window_missing は、確定した状態が変わったときだけ新しい状態を返し、ほかは None を返す。
    """

    def __init__(self, confirm_count: int = CONFIRM_COUNT) -> None:
        self._confirm_count = confirm_count
        self._state: ScreenState | None = None
        self._candidate: ScreenState | None = None
        self._count = 0

    @property
    def state(self) -> ScreenState | None:
        """確定した状態。まだ何も確定していなければ None。"""
        return self._state

    def observe(self, judged: ScreenState | None) -> ScreenState | None:
        """新しい画像 1 枚の判定を受け取る。新しい画像が無いときは呼ばない。"""
        if judged is None:
            self.restart_count()
            return None
        if judged != self._candidate:
            self._candidate = judged
            self._count = 0
        self._count += 1
        return self._change_to(judged) if self._count >= self._confirm_count else None

    def window_missing(self) -> ScreenState | None:
        """ウィンドウが無い、または閉じた。続くのを待たずに待機にする。"""
        self.restart_count()
        return self._change_to(ScreenState.IDLE)

    def restart_count(self) -> None:
        """確定した状態は保ち、続いた回数だけを数え直す。"""
        self._candidate = None
        self._count = 0

    def _change_to(self, state: ScreenState) -> ScreenState | None:
        if state == self._state:
            return None
        self._state = state
        return state
