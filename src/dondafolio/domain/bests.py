"""自己ベスト一覧の組み立てと絞り込み。スマホ向けの `/scores/`（`bests.request`）が使う。

土台は**曲の一覧**（`records.Music`）で、自己ベスト（`records.Best`）を後から重ねる。
逆にすると、まだ遊んでいない譜面が消えてしまう。★が 0 の難易度は、譜面が無いか★が分からないので、
遊んでいなければ出さない。
譜面の識別子は `uid`（このツールが曲に振る番号）と `course`（0-4）の組。
自己ベストはスコアの種類（通常 / 真打）ごとに別なので、どちらか 1 つの種類だけを受け取る。
"""
from __future__ import annotations

from .records import COURSES, course_name, crown_name
from .song_match import search_titles

# 1 回に返す件数。**スマホから見る前提なので刻む。**
LIMIT_MAX = 200
LIMIT_DEFAULT = 50

# 並べ替えの軸と、それぞれの既定の向き。
# ★と曲名は小さい順、スコアや王冠は強い順のほうが見たいものが先に来る。
SORTS = {
    "star": "asc",
    "score": "desc",
    "title": "asc",
    "crown": "desc",
    "play_count": "desc",
}
SORT_DEFAULT = "star"

# 「遊んだものだけ」「まだのものだけ」を切り替える
PLAYED_ALL = "all"
PLAYED_YES = "played"
PLAYED_NO = "unplayed"
PLAYED = (PLAYED_ALL, PLAYED_YES, PLAYED_NO)


def chart(music, course, best=None):
    """譜面 1 つぶんの dict。`best` が無い（または遊んでいない）なら「記録なし」。

    キー名は WebSocket の共通形（`protocol.music_object`）に合わせ、
    自己ベストのぶんを足す。
    """
    played = best is not None and best.played
    return {
        "uid": music.uid,
        "id": music.id,
        "title": music.title,
        "subtitle": music.subtitle,
        "genre": music.genre,
        "course": course,
        "course_name": course_name(course),
        "star": music.star(course) or None,
        # ここから下は自己ベスト。遊んでいなければ None / 0。遊んでいても、分からない値は None
        "score": best.score if played else None,
        "good": best.good if played else None,
        "ok": best.ok if played else None,
        "bad": best.bad if played else None,
        "combo": best.combo if played else None,
        "renda": best.renda if played else None,
        "crown": best.crown if played else None,
        "crown_name": crown_name(best.crown) if played else None,
        "play_count": best.play_count if played else 0,
        "played": played,
    }


def build(musics, records):
    """曲の一覧と自己ベストから全譜面の一覧を作る。

    `musics` は `Music` の列、`records` は `{(uid, course): Best}`。
    **土台は曲の一覧。** 自己ベストには遊んだ譜面しか無いので、
    そちらを土台にするとまだ遊んでいない譜面が落ちる。
    """
    records = records or {}
    out = []
    for m in musics or []:
        if not m.title:
            continue        # 名前の無い枠（読めなかった曲）は並べても意味がない
        for c in COURSES:
            best = records.get((m.uid, c))
            if m.has_course(c) or (best is not None and best.played):
                out.append(chart(m, c, best))
    return out


def _arrange(rows, sort, order):
    """並べ替える。**安定ソートを 3 回重ねる**（Python の sort は安定）。

    1 回で済ませようとすると「値の向きは降順、ただし未記録は向きに関係なく
    末尾」が書けない（`reverse=` はタプル全体に効いてしまう）。

    1. 同点の決め方（曲名 → 難易度）を先に敷く。並びが毎回変わらないように
    2. 目的の軸で並べる
    3. **値の無い譜面（まだ遊んでいないか、分からない）を末尾へ回す。** 向きによらず後ろに置きたい
    """
    def value(e):
        v = e.get(sort)
        if sort == "title":
            return v or ""
        return v or 0

    rows.sort(key=lambda e: (e.get("title") or "", e.get("course") or 0))
    rows.sort(key=value, reverse=(order == "desc"))
    rows.sort(key=lambda e: e.get(sort) is None)
    return rows


def select(entries, q=None, course=None, crown=None, played=PLAYED_ALL,
           sort=SORT_DEFAULT, order=None, offset=0, limit=LIMIT_DEFAULT):
    """絞り込んで並べ替えて 1 ページぶん切り出す。`(総件数, ページ)` を返す。

    `offset` が総件数を越えていても空のページを返すだけでエラーにしない
    （スマホ側で「もっと見る」を押し切ったときに起きる）。
    `crown` は王冠の値（`records.CROWN_*`）で、**その王冠ちょうど**を残す。
    """
    rows = list(entries or [])
    if q:
        # アプリの曲名の検索と同じく、ひらがなとカタカナなどを区別しない
        found = set(search_titles(q, {e[key] for e in rows for key in ("title", "subtitle") if e.get(key)}))
        rows = [e for e in rows if e.get("title") in found or e.get("subtitle") in found]
    if course is not None:
        rows = [e for e in rows if e.get("course") == course]
    if crown is not None:
        rows = [e for e in rows if e.get("played") and e.get("crown") == crown]
    if played == PLAYED_YES:
        rows = [e for e in rows if e.get("played")]
    elif played == PLAYED_NO:
        rows = [e for e in rows if not e.get("played")]

    sort = sort if sort in SORTS else SORT_DEFAULT
    _arrange(rows, sort, order or SORTS[sort])

    offset = max(0, int(offset))
    limit = max(1, min(int(limit), LIMIT_MAX))
    return len(rows), rows[offset:offset + limit]
