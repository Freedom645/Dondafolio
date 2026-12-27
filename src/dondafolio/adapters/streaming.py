"""配信ページの問い合わせに答え、監視で起きたことをメッセージにする。

ここは通信をしない。サーバ（`infra/server.py`）へは `livestream.py` がつなぐ。
"""
import copy
import threading
from collections.abc import Callable
from datetime import date, datetime

from ..domain import summary
from ..domain.keycount import business_date
from ..domain.screen import ScreenState
from ..domain.timefmt import parse_local
from . import protocol
from .store import Store


class RequestHandler:
    """`protocol.answer` に渡す handler。clock はローカル時刻。"""

    def __init__(self, store: Store, clock: Callable[[], datetime] = datetime.now) -> None:
        self._store = store
        self._clock = clock

    def __call__(self, msg: object) -> list[dict]:
        type_name, request_id, args = protocol.parse_request(msg)
        if type_name == protocol.T_RECENT_REQ:
            return [protocol.recent_response(request_id, self._store.recent(args["limit"]))]
        if type_name == protocol.T_DAY_REQ:
            return [self._day(request_id, args["date"], args["days"])]
        if type_name == protocol.T_HISTORY_REQ:
            entries = self._store.history(args["uid"], args["course"], args["limit"])
            return [protocol.history_response(request_id, args["uid"], args["course"], entries)]
        raise protocol.ProtocolError(protocol.E_NOT_FOUND, f"{type_name} にはまだ対応していません", request_id)

    def _day(self, request_id: object, day: str | None, days: int) -> dict:
        if day is None:
            day = business_date(self._clock())
        else:
            day = date.fromisoformat(day).isoformat()  # "20261204" なども通るので、記録と同じ書き方にそろえる
        try:
            dates = summary.date_range(day, days)
        except OverflowError:  # 西暦 1 年より前にさかのぼる
            raise protocol.ProtocolError(protocol.E_INVALID, "date が古すぎます", request_id) from None
        results = self._store.day_results(day)
        sessions = self._store.day_sessions(day)
        return protocol.day_response(
            request_id, day,
            summary=summary.day_summary(results, sessions),
            results=results,
            plays=sessions,
            stars=summary.star_breakdown(results),
            notes_by_date=summary.notes_series(self._store.judge_by_date(dates), day, days),
            score_gain=summary.score_gain(results),
        )


class LiveEvents:
    """監視で起きたことをメッセージにして send に渡し、接続直後に送る今の値を持つ。

    snapshot は、ほかのメソッドと別のスレッドから呼んでよい。
    """

    def __init__(self, send: Callable[[dict], object], clock: Callable[[], datetime] = datetime.now) -> None:
        """clock はローカル時刻。作ったときのプレイ日を、check_day の最初の値にする。"""
        self._send = send
        self._clock = clock
        self._lock = threading.Lock()  # 下の 5 つを守る。send は鍵を持たずに呼ぶ
        self._state: str | None = None  # まだ何も知らされていなければ None
        self._state_message = protocol.state_changed(ScreenState.IDLE.value)
        self._play_message: dict | None = None  # play.started か result.recorded の、最後の 1 通
        self._select_message: dict | None = None  # 最後の play.started か result.recorded より後の、最後の select.changed
        self._date = business_date(clock())

    def state_changed(self, state: ScreenState) -> None:
        """前と同じ状態なら何も送らない。"""
        with self._lock:
            if state == self._state:
                return
            message = protocol.state_changed(str(state), self._state)
            self._state, self._state_message = str(state), message
        self._send(message)

    def play_started(self, payload: dict) -> None:
        """payload は `playing.json` と同じ形。

        曲が分からなくても `music` を None にしない。ページは `music` が無いと前の曲を出し続ける。
        """
        music = {**(payload.get("music") or {}), "course": payload.get("course")}
        self._keep_and_send(protocol.play_started(music, _business_date_of(payload)))

    def select_changed(self, message: dict) -> None:
        """message は `protocol.select_changed` の値。"""
        with self._lock:
            self._select_message = message
        self._send(message)

    def result_recorded(self, payload: dict) -> None:
        """payload は `result.json` と同じ形。足したキーもそのまま送る。"""
        # 後で呼び出し側が値を変えても、送る内容と snapshot が変わらないように写す
        self._keep_and_send(protocol.result_recorded(copy.deepcopy(payload), _business_date_of(payload)))

    def check_day(self) -> None:
        """時計を見て、プレイ日が変わっていれば 1 回だけ知らせる。ときどき呼ぶ。"""
        today = business_date(self._clock())
        with self._lock:
            if today == self._date:
                return
            previous, self._date = self._date, today
        self._send(protocol.day_rolled(previous, today))

    def snapshot(self) -> list[dict]:
        """今の状態、最後に始まったプレイか残った結果、その後に選んだ曲。無いものは入れない。"""
        with self._lock:
            return [m for m in (self._state_message, self._play_message, self._select_message) if m is not None]

    def _keep_and_send(self, message: dict) -> None:
        # 先に覚える。逆にすると、送った直後につないだページが、この 1 通を受け取れない
        with self._lock:
            self._play_message, self._select_message = message, None
        self._send(message)


def _business_date_of(payload: dict) -> str | None:
    """値の `time` が属するプレイ日。読めなければ None。"""
    at = parse_local(payload.get("time"))
    return business_date(at) if at else None
