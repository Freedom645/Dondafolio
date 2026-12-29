"""打鍵数の集計とプレイ日の境界。

判定数（良 / 可 / 不可 / 連打）の「増えていく数列」を合成して、積み方が
正しいかを見る。
"""
from __future__ import annotations

import datetime
import unittest

from donderfolio.domain import keycount


def j(good=0, ok=0, bad=0, renda=0, **extra):
    d = {"good": good, "ok": ok, "bad": bad, "renda": renda}
    d.update(extra)
    return d


class BusinessDate(unittest.TestCase):
    """切替は AM 6:00。深夜プレイは前日に属する。"""

    def test_after_six_is_the_same_day(self):
        self.assertEqual(keycount.business_date(datetime.datetime(2026, 12, 4, 6, 0)),
                         "2026-12-04")

    def test_just_before_six_is_the_previous_day(self):
        self.assertEqual(
            keycount.business_date(datetime.datetime(2026, 12, 4, 5, 59, 59)), "2026-12-03")

    def test_month_boundary(self):
        self.assertEqual(keycount.business_date(datetime.datetime(2026, 12, 1, 3, 0)),
                         "2026-11-30")


class Counts(unittest.TestCase):

    def test_total_includes_renda(self):
        self.assertEqual(keycount.from_judge(j(10, 2, 1, 30))["total"], 43)

    def test_extra_keys_are_dropped(self):
        """スコアやコンボが混ざっていても、判定数だけを数える。"""
        c = keycount.from_judge(j(1, 0, 0, 0, score=1000, combo=1, max_combo=1))
        self.assertEqual(set(c), {"good", "ok", "bad", "renda", "total"})

    def test_none_and_junk_count_as_zero(self):
        self.assertEqual(keycount.from_judge(None)["total"], 0)
        self.assertEqual(keycount.from_judge({"good": "x", "ok": None})["total"], 0)


class Accumulation(unittest.TestCase):

    def setUp(self):
        self.c = keycount.KeyCounter(now=datetime.datetime(2026, 12, 4, 20, 0))

    def test_the_first_sample_only_sets_the_baseline(self):
        self.c.start_play()
        self.assertFalse(self.c.feed(j(177, 106, 15, 6)))
        self.assertEqual(self.c.current["total"], 0)

    def test_counts_the_increase(self):
        self.c.start_play()
        self.c.feed(j())
        self.c.feed(j(3, 1, 0, 0))
        self.c.feed(j(10, 2, 1, 20))
        self.assertEqual(self.c.current, {"good": 10, "ok": 2, "bad": 1, "renda": 20,
                                          "total": 33})

    def test_a_drop_means_the_play_was_restarted(self):
        self.c.start_play()
        self.c.feed(j(177, 106, 15, 6))
        self.c.feed(j())
        self.c.feed(j(5))
        self.assertEqual(self.c.current["total"], 5)

    def test_unchanged_sample_reports_no_change(self):
        self.c.start_play()
        self.c.feed(j())
        self.assertTrue(self.c.feed(j(1)))
        self.assertFalse(self.c.feed(j(1)))

    def test_daily_is_confirmed_plus_current(self):
        self.c.set_confirmed(j(1000, 200, 30, 4))
        self.c.start_play()
        self.c.feed(j())
        self.c.feed(j(7))
        self.assertEqual(self.c.daily["good"], 1007)
        self.assertEqual(self.c.daily["total"], 1234 + 7)

    def test_finish_play_takes_the_result_once(self):
        self.c.start_play()
        self.c.feed(j())
        self.c.feed(j(170, 100, 15, 6))
        # リザルトの確定値のほうを採る（最後の刻みを取りこぼしていても合う）
        self.c.finish_play(j(177, 106, 15, 6))
        self.assertEqual(self.c.current["total"], 0)
        self.assertEqual(self.c.daily["total"], 304)

    def test_a_stale_sample_after_the_result_does_not_add_again(self):
        """リザルトの後に同じ値が来ても増えない。"""
        self.c.start_play()
        self.c.feed(j())
        self.c.feed(j(100))
        self.c.finish_play(j(100))
        self.assertFalse(self.c.feed(j(100)))
        self.assertFalse(self.c.feed(j(100)))
        self.assertEqual(self.c.daily["total"], 100)


class DayRoll(unittest.TestCase):

    def test_roll_clears_the_counters(self):
        c = keycount.KeyCounter(now=datetime.datetime(2026, 12, 4, 20, 0))
        c.set_confirmed(j(1000))
        self.assertEqual(c.roll(datetime.datetime(2026, 12, 5, 6, 0)),
                         ("2026-12-04", "2026-12-05"))
        self.assertEqual(c.daily["total"], 0)

    def test_no_roll_within_the_same_business_day(self):
        c = keycount.KeyCounter(now=datetime.datetime(2026, 12, 4, 23, 0))
        self.assertIsNone(c.roll(datetime.datetime(2026, 12, 5, 5, 0)))
        self.assertEqual(c.date, "2026-12-04")


if __name__ == "__main__":
    unittest.main()
