"""WebSocket メッセージのエンベロープと組み立て。

    {"type": "<種別>", "ts": "<ISO8601+offset>", "schema": "v1", "payload": {...}}

`payload` の中身は **`result.json` のキー名をそのまま使う**。ファイル出力と食い違うと、
外部ツールが 2 通りの変換を持つことになるため。種別名とキー名は変えない。足すときは新しいキーで。

譜面の識別子は `uid`（このツールが曲に振る番号）と `course`（0-4）の組。
ここは通信をしない純粋関数だけを置く。
"""
from __future__ import annotations

import datetime
import json

from ..domain import bests
from ..domain.play import SCORE_TYPES
from ..domain.records import COURSES, CROWN_UNPLAYED, course_name, crown_name
from ..domain.summary import DAYS_DEFAULT, DAYS_MAX
from ..domain.timefmt import now_iso, to_iso  # noqa: F401 - 使う側は protocol 経由で呼ぶ

SCHEMA = "v1"

# サーバ -> クライアント
T_STATE = "state.changed"
T_SELECT = "select.changed"
T_PLAY_STARTED = "play.started"
T_JUDGE = "judge.tick"
T_LOG = "log.appended"
T_RESULT = "result.recorded"
T_DAY_ROLLED = "day.rolled"
T_ERROR = "error"
T_INPUT = "input.hit"           # キー入力 1 打（/input/）

# クライアント -> サーバ（要求と応答）。**読み取りの問い合わせだけ。**
# ゲームを操作する要求は仕様として存在しない（足さないこと）
T_HISTORY_REQ = "history.request"
T_HISTORY_RES = "history.response"
T_RECENT_REQ = "recent.request"
T_RECENT_RES = "recent.response"
T_DAY_REQ = "day.request"
T_DAY_RES = "day.response"
T_BESTS_REQ = "bests.request"
T_BESTS_RES = "bests.response"
T_TWEET_REQ = "tweet.request"
T_TWEET_RES = "tweet.response"

REQUEST_TYPES = (T_HISTORY_REQ, T_RECENT_REQ, T_DAY_REQ, T_BESTS_REQ, T_TWEET_REQ)

# エラーコード。認証を持たないので AUTH_* は定義しない
E_INVALID = "INVALID_REQUEST"
E_NOT_FOUND = "NOT_FOUND"
E_INTERNAL = "INTERNAL"

LIMIT_MAX = 50
LIMIT_DEFAULT = 10

COURSE_MAX = max(COURSES)
CROWN_VALUES = (0, 2, 3, 4)


class ProtocolError(Exception):
    """要求が仕様を満たさない。`code` はそのままエラー応答に載る。"""

    def __init__(self, code, message, request_id=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.request_id = request_id


def envelope(type_name, payload, ts=None):
    return {
        "type": type_name,
        "ts": ts or now_iso(),
        "schema": SCHEMA,
        "payload": payload or {},
    }


# ------------------------------------------------------------------ 共通の型

def music_object(m, course=None):
    """譜面を配信用の共通形に揃える。

    `course` を中に持つものも、`result.json` の `music`（`course` は外側にある）も受ける。後者のときは
    `course` を引数で渡す。どちらで来ても同じキーが並ぶようにする
    （ブラウザソースが場合分けせずに済むように）。
    """
    if not m:
        return None
    c = m.get("course", course)
    if c is None:
        c = course
    return {
        "uid": m.get("uid"),
        "id": m.get("id"),
        "title": m.get("title"),
        "subtitle": m.get("subtitle"),
        "genre": m.get("genre"),
        "course": c,
        "course_name": course_name(c) if c is not None else None,
        "star": m.get("star"),
    }


def record_object(r):
    """自己ベストを配信用の形に揃える。`records.Best` でも dict でも受ける。

    キー名は `result.json` の `best_after` に合わせる。**遊んだことが無ければ
    None**。
    """
    if r is None:
        return None
    get = r.get if isinstance(r, dict) else (lambda k: getattr(r, k, None))
    score, plays, crown = get("score") or 0, get("play_count") or 0, get("crown")
    if not score and not plays and crown in (None, CROWN_UNPLAYED):  # `records.Best.played` と同じ決め方
        return None
    return {
        "score": get("score"),
        "good": get("good"),
        "ok": get("ok"),
        "bad": get("bad"),
        "combo": get("combo"),
        "renda": get("renda"),
        "crown": crown,
        "crown_name": crown_name(crown) if crown is not None else None,
        "play_count": get("play_count"),
    }


# ------------------------------------------------------------------ 通知

def state_changed(state, previous=None, ts=None):
    """画面状態。値は `state.txt` と同じ 4 語（選曲画面 / プレイ中 / …）。"""
    return envelope(T_STATE, {
        "state": state,
        "previous_state": previous,
    }, ts)


def select_changed(music, record=None, ts=None, *, courses=(), score_type=None):
    """選曲画面で選んでいる譜面。読めないときは `music` の中の値が None。監視が終わったときは `music` が None。

    `record` はその譜面の**自己ベスト**。
    まだ 1 度も遊んでいなければ None。`courses` は `course_objects` の値で、その曲のすべての難易度。
    `score_type` は、`record` と `courses` のスコアの種類。
    """
    return envelope(T_SELECT, {
        "music": music_object(music),
        "record": record_object(record),
        "courses": list(courses),
        "score_type": score_type,
    }, ts)


def course_objects(stars, bests):
    """難易度ごとの★と自己ベスト。★も自己ベストも無い難易度は入れない。

    `stars` は難易度の順で、分からなければ None か 0。`bests` は `{course: Best}`。
    """
    return [{
        "course": course,
        "course_name": course_name(course),
        "star": star or None,
        "record": record_object(bests.get(course)),
    } for course, star in zip(COURSES, stars, strict=True) if star or course in bests]


def play_started(music, business_date, ts=None):
    """プレイ中に入った。

    `music` は**選曲画面から持ち越した暫定値**で、確定はリザルト時
    （`result.recorded`）。持ち越せなかった場合は None。
    """
    return envelope(T_PLAY_STARTED, {
        "music": music_object(music),
        "business_date": business_date,
    }, ts)


def judge_tick(current, daily, business_date, live=None, ts=None):
    """判定数。`current` は今のプレイ、`daily` はプレイ日累計。

    `live` は演奏中のスコアとコンボ（`{"score", "combo"}`）。読めなければ None。
    """
    return envelope(T_JUDGE, {
        "current": dict(current),
        "daily": dict(daily),
        "business_date": business_date,
        "live": dict(live) if live else None,
    }, ts)


def log_appended(lines, ts=None):
    """ツールのログ。**スマホや別 PC から様子を見るウィンドウ**（`/log/`）。

    `lines` は `{"ts": ISO8601, "text": "..."}` の並び。接続直後は溜めて
    ある分をまとめて、以後は 1 行ずつ流す（形は同じ）。
    `text` には改行が入りうる（トレースバックを 1 件として持つため）。
    """
    return envelope(T_LOG, {"lines": list(lines)}, ts)


def input_hit(side, ts=None):
    """キー入力 1 打。`side` は `kl` / `dl` / `dr` / `kr`（カッ左・ドン左・ドン右・カッ右）。

    **1 打ごとに 1 通、すぐ送る**（まとめると表示が遅れる）。中身は打ち分けだけで、
    どのキーを押したかは送らない。時刻はページ側が受け取った瞬間を使う。
    """
    return envelope(T_INPUT, {"side": side}, ts)


def result_recorded(payload, business_date, ts=None):
    """リザルト。`payload` は `result.json` と同じ内容。

    足すのは `business_date` / `time_iso` と、`music` を共通形にしたものだけ
    （`result.json` 側には足さない。互換契約のため）。呼び出し側の dict は
    書き換えない。
    """
    body = dict(payload)
    body["business_date"] = business_date
    body["time_iso"] = to_iso(payload.get("time"))
    body["music"] = music_object(payload.get("music"), payload.get("course"))
    play = payload.get("play")
    body["cleared"] = (None if not play or play.get("crown") is None
                       else play["crown"] >= 2)
    return envelope(T_RESULT, body, ts)


def day_rolled(previous_date, current_date, ts=None):
    return envelope(T_DAY_ROLLED, {
        "previous_date": previous_date,
        "current_date": current_date,
    }, ts)


# ------------------------------------------------------------------ 応答

def history_response(request_id, uid, course, entries, ts=None):
    return envelope(T_HISTORY_RES, {
        "request_id": request_id,
        "uid": uid,
        "course": course,
        "entries": list(entries),
    }, ts)


def recent_response(request_id, entries, ts=None):
    return envelope(T_RECENT_RES, {
        "request_id": request_id,
        "entries": list(entries),
    }, ts)


def day_response(request_id, business_date, summary, results, plays,
                 stars, notes_by_date, score_gain, ts=None):
    """1 日ぶんの集計。本日の成果・1 日の統計・打鍵数の棒グラフが共用する。

    **サーバから押し出さない。** クライアントが `result.recorded` を見て
    投げ直す。サーバに日次の状態を持たせないため。
    """
    return envelope(T_DAY_RES, {
        "request_id": request_id,
        "business_date": business_date,
        "summary": summary,
        "results": list(results),
        "plays": list(plays),
        "stars": list(stars),
        "notes_by_date": list(notes_by_date),
        "score_gain": score_gain,
    }, ts)


def bests_response(request_id, total, offset, limit, entries, ts=None, *, score_type=None):
    """自己ベスト一覧の 1 ページ。`total` は絞り込んだあとの件数。`score_type` は一覧のスコアの種類。"""
    return envelope(T_BESTS_RES, {
        "request_id": request_id,
        "total": total,
        "offset": offset,
        "limit": limit,
        "entries": list(entries),
        "score_type": score_type,
    }, ts)


def tweet_response(request_id, text, start, end, count, ts=None):
    """start から end までの成果のツイート文。プレイが無ければ `text` は None。**投稿はしない。**"""
    return envelope(T_TWEET_RES, {
        "request_id": request_id,
        "text": text,
        "from": start,
        "to": end,
        "count": count,
    }, ts)


def error(code, message, request_id=None, ts=None):
    return envelope(T_ERROR, {
        "request_id": request_id,
        "code": code,
        "message": message,
    }, ts)


def answer(text, handler, log=None):
    """届いた 1 通（生の文字列）に対する返事の列。

    JSON に開いて `handler(msg) -> list[dict]` へ渡し、仕様違反
    （`ProtocolError`）と思いがけない失敗をエラー応答に直す。
    **1 通の失敗で接続は切らない**（サーバはここが返すものをそのまま送る）。
    サーバ（`infra/server.py`）はメッセージの仕様を知らないので、
    この変換はこちらの仕事。
    """
    try:
        msg = json.loads(text)
    except (TypeError, ValueError):
        return [error(E_INVALID, "JSON として読めません")]
    try:
        return handler(msg)
    except ProtocolError as e:
        return [error(e.code, e.message, e.request_id)]
    except Exception as e:  # noqa: BLE001 - 1 通の失敗で接続を切らない
        if log:
            log(f"要求の処理に失敗しました: {e}")
        return [error(E_INTERNAL, str(e))]


# ------------------------------------------------------------------ 要求の検証

def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _limit(payload, request_id):
    limit = payload.get("limit", LIMIT_DEFAULT)
    if limit is None:
        return LIMIT_DEFAULT
    if not _is_int(limit):
        raise ProtocolError(E_INVALID, "limit は整数で指定してください", request_id)
    if not 1 <= limit <= LIMIT_MAX:
        raise ProtocolError(E_INVALID, f"limit は 1〜{LIMIT_MAX} の範囲です", request_id)
    return limit


def _before(payload, request_id):
    """`recent.request` の `before`。続きを読むときの、この番号より前。省略なら None（一番新しいものから）。"""
    before = payload.get("before")
    if before is None:
        return None
    if not _is_int(before) or not 1 <= before < 2 ** 63:  # SQLite の整数に入る範囲
        raise ProtocolError(E_INVALID, "before は 1 以上の整数で指定してください", request_id)
    return before


def _date(payload, request_id, key="date"):
    """`day.request` の `date` と、`tweet.request` の `from`・`to`。省略なら None（使う日はサーバが決める）。

    書式だけ見る。**存在しない日を弾かない**のは、記録が無い日を問い合わせて
    空の集計が返るのは正常だから。
    """
    date = payload.get(key)
    if date is None:
        return None
    if not isinstance(date, str):
        raise ProtocolError(E_INVALID, f"{key} は YYYY-MM-DD の文字列です", request_id)
    try:
        datetime.date.fromisoformat(date)
    except ValueError:
        raise ProtocolError(E_INVALID, f"{key} は YYYY-MM-DD の文字列です",
                            request_id) from None
    return date


def _days(payload, request_id):
    """`day.request` の `days`（日別グラフの日数）。"""
    days = payload.get("days")
    if days is None:
        return DAYS_DEFAULT
    if not _is_int(days):
        raise ProtocolError(E_INVALID, "days は整数で指定してください", request_id)
    if not 1 <= days <= DAYS_MAX:
        raise ProtocolError(E_INVALID, f"days は 1〜{DAYS_MAX} の範囲です",
                            request_id)
    return days


def _course(payload, request_id, required):
    course = payload.get("course")
    if course is None:
        if required:
            raise ProtocolError(E_INVALID, "course は整数で指定してください", request_id)
        return None
    if not _is_int(course):
        raise ProtocolError(E_INVALID, "course は整数で指定してください", request_id)
    if not 0 <= course <= COURSE_MAX:
        raise ProtocolError(E_INVALID, f"course は 0〜{COURSE_MAX} です", request_id)
    return course


def _choice(payload, key, allowed, default, request_id):
    """決まった語のどれかを取る。空・省略は既定値。"""
    value = payload.get(key)
    if value is None or value == "":
        return default
    if value not in allowed:
        raise ProtocolError(
            E_INVALID, f"{key} は {' / '.join(map(str, allowed))} のどれかです",
            request_id)
    return value


def _bests_args(payload, request_id):
    """`bests.request` の引数。全部が任意で、既定は★の低い順の先頭。"""
    course = _course(payload, request_id, required=False)
    crown = payload.get("crown")
    if crown is not None:
        if not _is_int(crown) or crown not in CROWN_VALUES:
            raise ProtocolError(E_INVALID, "crown は 0・2・3・4 のどれかです", request_id)

    q = payload.get("q")
    if q is not None and not isinstance(q, str):
        raise ProtocolError(E_INVALID, "q は文字列です", request_id)

    for key in ("offset", "limit"):
        v = payload.get(key)
        if v is not None and not _is_int(v):
            raise ProtocolError(E_INVALID, f"{key} は整数で指定してください",
                                request_id)
    offset = payload.get("offset") or 0
    if offset < 0:
        raise ProtocolError(E_INVALID, "offset は 0 以上です", request_id)
    limit = payload.get("limit")
    if limit is None:
        limit = bests.LIMIT_DEFAULT
    elif not 1 <= limit <= bests.LIMIT_MAX:
        raise ProtocolError(E_INVALID,
                            f"limit は 1〜{bests.LIMIT_MAX} の範囲です",
                            request_id)

    return {
        "q": q,
        "course": course,
        "crown": crown,
        "played": _choice(payload, "played", bests.PLAYED,
                          bests.PLAYED_ALL, request_id),
        "sort": _choice(payload, "sort", tuple(bests.SORTS), bests.SORT_DEFAULT,
                        request_id),
        "order": _choice(payload, "order", ("asc", "desc"), None, request_id),
        "offset": offset,
        "limit": limit,
        # 省けば、最後に遊んだほう
        "score_type": _choice(payload, "score_type", SCORE_TYPES, None, request_id),
    }


def parse_request(msg):
    """クライアントからの 1 通を検証して (種別, request_id, 引数) に開く。

    仕様を満たさないときは `ProtocolError` を送出する。
    """
    if not isinstance(msg, dict):
        raise ProtocolError(E_INVALID, "JSON オブジェクトではありません")
    type_name = msg.get("type")
    payload = msg.get("payload") or {}
    if not isinstance(payload, dict):
        raise ProtocolError(E_INVALID, "payload はオブジェクトです")
    request_id = payload.get("request_id")
    if type_name not in REQUEST_TYPES:
        raise ProtocolError(E_INVALID, f"未知の要求です: {type_name!r}", request_id)

    if type_name == T_RECENT_REQ:
        return type_name, request_id, {
            "limit": _limit(payload, request_id),
            "before": _before(payload, request_id),
        }

    if type_name == T_DAY_REQ:
        return type_name, request_id, {
            "date": _date(payload, request_id),
            "days": _days(payload, request_id),
        }

    if type_name == T_BESTS_REQ:
        return type_name, request_id, _bests_args(payload, request_id)

    if type_name == T_TWEET_REQ:
        return type_name, request_id, {
            "start": _date(payload, request_id, "from"),
            "end": _date(payload, request_id, "to"),
        }

    # history.request
    uid = payload.get("uid")
    if not _is_int(uid):
        raise ProtocolError(E_INVALID, "uid は整数で指定してください", request_id)
    course = _course(payload, request_id, required=True)
    return type_name, request_id, {
        "uid": uid, "course": course, "limit": _limit(payload, request_id),
    }
