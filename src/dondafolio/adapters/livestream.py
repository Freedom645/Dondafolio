"""監視で起きたことを、配信ページのサーバにつなぐ。使い方は docs/stream.md。

配信に失敗しても例外を出さず、理由をログに 1 回だけ渡す。監視と記録を止めないため。
"""
import errno
import queue
from collections.abc import Callable, Collection, Sequence
from datetime import datetime
from pathlib import Path
from typing import Protocol

from ..application.selecting import Selection
from ..domain import keycount
from ..domain.keys import KeyMap
from ..domain.records import COURSES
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


# ポート、同じネットワークからのアクセスを許可するか、届いた 1 通への返事を作る関数、接続直後に送る値を返す関数、ログ。関数はサーバのスレッドから呼ばれる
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


class Keyboard(Protocol):
    """`infra/keyinput.py` の RawKeyboard のうち、ここで使うもの。"""

    def start(self) -> object:
        """始められなければ例外。"""
        ...

    def stop(self) -> None:
        """start が失敗した後にも呼ぶ。"""
        ...


# 受け取るキーの番号と、キーの上げ下げを受け取る関数。関数は専用のスレッドから呼ばれる
OpenKeyboard = Callable[[Collection[int], Callable[[int, bool], None]], Keyboard]


def open_raw_keyboard(vkeys: Collection[int], on_key: Callable[[int, bool], None]) -> Keyboard:
    """本物のキーボード。まだ始めない。"""
    from ..infra.keyinput import RawKeyboard

    return RawKeyboard(vkeys, on_key)


class LiveStream:
    """配信 1 回分。どのメソッドも監視のスレッドから呼ぶ。使い終わったら close を呼ぶ。

    サーバのスレッドから出たログはためておき、tick と close で log に渡す。
    """

    def __init__(self, database: Path, port: int, clock: Callable[[], datetime], log: Callable[[str], object],
                 open_server: OpenServer = open_stream_server, *, lan: bool = False, keys: str | None = None,
                 open_keyboard: OpenKeyboard = open_raw_keyboard) -> None:
        """database は、すでにある SQLite。clock はローカル時刻で、サーバのスレッドからも呼ばれる。

        keys は、演奏中に叩いたことを送る 4 つのキー。None なら、キー入力を受け取らない。
        """
        self._database = database
        self._port = port
        self._lan = lan
        self._clock = clock
        self._log = log
        self._open_server = open_server
        self._keys = keys
        self._open_keyboard = open_keyboard
        self._keyboard: Keyboard | None = None
        self._playing = False
        self._waiting: queue.SimpleQueue[str] = queue.SimpleQueue()  # まだ log に渡していない行
        self._logged: set[str] = set()  # log に渡した行。同じ失敗を繰り返し出さない
        self._server: Server | None = None
        self._store: Store | None = None
        self._events: LiveEvents | None = None  # 配信できている間だけある
        self._selected: Selection | None = None  # 選曲画面で最後に選んでいたもの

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
            self._count_notes(None)
        except Exception as error:  # 何が起きても、記録と監視は続ける
            in_use = isinstance(error, OSError) and error.errno == errno.EADDRINUSE
            reason = f"ポート {self._port} は使用中です" if in_use else str(error) or type(error).__name__
            self._waiting.put(f"OBS・スマホ用ページを使えません（監視は続けます）: {reason}")
            self.close()
        else:
            if self._keys is not None:
                self._start_keyboard(self._keys)
        self._write_logs()

    def _start_keyboard(self, keys: str) -> None:
        """使えなくても、ほかのページの配信は続ける。"""
        try:
            key_map = KeyMap(keys)

            def on_key(vkey: int, pressed: bool) -> None:
                side = key_map.feed(vkey, pressed)
                # ほかのアプリで打った字のことを送らないよう、演奏中だけにする
                if side is not None and self._playing:
                    self._broadcast(protocol.input_hit(side))

            self._keyboard = self._open_keyboard(key_map.map.keys(), on_key)
            self._keyboard.start()
        except Exception as error:  # 何が起きても、記録と監視は続ける
            self._waiting.put(f"入力表示を使えません（監視は続けます）: {error or type(error).__name__}")
            self._stop_keyboard()

    def _stop_keyboard(self) -> None:
        keyboard, self._keyboard = self._keyboard, None
        if keyboard:
            keyboard.stop()

    def state_changed(self, state: ScreenState) -> None:
        self._playing = state is ScreenState.PLAYING
        self._tell(lambda events: events.state_changed(state))

    def play_started(self, payload: dict) -> None:
        """プレイ開始画面に難易度は出ないので、選曲画面と曲名が同じなら、そこで選んでいた難易度を補う。"""
        self._tell(lambda events: events.play_started(self._with_selected(payload)))

    def select_changed(self, selection: Selection) -> None:
        self._selected = selection
        self._tell(lambda events: events.select_changed(self._select_message(selection)))

    def result_recorded(self, payload: dict) -> None:
        """結果を SQLite に残した後に呼ぶ。曲の番号と、更新した後の自己ベストを足して送る。"""
        self._tell(lambda events: events.result_recorded(self._with_best(payload)))
        self._count_notes(payload.get("play"))

    def log_appended(self, lines: Sequence[tuple[datetime, str]]) -> None:
        """ツールのログ。個人のフォルダ名などは、渡す前に消しておく。"""
        self._tell(lambda events: events.log_appended(lines))

    def tick(self) -> None:
        """画面を 1 回見るごとに呼ぶ。プレイ日の変わり目を知らせ、たまったログを書く。"""
        self._tell(lambda events: self._count_notes(None) if events.check_day() else None)
        self._write_logs()

    def close(self) -> None:
        """キー入力とサーバを止めてから SQLite を閉じ、残りのログを書く。何度呼んでもよい。"""
        self._events = None
        try:
            self._stop_keyboard()
        finally:
            self._close_server()

    def _close_server(self) -> None:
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

    def _count_notes(self, play: dict | None) -> None:
        """打鍵数は結果が出たときに増える。演奏中の判定は読んでいない。"""
        store = self._store
        if store is not None:
            self._tell(lambda events: events.judge_counted(
                keycount.from_judge(play), store.daily_judge(keycount.business_date(self._clock()))))

    def _select_message(self, selection: Selection) -> dict:
        song, course = selection.song, selection.course
        known = song.music if song else None
        music = {
            "uid": known.uid if known else None,
            "title": song.title if song else None,
            "subtitle": (known.subtitle or None) if known else None,
            "course": course,
            "star": None if course is None else selection.stars[course],
        }
        bests, score_type = self._bests(known.uid if known else None)
        return protocol.select_changed(
            music, bests.get(course), courses=protocol.course_objects(selection.stars, bests), score_type=score_type)

    def _bests(self, uid: int | None) -> tuple[dict, str | None]:
        return self._store.song_bests(uid) if self._store and uid is not None else ({}, None)

    def _with_selected(self, payload: dict) -> dict:
        selected = self._selected
        music = payload.get("music") or {}
        title = music.get("title")
        if selected is None or selected.song is None or selected.course is None or title is None or title != selected.song.title:
            return payload
        known, course = selected.song.music, selected.course
        if known is not None and music.get("subtitle") and music["subtitle"] != known.subtitle:
            return payload
        return {**payload, "course": course, "music": {
            **music, "uid": known.uid if known else None, "star": music.get("star") or selected.stars[course]}}

    def _with_best(self, payload: dict) -> dict:
        recent = self._store.recent(1) if self._store else []
        if not recent or recent[0]["stamp"] != payload.get("stamp") or not recent[0]["music"]:
            return payload
        music = recent[0]["music"]
        uid, course = music.get("uid"), payload.get("course")
        if uid is None or course is None:
            return payload
        bests, score_type = self._bests(uid)
        stars = self._store.stars(uid) if self._store else (None,) * len(COURSES)
        return {
            **payload,
            "music": {**(payload.get("music") or {}), "uid": uid, "star": music.get("star")},
            "best_after": protocol.record_object(bests.get(course)),
            "courses": protocol.course_objects(stars, bests),
            "best_score_type": score_type,
        }

    def _broadcast(self, message: dict) -> None:
        if self._server:
            self._server.broadcast(message)

    def _tell(self, step: Callable[[LiveEvents], object]) -> None:
        if self._events is None:
            return
        try:
            step(self._events)
        except Exception as error:  # 何が起きても、記録と監視は続ける
            self._waiting.put(f"OBS・スマホ用ページへの送信に失敗: {type(error).__name__}: {error}")

    def _write_logs(self) -> None:
        while True:
            try:
                text = self._waiting.get_nowait()
            except queue.Empty:
                return
            if text not in self._logged:
                self._logged.add(text)
                self._log(text)
