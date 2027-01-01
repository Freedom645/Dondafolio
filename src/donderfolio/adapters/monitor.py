"""監視を別のスレッドで動かし、起きたことを GUI のスレッドが取りに行けるようにする。"""
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from ..application.ports import TextReader
from ..domain.screen import ScreenState
from .livestream import ShownSong, StreamPages
from .settings import InputError, WatchSettings
from .watch import Desktop, WindowsDesktop, open_windows_ocr, watch

THREAD_NAME = "donderfolio-monitor"
TITLE_HINT = "監視を停止すると、「プレイ履歴」のタブで曲名を入力できます"


class MonitorStatus(StrEnum):
    STOPPED = "停止中"
    STARTING = "開始中"
    RUNNING = "監視中"
    STOPPING = "停止処理中"


@dataclass(frozen=True)
class StatusChanged:
    """監視の様子が変わった。"""

    status: MonitorStatus


@dataclass(frozen=True)
class StateChanged:
    """ゲームの状態が変わった。監視が始まったときの `待機` も届く。"""

    state: ScreenState


@dataclass(frozen=True)
class SongChanged:
    """今の曲。選曲画面で選んだとき、プレイが始まるとき、結果を残したときに届く。監視が止まったときは届かない。"""

    song: ShownSong


@dataclass(frozen=True)
class PlayStarted:
    """プレイが始まる。この後に `プレイ中` の StateChanged が届く。payload は `playing.json` と同じ形。"""

    payload: dict


@dataclass(frozen=True)
class ResultRecorded:
    """結果を 1 件残した。payload は `result.json` と同じ形。"""

    payload: dict


@dataclass(frozen=True)
class BestImported:
    """選曲画面から自己ベストを取り込んだ。line は、取り込んだもの。"""

    line: str


@dataclass(frozen=True)
class OcrMissing:
    """OCR を使えないまま監視が始まる。曲名が決まるのは、学習済みの曲だけ。"""


@dataclass(frozen=True)
class Logged:
    """ログ 1 行。"""

    text: str


@dataclass(frozen=True)
class Failed:
    """始められなかったか、途中で落ちた。この後に `停止中` が届く。"""

    reason: str


MonitorEvent = (
    StatusChanged | StateChanged | SongChanged | PlayStarted | ResultRecorded | BestImported | OcrMissing | Logged | Failed)


class Monitor:
    """監視の開始と停止を受け持つ。start・stop・take_events は GUI のスレッドから呼んでよく、どれも監視を待たない。

    終わりを知るには、take_events で `停止中` を受け取る。GUI のスレッドで監視のスレッドを join しない。
    監視のスレッドがウィンドウ名を調べる間、Windows が GUI のウィンドウへ問い合わせることがあり、
    GUI が join で待っていると答えられず、互いに待って止まるおそれがある。

    監視のスレッドは daemon ではないので、stop を呼ばないとアプリが終わらない。
    """

    def __init__(
        self,
        desktop: Desktop | None = None,
        clock: Callable[[], datetime] = datetime.now,
        open_ocr: Callable[[], TextReader] = open_windows_ocr,
        connect_pages: Callable[[], StreamPages | None] | None = None,
    ) -> None:
        """省けば、本物の画面・時計・OCR を使う。どれも監視のスレッドから呼ばれる。

        clock はローカル時刻で、サーバとキー入力のスレッドからも呼ばれる。
        connect_pages は、監視とは別に動いている表示ページにつなぐ。省けば、監視の間だけサーバを動かす。
        """
        self._desktop = desktop or WindowsDesktop()
        self._clock = clock
        self._open_ocr = open_ocr
        self._connect_pages = connect_pages
        self._lock = threading.Lock()  # 下の 3 つを守る。様子の変化と、その知らせの順番をそろえる
        self._status = MonitorStatus.STOPPED
        self._events: list[MonitorEvent] = []
        self._stop = threading.Event()  # 監視 1 回ごとに作り直す

    @property
    def status(self) -> MonitorStatus:
        with self._lock:
            return self._status

    def start(self, settings: WatchSettings) -> bool:
        """監視を始める。`停止中` でなければ何もせず False。設定の誤りは、後で Failed として届く。"""
        with self._lock:
            if self._status != MonitorStatus.STOPPED:
                return False
            stop = threading.Event()
            # 保存の途中で切れないよう、daemon にしない
            thread = threading.Thread(target=self._run, args=(settings, stop), name=THREAD_NAME, daemon=False)
            thread.start()  # 失敗したら `停止中` のまま。鍵を持っているので、監視の知らせは `開始中` の後になる
            self._stop = stop
            self._change_status(MonitorStatus.STARTING)
            return True

    def stop(self) -> None:
        """止める合図を出してすぐ戻る。何度呼んでもよい。`開始中` なら、監視が始まったらすぐに終わる。"""
        with self._lock:
            if self._status in (MonitorStatus.STARTING, MonitorStatus.RUNNING):
                self._change_status(MonitorStatus.STOPPING)
                self._stop.set()

    def take_events(self) -> list[MonitorEvent]:
        """たまっている知らせを、起きた順にすべて取り出す。無ければ空。"""
        with self._lock:
            events, self._events = self._events, []
            return events

    def _change_status(self, status: MonitorStatus) -> None:
        """鍵を持って呼ぶ。"""
        self._status = status
        self._events.append(StatusChanged(status))

    # ---- ここから下は監視のスレッドで動く ----

    def _run(self, settings: WatchSettings, stop: threading.Event) -> None:
        try:
            # ウィンドウを探すもの、取り込み元、OCR、SQLite は、すべて watch の中で作られて片付けられる
            watch(settings, self._desktop, stop.wait, self._clock, self, self._open_ocr, stop.is_set,
                  title_hint=TITLE_HINT, connect_pages=self._connect_pages,
                  show_song=lambda song: self._add(SongChanged(song)))
        except (InputError, OSError) as error:
            self._add(Failed(str(error) or type(error).__name__))
        except BaseException as error:  # 何が起きても、黙って消えずに理由を届ける
            self._add(Failed(f"予期しないエラーで停止: {type(error).__name__}: {error}"))
        finally:
            with self._lock:
                self._change_status(MonitorStatus.STOPPED)

    def _add(self, event: MonitorEvent) -> None:
        with self._lock:
            self._events.append(event)

    # WatchOutput として watch から呼ばれる

    def state_changed(self, state: ScreenState) -> None:
        with self._lock:
            if self._status == MonitorStatus.STARTING:  # 始めの `待機`
                self._change_status(MonitorStatus.RUNNING)
            self._events.append(StateChanged(state))

    def play_started(self, payload: dict) -> None:
        self._add(PlayStarted(payload))

    def result_recorded(self, payload: dict) -> None:
        self._add(ResultRecorded(payload))

    def best_imported(self, line: str) -> None:
        self._add(BestImported(line))

    def ocr_missing(self) -> None:
        self._add(OcrMissing())

    def log(self, text: str) -> None:
        self._add(Logged(text))
