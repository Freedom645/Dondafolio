"""打鍵数（判定数）の集計と、プレイ日の境界。

判定は **良 / 可 / 不可** と **連打数** の 4 つ。`total` はその合計で、不可には叩かなかった
音符も入るので、厳密な「叩いた回数」ではない。

集計単位は **プレイ日**。切替は **AM 6:00** で、深夜 2 時は前日扱い。

    表示値 = 保存済みの当日のセッションの合計 + いま演奏中の途中経過

足し込み続ける方式にしないのは、ツールを再起動しても値が戻らないようにするため。
"""
from __future__ import annotations

import datetime

BUSINESS_DAY_HOUR = 6

KEYS = ("good", "ok", "bad", "renda")


def zero():
    return {"good": 0, "ok": 0, "bad": 0, "renda": 0, "total": 0}


def _counts(good=0, ok=0, bad=0, renda=0):
    return {"good": good, "ok": ok, "bad": bad, "renda": renda,
            "total": good + ok + bad + renda}


def from_judge(judge):
    """`{"good": .., "ok": .., ...}` を total 付きに整える。余計なキーは落とす。"""
    judge = judge or {}
    return _counts(*(_int(judge.get(k)) for k in KEYS))


def _int(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def add(a, b):
    return _counts(*(_int((a or {}).get(k)) + _int((b or {}).get(k)) for k in KEYS))


def business_date(when=None, hour=BUSINESS_DAY_HOUR):
    """その時刻が属するプレイ日を "YYYY-MM-DD" で返す。

    AM 6:00 より前は前日に属する。
    """
    when = when or datetime.datetime.now()
    if when.hour < hour:
        when = when - datetime.timedelta(days=1)
    return when.strftime("%Y-%m-%d")


class KeyCounter:
    """判定数の集計。使い方（この順で呼ぶ）:

        set_confirmed(counts, date)  起動時／日付切替時に保存済みの当日分を入れる
        start_play()                 プレイ中に入った
        feed(judge)                  演奏中に分かった判定数を食わせる
        finish_play(judge)           リザルトが確定した（または中断で畳んだ）
        roll(now)                    プレイ日が変わったか調べる
    """

    def __init__(self, hour=BUSINESS_DAY_HOUR, now=None):
        self.hour = hour
        self.date = business_date(now, hour)
        self.confirmed = zero()
        self.current = zero()
        self._prev = None

    # -------------------------------------------------------------- 累計

    @property
    def daily(self):
        return add(self.confirmed, self.current)

    def set_confirmed(self, counts, date=None):
        """SQLite から引いた当日の確定分を入れ直す。"""
        self.confirmed = from_judge(counts) if counts else zero()
        if date:
            self.date = date

    # -------------------------------------------------------------- プレイ

    def start_play(self):
        """プレイ中に入った。

        **最初の 1 サンプルは基準を取るだけに使い、加算には使わない。**
        前のプレイの値を引きずって数えないため。
        取りこぼすのは最初の 1 回ぶんだけで、確定値はリザルトのもので入れ直す。
        """
        self.current = zero()
        self._prev = None

    def feed(self, judge):
        """判定数のサンプルを食わせる。変化したら True。

        値は「そのプレイの累計」なので、増えた分だけを積む。
        減った（＝やり直しなどで 0 に戻った）ときは、
        そのサンプル自体を今回のプレイの累計として採る。
        """
        sample = from_judge(judge)
        prev, self._prev = self._prev, sample
        if prev is None:
            return False
        if any(sample[k] < prev[k] for k in KEYS):
            new = sample
        else:
            new = add(self.current, {k: sample[k] - prev[k] for k in KEYS})
        if new == self.current:
            return False
        self.current = new
        return True

    def finish_play(self, judge=None):
        """プレイが終わった。確定分に繰り入れ、現在のプレイ分を空にする。

        `judge` はリザルトの確定値。無ければ途中経過（`current`）を採る。
        二重計上を避けるため、**SQLite に入れたのと同じ 1 件だけ**を渡すこと。
        """
        self.confirmed = add(self.confirmed,
                             from_judge(judge) if judge else self.current)
        self.current = zero()
        self._prev = None

    # -------------------------------------------------------------- 日付

    def roll(self, now=None):
        """プレイ日が変わっていたら (前の日付, 新しい日付) を返す。"""
        today = business_date(now, self.hour)
        if today == self.date:
            return None
        previous, self.date = self.date, today
        self.confirmed = zero()
        self.current = zero()
        self._prev = None
        return previous, today
