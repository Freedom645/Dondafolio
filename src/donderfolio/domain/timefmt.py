"""時刻の書式。`result.json` の "YYYY-MM-DD HH:MM:SS" と ISO 8601 のあいだ。

ファイル側の書式は互換契約（`docs/file-output.md`）なので変えられない。
配信側では JavaScript の `new Date()` が確実に解釈できる形にして送る。
"""
from __future__ import annotations

import datetime


def now_iso(when=None):
    """ローカル時刻を ISO 8601 (+offset) で返す。"""
    if when is None:
        when = datetime.datetime.now()
    if when.tzinfo is None:
        when = when.astimezone()
    return when.isoformat(timespec="milliseconds")


def to_iso(text):
    """`result.json` の "YYYY-MM-DD HH:MM:SS" を ISO 8601 + offset に直す。"""
    if not text:
        return now_iso()
    try:
        dt = datetime.datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return str(text)
    return now_iso(dt)


def parse_local(text):
    """"YYYY-MM-DD HH:MM:SS" を datetime に。読めなければ None。"""
    try:
        return datetime.datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
