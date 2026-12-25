"""1 回のプレイにつき 1 件だけ、確かめた結果を知らせる。"""
from collections.abc import Callable
from dataclasses import astuple
from datetime import datetime
from enum import Enum, auto

import numpy as np

from dondafolio.domain.confirm import ResultConfirmer
from dondafolio.domain.play import PlayResult
from dondafolio.domain.screen import ScreenState

from .ports import CompletedResultReader, PlayListener


class _Phase(Enum):
    NO_PLAY = auto()  # 記録できるプレイが無い
    PLAYING = auto()
    CHECKING = auto()  # リザルトを確かめている
    SETTLED = auto()  # 結果か、記録しない理由を伝えた。次のプレイまで何もしない


class PlayRecorder:
    """ScreenWatcher から状態の変化と `プレイ終了` の画像を受け取る。

    見続けるのをやめるときは close を呼ぶ。
    """

    def __init__(
        self,
        reader: CompletedResultReader,
        listener: PlayListener,
        clock: Callable[[], datetime],
        log: Callable[[str], object],
    ) -> None:
        self._reader = reader
        self._listener = listener
        self._clock = clock
        self._log = log
        self._phase = _Phase.NO_PLAY
        self._check: _Check | None = None  # 完成した画面を見るまでは None

    def change_state(self, state: ScreenState) -> None:
        """確定した状態が変わるたびに呼ぶ。"""
        if state == ScreenState.RESULT:
            if self._phase is _Phase.PLAYING:
                self._phase = _Phase.CHECKING
            elif self._phase is _Phase.NO_PLAY:
                self._phase = _Phase.SETTLED
                self._log("プレイ中の画面を見ていないリザルトなので、二重の記録を避けるため記録しない")
            return
        self.close()
        if state == ScreenState.PLAYING:
            self._phase = _Phase.PLAYING
            self._listener.play_started(self._clock())

    def observe_result(self, image: np.ndarray) -> None:
        """`プレイ終了` の間、その判定になった画像を渡す。確かめ終わった後は読まない。"""
        if self._phase is not _Phase.CHECKING:
            return
        result = self._reader.read_completed(image)
        if result is None:
            return  # ポイントの窓が重なっている間など。いつまでも待つ
        if self._check is None:
            self._check = _Check(self._clock())
        self._check.observe(result, image)
        if self._check.confirmer.done:
            self._finish()

    def close(self) -> None:
        """途中のプレイがあれば、その時点で分かっていることを知らせて終える。何度呼んでもよい。"""
        if self._phase in (_Phase.PLAYING, _Phase.CHECKING):
            self._finish()

    def _finish(self) -> None:
        # 知らせる先が例外を出しても二重に知らせないよう、先に片付ける
        check, self._check = self._check, None
        if check is None:
            self._phase = _Phase.NO_PLAY
            self._listener.play_ended_without_result(self._clock())
        else:
            self._phase = _Phase.SETTLED
            self._listener.result_decided(check.confirmer.confirmed, check.at, check.image)


class _Check:
    """確かめている途中のリザルト。画像は、読めた項目が一番多い 1 枚だけを持つ。"""

    def __init__(self, at: datetime) -> None:
        self.at = at  # 完成した画面を最初に見た時刻
        self.confirmer = ResultConfirmer()
        self.image: np.ndarray | None = None
        self._most_read = -1

    def observe(self, result: PlayResult, image: np.ndarray) -> None:
        self.confirmer.observe(result)
        read = sum(value is not None for value in astuple(result))
        if read > self._most_read:
            self._most_read = read
            self.image = image
