"""アプリを開いている間、表示ページのサーバを専用のスレッドで動かす。監視は、始まるたびにここへつなぐ。"""
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .livestream import OpenServer, StreamPages, open_stream_server
from .shots import Shots

THREAD_NAME = "donderfolio-pages"
TICK_SECONDS = 1.0  # プレイ日の変わり目と、サーバで出たログを見る間隔


@dataclass(frozen=True)
class PageSettings:
    """どれかが変わったら、サーバを始め直す。"""

    database: Path
    port: int
    lan: bool
    shots: Shots | None = None  # リザルトの画像も見せる


class PageKeeper:
    """サーバと SQLite を始めて止める。connect のほかは GUI のスレッドから呼び、どれも待たない。

    スレッドは、ページを出す間だけある。daemon ではないので、最後に close を呼ばないとアプリが終わらない。
    """

    def __init__(self, clock: Callable[[], datetime], open_server: OpenServer = open_stream_server) -> None:
        """clock と open_server は、GUI とは別のスレッドから呼ばれる。"""
        self._clock = clock
        self._open_server = open_server
        self._logs: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._changed = threading.Condition()  # 下の 5 つを守る。サーバを始めて止める間は持たない
        self._wanted: PageSettings | None = None
        self._asked = False  # スレッドがまだ受け取っていない頼みがある
        self._busy = False  # 始めるか止めるかしている
        self._pages: StreamPages | None = None
        self._thread: threading.Thread | None = None
        self._shown: PageSettings | None = None  # _pages の設定。専用のスレッドだけが使う

    @property
    def running(self) -> bool:
        """ページを開けるか。"""
        with self._changed:
            return self._running()

    @property
    def stopped(self) -> bool:
        """サーバも SQLite も閉じ終わっているか。"""
        with self._changed:
            return self._thread is None

    def show(self, settings: PageSettings | None) -> None:
        """この設定で出す。None なら止める。前と同じなら、何もしない。"""
        with self._changed:
            if settings == self._wanted:
                return
            self._wanted = settings
            if settings is not None or self._thread is not None:
                self._ask()

    def close(self) -> None:
        """止める合図を出す。閉じ終わると stopped が真になる。何度呼んでもよい。"""
        self.show(None)

    def take_logs(self) -> list[str]:
        """たまっているログを、起きた順にすべて取り出す。"""
        texts = []
        while True:
            try:
                texts.append(self._logs.get_nowait())
            except queue.Empty:
                return texts

    def connect(self) -> StreamPages | None:
        """監視のスレッドから呼ぶ。始めている途中なら待ち、前に始められなかったなら、もう一度試す。

        ページを出さない設定か、始められなければ None。
        """
        with self._changed:
            if self._wanted is not None and self._settled() and not self._running():
                self._ask()
            self._changed.wait_for(self._settled)
            return self._pages if self._running() else None

    # ---- ここから 3 つは _changed を持って呼ぶ ----

    def _settled(self) -> bool:
        return not (self._asked or self._busy)

    def _running(self) -> bool:
        return self._settled() and self._pages is not None and self._pages.running

    def _ask(self) -> None:
        self._asked = True
        if self._thread is None:
            thread = threading.Thread(target=self._run, name=THREAD_NAME, daemon=False)
            try:
                thread.start()
            except RuntimeError as error:  # スレッドを作れない
                self._asked = False
                self._logs.put(f"OBS・スマホ向けページを使えません（監視は続けます）: {error}")
                return
            self._thread = thread
        self._changed.notify_all()

    # ---- ここから下は専用のスレッドで動く ----

    def _run(self) -> None:
        while True:
            with self._changed:
                if not self._asked:
                    self._changed.wait(TICK_SECONDS)
                asked, self._asked = self._asked, False
                self._busy = asked
                wanted = self._wanted
            try:
                if asked:
                    self._switch(wanted)
                elif self._pages is not None:
                    self._pages.tick()
            except Exception as error:  # スレッドが黙って消えると、アプリを閉じられない
                self._logs.put(f"OBS・スマホ向けページの処理に失敗: {type(error).__name__}: {error}")
            with self._changed:
                self._busy = False
                ended = self._wanted is None and not self._asked
                if ended:
                    self._thread = None
                self._changed.notify_all()
            if ended:
                return

    def _switch(self, wanted: PageSettings | None) -> None:
        if self._pages is not None and wanted != self._shown:
            pages, self._pages = self._pages, None
            pages.close()  # 同じポートをまた使うので、始める前に閉じ終える
        if wanted is None:
            return
        if self._pages is None:
            self._pages = StreamPages(
                wanted.database, wanted.port, self._clock, self._logs.put, self._open_server,
                lan=wanted.lan, shots=wanted.shots)
            self._shown = wanted
        self._pages.start()  # 始まっていれば何もしない
