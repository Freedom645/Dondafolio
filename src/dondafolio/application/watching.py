"""取り込んだ画面を見続け、確定した状態が変わったときだけ知らせる。"""
from collections.abc import Callable

import numpy as np

from dondafolio.domain.screen import ScreenState, ScreenStateTracker

from .ports import CaptureSource, ScreenReader, WindowFinder

CAPTURE_INTERVAL = 0.1  # 取り込んでいる間の間隔（秒）
SEARCH_INTERVAL = 1.0  # ウィンドウを探し直すまでの間隔（秒）


class ScreenWatcher:
    """ウィンドウを探し、取り込み、判定する。画像はためない。

    step を直接呼ぶときは、終わりに close を呼ぶ。run は自分で後始末する。
    """

    def __init__(
        self,
        finder: WindowFinder,
        reader: ScreenReader,
        notify: Callable[[ScreenState], object],
        log: Callable[[str], object],
        observe_result: Callable[[np.ndarray], object] | None = None,
        observe_select: Callable[[np.ndarray], object] | None = None,
    ) -> None:
        """observe_result には、確定した状態もその 1 枚の判定も `プレイ終了` の画像を、notify の後に渡す。

        observe_select には、同じように `選曲画面` の画像を渡す。
        """
        self._observers = {ScreenState.RESULT: observe_result, ScreenState.SELECT: observe_select}
        self._finder = finder
        self._reader = reader
        self._notify = notify
        self._log = log
        self._tracker = ScreenStateTracker()
        self._source: CaptureSource | None = None
        self._logged: set[str] = set()  # ログに渡した理由。判定できるかウィンドウが閉じるまで繰り返さない

    def run(self, should_stop: Callable[[], bool], wait: Callable[[float], object]) -> None:
        """should_stop が真になるまで step を繰り返す。wait には待つ秒数を渡す。"""
        try:
            while not should_stop():
                wait(self.step())
        finally:
            self.close()

    def step(self) -> float:
        """1 回分の処理をして、次に呼ぶまでに待つ秒数を返す。"""
        # OSError を受けるのは取り込みの部分だけ。判定や知らせる先の OSError は隠さない
        try:
            if self._source is None:
                self._source = self._finder.find()
            closed = self._source is None or self._source.is_closed()
            image = None if closed else self._source.latest()
        except OSError as error:
            self._log_once(f"画面キャプチャに失敗: {error}")
            self.close()
            return SEARCH_INTERVAL

        if closed:
            if self._source is not None:
                self._logged.clear()
                self.close()
            self._notify_change(self._tracker.window_missing())
            return SEARCH_INTERVAL

        if image is not None:
            try:
                judged = self._reader.read(image)
            except ValueError as error:
                self._log_once(f"画面の判定に失敗: {error}")
                judged = None
            else:
                self._logged.clear()
            self._notify_change(self._tracker.observe(judged))
            observe = self._observers.get(judged) if judged == self._tracker.state else None
            if observe is not None:
                observe(image)
        return CAPTURE_INTERVAL

    def close(self) -> None:
        """取り込み元があれば後始末する。確定した状態は保つ。"""
        self._tracker.restart_count()
        source, self._source = self._source, None
        if source is None:
            return
        try:
            source.close()
        except OSError as error:
            self._log_once(f"画面キャプチャの終了処理に失敗: {error}")

    def _notify_change(self, changed: ScreenState | None) -> None:
        if changed is not None:
            self._notify(changed)

    def _log_once(self, reason: str) -> None:
        if reason not in self._logged:
            self._logged.add(reason)
            self._log(reason)
