"""取り込んだ画面を見続け、確定した状態が変わったときだけ知らせる。"""
import queue
import time
from collections.abc import Callable
from datetime import datetime

import numpy as np

from donderfolio.domain.screen import ScreenState, ScreenStateTracker

from .ports import CaptureSource, ScreenReader, WindowFinder

CAPTURE_INTERVAL = 0.1  # 取り込んでいる間の間隔（秒）
SEARCH_INTERVAL = 1.0  # ウィンドウを探し直すまでの間隔（秒）
IMAGE_LIMIT = 3.0  # request_image で頼まれた画像を取り込めないとき、あきらめるまでの時間（秒）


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
        take_image: Callable[[np.ndarray, ScreenState | None, datetime], object] = lambda image, state, at: None,
        image_missed: Callable[[str], object] = lambda reason: None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        """observe_result には、確定した状態もその 1 枚の判定も `プレイ終了` の画像を、notify の後に渡す。

        observe_select には、同じように `選曲画面` の画像を渡す。

        take_image には、request_image の後に取り込んだ最初の 1 枚と、その場面と、頼まれた時刻を、上のすべての後に渡す。
        場面は、確定した状態もその 1 枚の判定も同じときだけ渡し、ほかは None。
        取り込めなければ、image_missed に理由を渡す。
        """
        self._observers = {ScreenState.RESULT: observe_result, ScreenState.SELECT: observe_select}
        self._finder = finder
        self._reader = reader
        self._notify = notify
        self._log = log
        self._tracker = ScreenStateTracker()
        self._source: CaptureSource | None = None
        self._logged: set[str] = set()  # ログに渡した理由。判定できるかウィンドウが閉じるまで繰り返さない
        self._take_image = take_image
        self._image_missed = image_missed
        self._now = now
        self._window: CaptureSource | None = None  # 最後に見つけたウィンドウ。取り込みに失敗しても、閉じるまでは覚えておく
        self._target: CaptureSource | None = None  # _window と同じ。ただし、探し直しに失敗したら忘れる
        self._requests: queue.SimpleQueue[datetime] = queue.SimpleQueue()  # 別のスレッドから頼まれた時刻
        self._waiting: list[tuple[datetime, float]] = []  # 画像を待っている、頼まれた時刻と、あきらめる時刻

    def request_image(self, at: datetime) -> None:
        """次に取り込む 1 枚を take_image に渡すよう頼む。ウィンドウが無いか、前面でなければ何もしない。

        どのスレッドから呼んでもよく、すぐに戻る。
        """
        window = self._window
        try:
            if window is None or not window.is_foreground():
                return
        except OSError:  # 前面か分からない
            return
        self._requests.put(at)

    def is_foreground(self) -> bool:
        """監視しているウィンドウが、確かに前面にあるか。分からなければ False。ウィンドウを探し直さない。

        どのスレッドから呼んでもよく、すぐに戻る。
        """
        target = self._target
        try:
            return target is not None and target.is_foreground()
        except Exception:  # 前面か分からない
            return False

    def run(self, should_stop: Callable[[], bool], wait: Callable[[float], object]) -> None:
        """should_stop が真になるまで step を繰り返す。wait には待つ秒数を渡す。"""
        try:
            while not should_stop():
                wait(self.step())
        finally:
            self.close()

    def step(self) -> float:
        """1 回分の処理をして、次に呼ぶまでに待つ秒数を返す。"""
        self._accept_requests()
        # OSError を受けるのは取り込みの部分だけ。判定や知らせる先の OSError は隠さない
        try:
            if self._source is None:
                self._source = self._window = self._target = self._find()
            closed = self._source is None or self._source.is_closed()
            image = None if closed else self._source.latest()
        except OSError as error:
            self._log_once(f"画面キャプチャに失敗: {error}")
            self.close()
            self._give_up_late()
            return SEARCH_INTERVAL

        if closed:
            if self._source is not None:
                self._logged.clear()
                self.close()
            self._window = self._target = None
            self._give_up(len(self._waiting), "ゲームのウィンドウがありません")
            self._notify_change(self._tracker.window_missing())
            return SEARCH_INTERVAL

        if image is None:
            self._give_up_late()
            return CAPTURE_INTERVAL

        try:
            judged = self._reader.read(image)
        except ValueError as error:
            self._log_once(f"画面の判定に失敗: {error}")
            judged = None
        else:
            self._logged.clear()
        self._notify_change(self._tracker.observe(judged))
        shown = judged if judged == self._tracker.state else None
        observe = self._observers.get(shown)
        if observe is not None:
            observe(image)
        waiting, self._waiting = self._waiting, []
        for at, _ in waiting:
            self._take_image(image, shown, at)
        return CAPTURE_INTERVAL

    def _find(self) -> CaptureSource | None:
        try:
            return self._finder.find()
        except OSError:
            self._target = None  # 同じ名前のウィンドウが 2 つ以上あるときなど、どれか分からない
            raise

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

    def _accept_requests(self) -> None:
        """取り込む前に呼ぶ。後にすると、頼まれるより前の画像を渡すことがある。"""
        while not self._requests.empty():  # 取り出すのはこのスレッドだけ
            self._waiting.append((self._requests.get(), self._now() + IMAGE_LIMIT))

    def _give_up_late(self) -> None:
        if self._waiting:
            now = self._now()
            late = sum(limit <= now for _, limit in self._waiting)  # 頼まれた順なので、始めから late 個
            self._give_up(late, f"{IMAGE_LIMIT:.0f} 秒待っても、ゲームの画面をキャプチャできません")

    def _give_up(self, count: int, reason: str) -> None:
        del self._waiting[:count]
        for _ in range(count):
            self._image_missed(reason)

    def _notify_change(self, changed: ScreenState | None) -> None:
        if changed is not None:
            self._notify(changed)

    def _log_once(self, reason: str) -> None:
        if reason not in self._logged:
            self._logged.add(reason)
            self._log(reason)
