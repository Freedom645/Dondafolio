"""配信ページの問い合わせに答え、監視で起きたことをメッセージにする。

ここは通信をしない。サーバ（`infra/server.py`）へは `livestream.py` がつなぐ。
"""
import copy
import threading
from collections import deque
from collections.abc import Callable, Sequence
from datetime import date, datetime

from ..domain import bests, summary
from ..domain.keycount import business_date
from ..domain.screen import ScreenState
from ..domain.timefmt import now_iso, parse_local
from ..domain.tweet import tweet_text
from . import protocol
from .shots import Shots, find_best_shot
from .store import Store

TWEET_DAYS_MAX = 366  # 1 つのツイート文にまとめられる日数


class RequestHandler:
    """`protocol.answer` に渡す handler。clock はローカル時刻。shots が無ければ、画像は無いものとして答える。"""

    def __init__(self, store: Store, clock: Callable[[], datetime] = datetime.now, shots: Shots | None = None) -> None:
        self._store = store
        self._clock = clock
        self._shots = shots

    def __call__(self, msg: object) -> list[dict]:
        type_name, request_id, args = protocol.parse_request(msg)
        if type_name == protocol.T_RECENT_REQ:
            entries = self._with_shots(self._store.recent(args["limit"], args["before"]))
            return [protocol.recent_response(request_id, entries)]
        if type_name == protocol.T_DAY_REQ:
            return [self._day(request_id, args["date"], args["days"])]
        if type_name == protocol.T_HISTORY_REQ:
            entries = self._with_shots(self._store.history(args["uid"], args["course"], args["limit"]))
            return [protocol.history_response(request_id, args["uid"], args["course"], entries)]
        if type_name == protocol.T_TWEET_REQ:
            return [self._tweet(request_id, args["start"], args["end"])]
        return [self._bests(request_id, args)]

    def _with_shots(self, entries: list[dict]) -> list[dict]:
        """has_shot を、いま画像を見られるかに直す。"""
        existing = self._shots.existing(self._store, [entry["id"] for entry in entries]) if self._shots else set()
        return [{**entry, "has_shot": entry["id"] in existing} for entry in entries]

    def _with_best_shot(self, chart: dict, score_type: str) -> dict:
        """自己ベストを出したプレイの画像があるかと、そのプレイの番号を足す。"""
        found = None
        if self._shots and chart["played"]:
            found = find_best_shot(
                self._shots.folder, self._store, chart["uid"], chart["course"], score_type, chart["score"])
        return {**chart, "has_shot": found is not None, "shot_id": found[0] if found else None}

    def _bests(self, request_id: object, args: dict) -> dict:
        score_type = args.pop("score_type") or self._store.last_score_type()
        total, page = bests.select(bests.build(*self._store.tables(score_type)), **args)
        page = [self._with_best_shot(chart, score_type) for chart in page]
        return protocol.bests_response(request_id, total, args["offset"], args["limit"], page, score_type=score_type)

    def _day(self, request_id: object, day: str | None, days: int) -> dict:
        if day is None:
            day = business_date(self._clock())
        else:
            day = date.fromisoformat(day).isoformat()  # "20261204" なども通るので、記録と同じ書き方にそろえる
        try:
            dates = summary.date_range(day, days)
        except OverflowError:  # 西暦 1 年より前にさかのぼる
            raise protocol.ProtocolError(protocol.E_INVALID, "date が古すぎます", request_id) from None
        results = self._with_shots(self._store.day_results(day))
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

    def _tweet(self, request_id: object, start: str | None, end: str | None) -> dict:
        """省いた日は、一番新しいプレイ日にする。まだプレイが無ければ、今のプレイ日。"""
        last = self._store.last_date() or business_date(self._clock())
        first_day, last_day = (date.fromisoformat(day or last) for day in (start, end))
        if first_day > last_day:
            raise protocol.ProtocolError(protocol.E_INVALID, "始まりの日が、終わりの日より後です", request_id)
        if (last_day - first_day).days >= TWEET_DAYS_MAX:
            raise protocol.ProtocolError(protocol.E_INVALID, f"範囲は {TWEET_DAYS_MAX} 日までです", request_id)
        plays = self._store.plays_between(first_day.isoformat(), last_day.isoformat())
        text = tweet_text(plays) if plays.count else None
        return protocol.tweet_response(request_id, text, plays.start, plays.date, plays.count)


LOG_LINES = 300  # 後からつないだページにも見せるログの行数


class LiveEvents:
    """監視で起きたことをメッセージにして send に渡し、接続直後に送る今の値を持つ。

    snapshot は、ほかのメソッドと別のスレッドから呼んでよい。
    """

    def __init__(self, send: Callable[[dict], object], clock: Callable[[], datetime] = datetime.now) -> None:
        """clock はローカル時刻。作ったときのプレイ日を、check_day の最初の値にする。"""
        self._send = send
        self._clock = clock
        self._lock = threading.Lock()  # 下の 7 つを守る。send は鍵を持たずに呼ぶ
        self._state: str | None = None  # まだ何も知らされていなければ None
        self._state_message = protocol.state_changed(ScreenState.IDLE.value)
        self._play_message: dict | None = None  # play.started か result.recorded の、最後の 1 通
        self._select_message: dict | None = None  # 最後の play.started か result.recorded より後の、最後の select.changed
        self._judge_message: dict | None = None  # 最後の judge.tick
        self._lines: deque[dict] = deque(maxlen=LOG_LINES)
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

    def judge_counted(self, current: dict, daily: dict) -> None:
        """打鍵数。current は最後のプレイ、daily は今のプレイ日の合計。"""
        message = protocol.judge_tick(current, daily, business_date(self._clock()))
        with self._lock:
            self._judge_message = message
        self._send(message)

    def log_appended(self, lines: Sequence[tuple[datetime, str]]) -> None:
        """ツールのログ。時刻と文の組を、古い順に。"""
        entries = [{"ts": now_iso(at), "text": text} for at, text in lines]
        if not entries:
            return
        with self._lock:
            self._lines.extend(entries)
        self._send(protocol.log_appended(entries))

    def check_day(self) -> bool:
        """時計を見て、プレイ日が変わっていれば 1 回だけ知らせ、真を返す。ときどき呼ぶ。"""
        today = business_date(self._clock())
        with self._lock:
            if today == self._date:
                return False
            previous, self._date = self._date, today
        self._send(protocol.day_rolled(previous, today))
        return True

    def key_hit(self, side: str) -> None:
        """演奏中に叩いた 1 打。覚えないので、後からつないだページには出ない。"""
        self._send(protocol.input_hit(side))

    def watch_ended(self) -> None:
        """監視が終わった。`待機` にし、選んでいた曲と演奏中の曲を消す。最後の結果は覚えたままにする。"""
        cleared = None
        with self._lock:
            playing = self._play_message is not None and self._play_message["type"] == protocol.T_PLAY_STARTED
            if playing or self._select_message is not None:
                # 切れている間に監視が終わったページも、つなぎ直したときに消せるよう、覚えておく
                cleared = self._select_message = protocol.select_changed(None)
            if playing:
                self._play_message = None
        self.state_changed(ScreenState.IDLE)  # 演奏中のページは曲の選択を受け付けないので、先に送る
        if cleared is not None:
            self._send(cleared)

    def snapshot(self) -> list[dict]:
        """今の状態、最後に始まったプレイか残った結果、その後に選んだ曲、打鍵数、ログ。無いものは入れない。"""
        with self._lock:
            log = protocol.log_appended(self._lines) if self._lines else None
            return [m for m in (self._state_message, self._play_message, self._select_message, self._judge_message, log)
                    if m is not None]

    def _keep_and_send(self, message: dict) -> None:
        # 先に覚える。逆にすると、送った直後につないだページが、この 1 通を受け取れない
        with self._lock:
            self._play_message, self._select_message = message, None
        self._send(message)


def _business_date_of(payload: dict) -> str | None:
    """値の `time` が属するプレイ日。読めなければ None。"""
    at = parse_local(payload.get("time"))
    return business_date(at) if at else None
