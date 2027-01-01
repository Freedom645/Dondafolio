"""配信ページのサーバと、監視で起きたことをそこへ渡す部品。仕様は docs/stream-dev.md。

- `StreamPages`: ページを出す側。監視していなくても、記録の問い合わせに答える
- `WatchFeed`: 監視をつなぐ側。監視の間だけ、場面・曲・結果・ログ・打鍵を渡す
- `CurrentSong`: 今の曲を、ページを使わずに知らせる。アプリのウィンドウが使う
- `LiveStream`: `StreamPages` と `WatchFeed` を一緒に始めて止める。`watch --stream` が使う。アプリでは、開いている間 `pages.py` が `StreamPages` を動かす

どれも、失敗しても例外を出さず、理由をログに 1 回だけ渡す。監視と記録を止めないため。
"""
import errno
import queue
import sqlite3
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from ..application.selecting import Selection
from ..domain import keycount
from ..domain.keys import KeyMap, KeyScene
from ..domain.screen import ScreenState
from . import protocol
from .keyboard import Keyboard, OpenKeyboard, open_raw_keyboard
from .shots import Shots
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


# プレイの番号と、小さい画像かを受け取り、送る画像を返す。見せられなければ None
DrawShot = Callable[[int, bool], bytes | None]
# プレイの番号の列と、並べる形を受け取り、1 枚にまとめた画像を返す。見せられなければ None
DrawMerged = Callable[[Sequence[int], str], bytes | None]

# ポート、同じネットワークからのアクセスを許可するか、届いた 1 通への返事を作る関数、接続直後に送る値を返す関数、ログ、
# リザルトの画像を作る関数と、まとめた画像を作る関数（見せないなら None）。関数はサーバのスレッドから呼ばれる
OpenServer = Callable[
    [int, bool, Callable[[str], list[dict]], Callable[[], list[dict]], Callable[[str], object], DrawShot | None,
     DrawMerged | None], Server]


def open_stream_server(
    port: int,
    lan: bool,
    on_message: Callable[[str], list[dict]],
    snapshot: Callable[[], list[dict]],
    log: Callable[[str], object],
    draw_shot: DrawShot | None = None,
    draw_merged: DrawMerged | None = None,
) -> Server:
    """本物のサーバ。まだ始めない。lan でなければ、この PC の中だけで待ち受ける。infra は使うときに読み込む。"""
    from ..infra.netinfo import ANY_HOSTS
    from ..infra.server import DEFAULT_HOST, StreamServer, websockets_available

    if not websockets_available():
        raise OSError('websockets がありません。pip install -e ".[stream]" で入れてください')
    return StreamServer(ANY_HOSTS[0] if lan else DEFAULT_HOST, port, on_message=on_message, snapshot=snapshot, log=log,
                        draw_shot=draw_shot, draw_merged=draw_merged)


class _Logs:
    """どのスレッドから入れてもよく、write を呼んだスレッドで log に渡す行。同じ行は 1 回だけ渡す。"""

    def __init__(self, log: Callable[[str], object]) -> None:
        self._log = log
        self._waiting: queue.SimpleQueue[str] = queue.SimpleQueue()  # まだ log に渡していない行
        self._logged: set[str] = set()  # log に渡した行

    def put(self, text: str) -> None:
        self._waiting.put(text)

    def clean_up(self, step: Callable[[], object]) -> None:
        """失敗しても例外にせず、理由を入れる。"""
        try:
            step()
        except Exception as error:
            self.put(f"終了処理の一部に失敗: {type(error).__name__}: {error}")

    def write(self) -> None:
        while True:
            try:
                text = self._waiting.get_nowait()
            except queue.Empty:
                return
            if text not in self._logged:
                self._logged.add(text)
                self._log(text)

    def forget(self) -> None:
        """渡した行を忘れ、同じ行をまた渡せるようにする。"""
        self._logged.clear()


class _Records:
    """読むだけの SQLite。ファイルがまだ無ければ空の記録を返し、できてから開く。ファイルは作らない。

    どのスレッドから呼んでもよい。
    """

    def __init__(self, database: Path, log: Callable[[str], object]) -> None:
        self._database = database
        self._log = log
        self._lock = threading.Lock()
        self._empty = Store(":memory:")
        self._store: Store | None = None
        self._closed = False

    def store(self) -> Store:
        """今読める記録。受け取った側は閉じない。SQLite として読めなければ sqlite3.Error。"""
        with self._lock:
            if self._store is None and not self._closed:
                self._store = self._open()
            return self._store or self._empty

    def _open(self) -> Store | None:
        """表が今の形にそろうまでは None。作ったり直したりするのは、記録する側の仕事。"""
        try:
            store = Store(self._database, existing=True)
            if store.is_current():
                return store
            store.close()
        except FileNotFoundError:
            return None
        except OSError:  # 表がまだ無い
            pass
        self._log("記録のファイルの準備ができていないため、OBS・スマホ向けページに記録が出ません。監視を開始すると出ます")
        return None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            store, self._store = self._store, None
        try:
            if store:
                store.close()
        finally:
            self._empty.close()


def _with_best(payload: dict, store: Store) -> dict:
    """曲の番号と★と、今の自己ベストを足す。一番新しい記録の結果でなければ、そのまま返す。"""
    recent = store.recent(1)
    if not recent or recent[0]["stamp"] != payload.get("stamp") or not recent[0]["music"]:
        return payload
    music = recent[0]["music"]
    uid, course = music.get("uid"), payload.get("course")
    if uid is None or course is None:
        return payload
    bests, score_type = store.song_bests(uid)
    return {
        **payload,
        "music": {**(payload.get("music") or {}), "uid": uid, "star": music.get("star")},
        "best_after": protocol.record_object(bests.get(course)),
        "courses": protocol.course_objects(store.stars(uid), bests),
        "best_score_type": score_type,
    }


def _with_new_title(message: dict, store: Store) -> dict:
    """結果を送った後に、利用者が曲名を入力するか直していれば、記録に合わせた写しを返す。"""
    payload = message["payload"]
    recent = store.recent(1)
    if not recent or recent[0]["stamp"] != payload.get("stamp"):
        return message
    entry = recent[0]
    if entry["music"]["title"] == (payload.get("music") or {}).get("title"):
        return message
    named = {name: value for name, value in payload.items() if name not in ("courses", "best_score_type")}
    named |= {name: entry[name] for name in ("best_before", "best_after", "new_best", "new_crown")}
    named["music"] = protocol.music_object(entry["music"], payload.get("course"))
    return {**message, "payload": _with_best(named, store)}


def _with_selected(payload: dict, selected: Selection | None) -> dict:
    """選曲画面と同じ曲だと確かめられたときだけ、そこで選んでいた難易度と★を足す。payload は `playing.json` と同じ形。"""
    music = payload.get("music") or {}
    title = music.get("title")
    if selected is None or selected.song is None or selected.course is None or title is None or title != selected.song.title:
        return payload
    known, course = selected.song.music, selected.course
    if known is not None and music.get("subtitle") and music["subtitle"] != known.subtitle:
        return payload
    return {**payload, "course": course, "music": {
        **music, "uid": known.uid if known else None, "star": music.get("star") or selected.stars[course]}}


@dataclass(frozen=True)
class ShownSong:
    """ページの `now-playing/` に出すものと同じ、今の曲。分からない値は None。"""

    title: str | None = None
    subtitle: str | None = None
    course: int | None = None
    star: int | None = None


class CurrentSong:
    """選んだ曲、始まった曲、記録した曲を show に渡す。監視 1 回ごとに作り、監視のスレッドから呼ぶ。"""

    def __init__(self, show: Callable[[ShownSong], object], store: Store | None) -> None:
        """store は、結果の★を補うのに使う記録。楽曲リストが無ければ None。"""
        self._show = show
        self._store = store
        self._selected: Selection | None = None  # 選曲画面で最後に選んでいたもの

    def select_changed(self, selection: Selection) -> None:
        self._selected = selection
        song, course = selection.song, selection.course
        known = song.music if song else None
        self._show(ShownSong(
            song.title if song else None, (known.subtitle or None) if known else None, course,
            None if course is None else selection.stars[course]))

    def play_started(self, payload: dict) -> None:
        self._show_payload(_with_selected(payload, self._selected))

    def result_recorded(self, payload: dict) -> None:
        """結果を SQLite に残した後に呼ぶ。payload は書き換えない。"""
        if self._store is not None:
            try:
                payload = _with_best(payload, self._store)
            except (OSError, sqlite3.Error):  # ★を補えないだけなので、記録と監視は続ける
                pass
        self._show_payload(payload)

    def _show_payload(self, payload: dict) -> None:
        music = payload["music"]
        self._show(ShownSong(music["title"], music["subtitle"], payload["course"], music["star"] or None))


class StreamPages:
    """ページを出す側。監視していなくても、問い合わせに答え、プレイ日の変わり目を知らせる。

    start・tick・close は、持ち主の 1 つのスレッドから呼ぶ。ほかは、どのスレッドから呼んでもよい。
    ほかのスレッドで出たログはためておき、start・tick・close で log に渡す。
    """

    def __init__(self, database: Path, port: int, clock: Callable[[], datetime], log: Callable[[str], object],
                 open_server: OpenServer = open_stream_server, *, lan: bool = False, shots: Shots | None = None) -> None:
        """database は、まだ無くてもよい。clock はローカル時刻で、サーバのスレッドからも呼ばれる。

        shots があれば、リザルトの画像も見せる。
        """
        self._database = database
        self._shots = shots
        self._port = port
        self._lan = lan
        self._clock = clock
        self._logs = _Logs(log)
        self._open_server = open_server
        self._server: Server | None = None
        self._records: _Records | None = None
        self._events: LiveEvents | None = None  # 配信できている間だけある

    @property
    def running(self) -> bool:
        """配信できているか。"""
        return self._events is not None

    def start(self) -> None:
        """始まっていれば何もしない。始められなければ、理由をログに渡す。close の後に、また始められる。"""
        if self._server is not None:
            return
        self._logs.forget()  # 始め直したときは、待ち受けている場所や、また始められない理由も知らせる
        try:
            records = self._records = _Records(self._database, self._logs.put)  # 記録用とは別の接続
            events = LiveEvents(self._broadcast, self._clock)
            shots = self._shots

            def handle(message: object) -> list[dict]:
                return RequestHandler(records.store(), self._clock, shots)(message)

            def draw_shot(play_id: int, small: bool) -> bytes | None:
                return shots.picture(records.store(), play_id, small) if shots else None

            def draw_merged(play_ids: Sequence[int], layout: str) -> bytes | None:
                return shots.merged(records.store(), play_ids, layout) if shots else None

            self._server = self._open_server(
                self._port,
                self._lan,
                lambda text: protocol.answer(text, handle, self._logs.put),
                lambda: self._snapshot(events, records),
                self._logs.put,
                draw_shot if shots else None,
                draw_merged if shots else None,
            )
            self._server.start()
            self._events = events
            self.count_notes(None)
        except Exception as error:  # 何が起きても、記録と監視は続ける
            in_use = isinstance(error, OSError) and error.errno == errno.EADDRINUSE
            reason = f"ポート {self._port} は使用中です" if in_use else str(error) or type(error).__name__
            self._logs.put(f"OBS・スマホ向けページを使えません（監視は続けます）: {reason}")
            self.close()
        self._logs.write()

    def tick(self) -> None:
        """監視していない間も、ときどき呼ぶ。プレイ日の変わり目を知らせ、たまったログを書く。"""
        self.tell(lambda events: self.count_notes(None) if events.check_day() else None)
        self._logs.write()

    def close(self) -> None:
        """サーバを止めてから SQLite を閉じ、残りのログを書く。何度呼んでもよい。"""
        self._events = None
        server, self._server = self._server, None
        records, self._records = self._records, None
        try:
            if server:
                self._logs.clean_up(server.stop)
        finally:
            if records:
                self._logs.clean_up(records.close)
            self._logs.write()

    def _snapshot(self, events: LiveEvents, records: _Records) -> list[dict]:
        """接続直後に送る値。最後の結果の曲名を後から入力・修正していれば、新しい曲名にする。"""
        messages = events.snapshot()
        try:
            return [_with_new_title(message, records.store()) if message["type"] == protocol.T_RESULT else message
                    for message in messages]
        except Exception as error:  # 記録を読めなくても、つなげるようにする
            self._logs.put(f"最後の結果の曲名を確かめられません: {type(error).__name__}: {error}")
            return messages

    def store(self) -> Store:
        """読むだけの記録。tell に渡す step の中で使う。"""
        records = self._records
        if records is None:
            raise RuntimeError("配信していません")
        return records.store()

    def count_notes(self, play: dict | None) -> None:
        """打鍵数は結果が出たときに増える。演奏中の判定は読んでいない。"""
        self.tell(lambda events: events.judge_counted(
            keycount.from_judge(play), self.store().daily_judge(keycount.business_date(self._clock()))))

    def tell(self, step: Callable[[LiveEvents], object]) -> None:
        """配信できている間だけ step を行う。失敗しても例外にしない。"""
        events = self._events
        if events is None:
            return
        try:
            step(events)
        except Exception as error:  # 何が起きても、記録と監視は続ける
            if self._events is events:  # 別のスレッドで止められたための失敗は、知らせない
                self._logs.put(f"OBS・スマホ向けページへの送信に失敗: {type(error).__name__}: {error}")

    def _broadcast(self, message: dict) -> None:
        server = self._server
        if server:
            server.broadcast(message)


class WatchFeed:
    """監視をつなぐ側。監視 1 回ごとに start と close を呼ぶ。close の後に、またつなげる。

    どのメソッドも監視のスレッドから呼ぶ。pages が配信していなければ何も送らない。
    """

    def __init__(self, pages: StreamPages, log: Callable[[str], object], *, keys: str | None = None,
                 open_keyboard: OpenKeyboard = open_raw_keyboard, scene: KeyScene = KeyScene.PLAYING,
                 is_foreground: Callable[[], bool] = lambda: False) -> None:
        """keys は、叩いたことを送る 4 つのキー。None なら、キー入力を受け取らない。scene は、送る場面。

        is_foreground は、ゲームが前面にあるか。scene が FRONT のとき、1 打ごとにキーのスレッドから呼ぶので、軽い処理だけにする。
        """
        self._pages = pages
        self._logs = _Logs(log)
        self._keys = keys
        self._open_keyboard = open_keyboard
        self._scene = scene
        self._is_foreground = is_foreground
        self._keyboard: Keyboard | None = None
        self._playing = False
        self._selected: Selection | None = None  # 選曲画面で最後に選んでいたもの

    def start(self) -> None:
        if self._keys is not None and self._pages.running:
            self._start_keyboard(self._keys)
        self._logs.write()

    def _start_keyboard(self, keys: str) -> None:
        """使えなくても、ほかのページの配信は続ける。"""
        try:
            key_map = KeyMap(keys)

            def on_key(vkey: int, pressed: bool) -> None:
                side = key_map.feed(vkey, pressed)
                if side is not None and self._may_send():
                    self._pages.tell(lambda events: events.key_hit(side))

            self._keyboard = self._open_keyboard(key_map.map.keys(), on_key)
            self._keyboard.start()
        except Exception as error:  # 何が起きても、記録と監視は続ける
            self._logs.put(f"入力表示を使えません（監視は続けます）: {error or type(error).__name__}")
            self._stop_keyboard()

    def _may_send(self) -> bool:
        """いまの 1 打を送ってよいか。ほかのアプリで打った字のことを送らないよう、ALWAYS でなければ、確かなときだけにする。"""
        if self._scene is KeyScene.ALWAYS:
            return True
        if self._scene is KeyScene.PLAYING:
            return self._playing
        try:
            return self._is_foreground()
        except Exception:  # 前面のウィンドウのことは、ログにも残さない
            return False

    def _stop_keyboard(self) -> None:
        self._playing = False
        keyboard, self._keyboard = self._keyboard, None
        if keyboard:
            self._logs.clean_up(keyboard.stop)

    def state_changed(self, state: ScreenState) -> None:
        self._playing = state is ScreenState.PLAYING
        self._pages.tell(lambda events: events.state_changed(state))

    def play_started(self, payload: dict) -> None:
        """プレイ開始画面に難易度は出ないので、選曲画面と曲名が同じなら、そこで選んでいた難易度を補う。"""
        self._pages.tell(lambda events: events.play_started(_with_selected(payload, self._selected)))

    def select_changed(self, selection: Selection) -> None:
        self._selected = selection
        self._pages.tell(lambda events: events.select_changed(self._select_message(selection)))

    def result_recorded(self, payload: dict) -> None:
        """結果を SQLite に残した後に呼ぶ。曲の番号と、更新した後の自己ベストを足して送る。"""
        self._pages.tell(lambda events: events.result_recorded(_with_best(payload, self._pages.store())))
        self._pages.count_notes(payload.get("play"))

    def log_appended(self, lines: Sequence[tuple[datetime, str]]) -> None:
        """ツールのログ。個人のフォルダ名などは、渡す前に消しておく。"""
        self._pages.tell(lambda events: events.log_appended(lines))

    def tick(self) -> None:
        """画面を 1 回見るごとに呼ぶ。たまったログを書く。"""
        self._logs.write()

    def close(self) -> None:
        """キー入力を止め、ページを `待機` に戻す。ページは出したままにする。何度呼んでもよい。"""
        try:
            self._stop_keyboard()
        finally:
            self._selected = None
            self._pages.tell(lambda events: events.watch_ended())
            self._logs.write()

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
        bests, score_type = self._pages.store().song_bests(known.uid) if known else ({}, None)
        return protocol.select_changed(
            music, bests.get(course), courses=protocol.course_objects(selection.stars, bests), score_type=score_type)


class LiveStream(WatchFeed):
    """監視と一緒に始めて止める配信。どのメソッドも監視のスレッドから呼ぶ。使い終わったら close を呼ぶ。"""

    def __init__(self, database: Path, port: int, clock: Callable[[], datetime], log: Callable[[str], object],
                 open_server: OpenServer = open_stream_server, *, lan: bool = False, keys: str | None = None,
                 open_keyboard: OpenKeyboard = open_raw_keyboard, shots: Shots | None = None,
                 scene: KeyScene = KeyScene.PLAYING, is_foreground: Callable[[], bool] = lambda: False) -> None:
        super().__init__(StreamPages(database, port, clock, log, open_server, lan=lan, shots=shots), log,
                         keys=keys, open_keyboard=open_keyboard, scene=scene, is_foreground=is_foreground)

    def start(self) -> None:
        self._pages.start()
        super().start()

    def tick(self) -> None:
        self._pages.tick()
        super().tick()

    def close(self) -> None:
        """キー入力、サーバの順に止める。サーバも止まるので、選んでいる曲を消す知らせは送らない。"""
        try:
            self._stop_keyboard()
        finally:
            self._pages.close()
            self._logs.write()
