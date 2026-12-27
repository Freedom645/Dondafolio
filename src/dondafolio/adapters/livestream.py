"""監視で起きたことを、配信ページのサーバにつなぐ。使い方は docs/stream.md。

配信に失敗しても例外を出さず、理由をログに 1 回だけ渡す。監視と記録を止めないため。
"""
import errno
import queue
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Protocol

from ..domain.screen import ScreenState
from . import protocol
from .store import Store
from .streaming import LiveEvents, RequestHandler


class Server(Protocol):
    """`infra/server.py` の StreamServer のうち、ここで使うもの。"""

    def start(self) -> object:
        """待ち受けが始まるまで待つ。始められなければ例外。"""
        ...

    def stop(self) -> None:
        """start が失敗した後や、途中で止められた後にも呼ぶ。"""
        ...

    def broadcast(self, message: dict) -> None:
        ...


# ポート、ほかの PC からも開けるようにするか、届いた 1 通への返事を作る関数、接続直後に送る値を返す関数、ログ。関数はサーバのスレッドから呼ばれる
OpenServer = Callable[
    [int, bool, Callable[[str], list[dict]], Callable[[], list[dict]], Callable[[str], object]], Server]


def open_stream_server(
    port: int,
    lan: bool,
    on_message: Callable[[str], list[dict]],
    snapshot: Callable[[], list[dict]],
    log: Callable[[str], object],
) -> Server:
    """本物のサーバ。まだ始めない。lan でなければ、この PC の中だけで待ち受ける。infra は使うときに読み込む。"""
    from ..infra.netinfo import ANY_HOSTS
    from ..infra.server import DEFAULT_HOST, StreamServer, websockets_available

    if not websockets_available():
        raise OSError('websockets がありません。pip install -e ".[stream]" で入れてください')
    return StreamServer(ANY_HOSTS[0] if lan else DEFAULT_HOST, port, on_message=on_message, snapshot=snapshot, log=log)


class LiveStream:
    """配信 1 回分。どのメソッドも監視のスレッドから呼ぶ。使い終わったら close を呼ぶ。

    サーバのスレッドから出たログはためておき、tick と close で log に渡す。
    """

    def __init__(self, database: Path, port: int, clock: Callable[[], datetime], log: Callable[[str], object],
                 open_server: OpenServer = open_stream_server, *, lan: bool = False) -> None:
        """database は、すでにある SQLite。clock はローカル時刻で、サーバのスレッドからも呼ばれる。"""
        self._database = database
        self._port = port
        self._lan = lan
        self._clock = clock
        self._log = log
        self._open_server = open_server
        self._waiting: queue.SimpleQueue[str] = queue.SimpleQueue()  # まだ log に渡していない行
        self._logged: set[str] = set()  # log に渡した行。同じ失敗を繰り返し出さない
        self._server: Server | None = None
        self._store: Store | None = None
        self._events: LiveEvents | None = None  # 配信できている間だけある

    def start(self) -> None:
        try:
            self._store = Store(self._database, existing=True)  # 記録用とは別の接続。読むだけ
            events = LiveEvents(self._broadcast, self._clock)
            handler = RequestHandler(self._store, self._clock)
            self._server = self._open_server(
                self._port,
                self._lan,
                lambda text: protocol.answer(text, handler, self._waiting.put),
                events.snapshot,
                self._waiting.put,
            )
            self._server.start()
            self._events = events
        except Exception as error:  # 何が起きても、記録と監視は続ける
            in_use = isinstance(error, OSError) and error.errno == errno.EADDRINUSE
            reason = f"ポート {self._port} は使用中です" if in_use else str(error) or type(error).__name__
            self._waiting.put(f"配信を開始できません（監視は続けます）: {reason}")
            self.close()
        self._write_logs()

    def state_changed(self, state: ScreenState) -> None:
        self._tell(lambda events: events.state_changed(state))

    def play_started(self, payload: dict) -> None:
        self._tell(lambda events: events.play_started(payload))

    def result_recorded(self, payload: dict) -> None:
        self._tell(lambda events: events.result_recorded(payload))

    def tick(self) -> None:
        """画面を 1 回見るごとに呼ぶ。プレイ日の変わり目を知らせ、たまったログを書く。"""
        self._tell(LiveEvents.check_day)
        self._write_logs()

    def close(self) -> None:
        """サーバを止めてから SQLite を閉じ、残りのログを書く。何度呼んでもよい。"""
        self._events = None
        server, self._server = self._server, None
        store, self._store = self._store, None
        try:
            if server:
                server.stop()
        finally:
            try:
                if store:
                    store.close()
            finally:
                self._write_logs()

    def _broadcast(self, message: dict) -> None:
        if self._server:
            self._server.broadcast(message)

    def _tell(self, step: Callable[[LiveEvents], object]) -> None:
        if self._events is None:
            return
        try:
            step(self._events)
        except Exception as error:  # 何が起きても、記録と監視は続ける
            self._waiting.put(f"配信の送信に失敗: {type(error).__name__}: {error}")

    def _write_logs(self) -> None:
        while True:
            try:
                text = self._waiting.get_nowait()
            except queue.Empty:
                return
            if text not in self._logged:
                self._logged.add(text)
                self._log(text)
