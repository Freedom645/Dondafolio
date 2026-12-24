"""1 日ぶんの集計。

本日の成果・1 日の統計・打鍵数の棒グラフは、どれも「その日のリザルト一覧」と
「その日のセッション一覧」から出る。同じ集計をページごとに書かないために、ここで 1 度だけ作る。
入力は `adapters/store.py` が返すリザルトとセッションの dict。

- **プレイ数と打鍵数はセッションから数える。** リザルトに至らなかったプレイも 1 回とする
- 王冠と「クリア」は**そのプレイの値**を見る。自己ベストの王冠ではない
- 王冠が読めなかったプレイは、クリアにも失敗にも数えない
"""
from __future__ import annotations

import datetime

from . import keycount

# 日別グラフに出せる日数の上限。1 日 1 行なので 3 か月ぶんまで
DAYS_MAX = 90
DAYS_DEFAULT = 7


def date_range(date, days):
    """`date` で終わる連続した日付を**古い順**に返す。

    プレイが 1 度も無かった日も含める。抜けたまま並べると、
    グラフの横軸が日付として読めなくなるため。
    """
    days = max(1, min(int(days), DAYS_MAX))
    try:
        end = datetime.date.fromisoformat(date)
    except (TypeError, ValueError):
        return [date]
    return [(end - datetime.timedelta(days=n)).isoformat()
            for n in range(days - 1, -1, -1)]


def notes_series(by_date, date, days=DAYS_DEFAULT):
    """日別の打鍵数。`by_date` は `store.judge_by_date()` の戻り。

    在る日だけの dict を、連続した日付の並びに埋め直す。
    """
    out = []
    for d in date_range(date, days):
        row = by_date.get(d) or {}
        out.append({
            "business_date": d,
            "plays": int(row.get("plays") or 0),
            "judge": keycount.from_judge(row.get("judge") or {}),
        })
    return out


def _tally(counter, name):
    if not name:
        return
    counter[name] = counter.get(name, 0) + 1


def _average(values):
    return round(sum(values) / len(values)) if values else None


def _judge_total(sessions):
    total = keycount.zero()
    for s in sessions:
        total = keycount.add(total, s.get("judge") or {})
    return total


def day_summary(results, sessions):
    """その日 1 日の総括。

    `results` はリザルトの一覧、`sessions` はセッションの一覧
    （中断したプレイも含む）。
    """
    results = list(results or [])
    sessions = list(sessions or [])
    scores = [r["score"] for r in results if r.get("score") is not None]
    crowns, courses = {}, {}
    for r in results:
        _tally(crowns, r.get("crown_name"))
        _tally(courses, r.get("course_name"))
    playtime = [s["duration_sec"] for s in sessions
                if s.get("duration_sec") is not None]
    return {
        # プレイ数はセッション、リザルト数は result。**別々に出す。**
        # 配信支援を切っていた時間のプレイはセッションが無いので食い違う
        "plays": len(sessions),
        "results": len(results),
        "notes": _judge_total(sessions),
        "playtime_sec": round(sum(playtime), 1) if playtime else None,
        "cleared": sum(1 for r in results if r.get("cleared") is True),
        "failed": sum(1 for r in results if r.get("cleared") is False),
        "average_score": _average(scores),
        "best_score": max(scores) if scores else None,
        "new_bests": sum(1 for r in results if r.get("new_best")),
        "new_crowns": sum(1 for r in results if r.get("new_crown")),
        "crowns": crowns,
        "courses": courses,
    }


def _star_of(entry):
    return ((entry.get("music") or {}) or {}).get("star") or None


def star_breakdown(results):
    """★（難易度の星）別の内訳。**★の低い順**、★が分からないぶんは末尾。

    ★だけで束ねる（おにの★8 とむずかしいの★8 は同じ帯に入る）。
    """
    buckets = {}
    for r in results or []:
        star = _star_of(r)
        b = buckets.setdefault(star, {"star": star, "plays": 0, "cleared": 0,
                                      "scores": [], "crowns": {}})
        b["plays"] += 1
        if r.get("cleared") is True:
            b["cleared"] += 1
        if r.get("score") is not None:
            b["scores"].append(r["score"])
        _tally(b["crowns"], r.get("crown_name"))

    out = []
    # None（★が分からないプレイ）は比較できないので末尾へ回す
    for star in sorted(buckets, key=lambda v: (v is None, v or 0)):
        b = buckets[star]
        b["average_score"] = _average(b.pop("scores"))
        out.append(b)
    return out


def updated_only(results):
    """自己ベストか王冠を更新したリザルトだけ（`/today/?filter=updated`）。"""
    return [r for r in results or []
            if r.get("new_best") or r.get("new_crown")]


def score_gain(results):
    """自己ベストを更新したぶんの「伸びた点数」の合計と内訳。

    伸び幅は**自己ベストの前後**（`best_before` → `best_after`）で出す。
    今回のプレイの点数が読めなかった行でも、自己ベスト側の差は分かるため。
    初めて遊んだ譜面は前が無いので `gain` を None にする（合計にも入れない）。
    """
    rows, total = [], 0
    for r in results or []:
        if not r.get("new_best"):
            continue
        # `result.json` と同じく自己ベストは dict（`{"score": ..}` を含む）
        prev = (r.get("best_before") or {}).get("score")
        after = (r.get("best_after") or {}).get("score")
        gain = None if (prev is None or after is None) else after - prev
        if gain:
            total += gain
        rows.append({"id": r.get("id"), "music": r.get("music"),
                     "score": after, "best_before": prev, "gain": gain})
    return {"total": total, "entries": rows}
