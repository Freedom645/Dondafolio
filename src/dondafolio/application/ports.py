"""処理の流れが外の世界に求めるもの。実装は adapters か infra に置く。

infra は application を import できない。infra が満たすものは、標準の型と numpy だけで書く。
"""
from datetime import datetime
from typing import Protocol

import numpy as np

from dondafolio.domain.play import PlayResult
from dondafolio.domain.screen import ScreenState


class ScreenReader(Protocol):
    """画像 1 枚だけから、どの画面かを判定する。"""

    def read(self, image: np.ndarray) -> ScreenState | None:
        """image は取り込んだままの BGR の画像。確かに判定できなければ None。

        IDLE は返さない。使えない大きさや形の画像は ValueError。
        """
        ...


class ResultReader(Protocol):
    """画像からリザルトを読む。"""

    def read(self, image: np.ndarray) -> PlayResult | None:
        """image は取り込んだままの BGR の画像。リザルト画面でなければ None。

        読めなかった項目だけが None になる。使えない大きさや形の画像は ValueError。
        """
        ...


class CompletedResultReader(Protocol):
    """王冠まで出そろった、完成したリザルト画面だけを読む。"""

    def read_completed(self, image: np.ndarray) -> PlayResult | None:
        """image は取り込んだままの BGR の画像。完成したリザルト画面でなければ None。

        数字が出そろっても王冠がまだ無い画面は None。
        読めなかった項目だけが None になる。使えない大きさや形の画像は ValueError。
        """
        ...


class PlayListener(Protocol):
    """プレイの出来事を受け取る。1 回のプレイは、始まりの後、残り 2 つのどちらか 1 回で終わる。"""

    def play_started(self, at: datetime) -> None:
        """プレイが始まった。"""
        ...

    def result_decided(self, result: PlayResult, at: datetime, image: np.ndarray) -> None:
        """結果が決まった。確定しなかった項目は None。

        at は完成したリザルト画面を最初に見た時刻。image は取り込んだままの BGR の画像。
        """
        ...

    def play_ended_without_result(self, at: datetime) -> None:
        """完成したリザルト画面を見ないまま終わった。"""
        ...


class CaptureSource(Protocol):
    """見つけた窓 1 つの取り込み元。取り込めなくなったら、どのメソッドも OSError を出してよい。"""

    def latest(self) -> np.ndarray | None:
        """取り込んだままの BGR の最新の画像。前回から新しい画像が無ければ None。"""
        ...

    def is_closed(self) -> bool:
        """窓が閉じたか。"""
        ...

    def close(self) -> None:
        """取り込みをやめて後始末する。窓が閉じた後や、OSError の後にも呼ばれる。"""
        ...


class WindowFinder(Protocol):
    """ゲームの窓を探す。"""

    def find(self) -> CaptureSource | None:
        """見つかれば取り込みを始めて返す。窓が無ければ None。取り込みを始められなければ OSError。"""
        ...
