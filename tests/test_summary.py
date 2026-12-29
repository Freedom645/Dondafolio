"""1 日ぶんの集計（`domain/summary.py`）。"""
from __future__ import annotations

import unittest

from donderfolio.domain import summary


def result(score=900000, crown=2, star=8, new_best=False, new_crown=False,
           before=None, after=None, course=3):
    crown_names = {0: "未クリア", 2: "クリア", 3: "フルコンボ", 4: "ドンダフル"}
    return {
        "id": 1, "score": score, "crown": crown,
        "crown_name": crown_names.get(crown) if crown is not None else None,
        "cleared": None if crown is None else crown >= 2,
        "course": course, "course_name": "おに",
        "music": {"uid": 1, "title": "曲", "star": star, "course": course},
        "new_best": new_best, "new_crown": new_crown,
        "best_before": None if before is None else {"score": before},
        "best_after": None if after is None else {"score": after},
    }


def session(good=0, ok=0, bad=0, renda=0, duration=None):
    return {"judge": {"good": good, "ok": ok, "bad": bad, "renda": renda},
            "duration_sec": duration}


class DateRange(unittest.TestCase):

    def test_it_ends_at_the_given_day_and_runs_oldest_first(self):
        self.assertEqual(summary.date_range("2026-12-04", 3),
                         ["2026-12-02", "2026-12-03", "2026-12-04"])

    def test_it_is_clamped(self):
        self.assertEqual(len(summary.date_range("2026-12-04", 1000)), summary.DAYS_MAX)
        self.assertEqual(len(summary.date_range("2026-12-04", 0)), 1)

    def test_a_broken_date_is_passed_through(self):
        self.assertEqual(summary.date_range("nope", 3), ["nope"])


class NotesSeries(unittest.TestCase):

    def test_days_without_plays_are_filled_with_zero(self):
        series = summary.notes_series(
            {"2026-12-04": {"plays": 2, "judge": {"good": 5, "renda": 5}}}, "2026-12-04", 2)
        self.assertEqual([d["business_date"] for d in series], ["2026-12-03", "2026-12-04"])
        self.assertEqual(series[0]["judge"]["total"], 0)
        self.assertEqual(series[1]["judge"]["total"], 10)
        self.assertEqual(series[1]["plays"], 2)


class DaySummary(unittest.TestCase):

    def test_plays_come_from_sessions_and_results_from_results(self):
        s = summary.day_summary([result()], [session(), session()])
        self.assertEqual((s["plays"], s["results"]), (2, 1))

    def test_notes_are_summed_from_sessions(self):
        s = summary.day_summary([], [session(10, 2, 1, 5), session(1, 0, 0, 0)])
        self.assertEqual(s["notes"]["total"], 19)
        self.assertEqual(s["notes"]["renda"], 5)

    def test_scores(self):
        s = summary.day_summary([result(score=900000), result(score=800000)], [])
        self.assertEqual(s["average_score"], 850000)
        self.assertEqual(s["best_score"], 900000)

    def test_clear_and_fail_are_counted_from_this_play(self):
        s = summary.day_summary([result(crown=2), result(crown=0), result(crown=None)], [])
        self.assertEqual((s["cleared"], s["failed"]), (1, 1))

    def test_crowns_are_tallied(self):
        s = summary.day_summary([result(crown=3), result(crown=3), result(crown=4)], [])
        self.assertEqual(s["crowns"], {"フルコンボ": 2, "ドンダフル": 1})

    def test_updates_are_counted(self):
        s = summary.day_summary([result(new_best=True), result(new_crown=True),
                                 result(new_best=True, new_crown=True)], [])
        self.assertEqual((s["new_bests"], s["new_crowns"]), (2, 2))

    def test_an_empty_day(self):
        s = summary.day_summary([], [])
        self.assertEqual(s["plays"], 0)
        self.assertIsNone(s["average_score"])
        self.assertIsNone(s["playtime_sec"])


class Stars(unittest.TestCase):

    def test_it_groups_by_star_lowest_first_and_unknown_last(self):
        rows = summary.star_breakdown([result(star=9), result(star=None), result(star=5),
                                       result(star=9, crown=0)])
        self.assertEqual([r["star"] for r in rows], [5, 9, None])
        nine = rows[1]
        self.assertEqual((nine["plays"], nine["cleared"]), (2, 1))
        self.assertEqual(nine["crowns"], {"クリア": 1, "未クリア": 1})


class ScoreGain(unittest.TestCase):

    def test_it_totals_the_gain_over_the_previous_best(self):
        g = summary.score_gain([result(new_best=True, before=800000, after=850000),
                                result(new_best=True, before=900000, after=901000),
                                result(new_best=False, before=1, after=1)])
        self.assertEqual(g["total"], 51000)
        self.assertEqual(len(g["entries"]), 2)

    def test_a_first_play_has_no_gain_to_show(self):
        g = summary.score_gain([result(new_best=True, before=None, after=700000)])
        self.assertEqual(g["total"], 0)
        self.assertIsNone(g["entries"][0]["gain"])

    def test_updated_only(self):
        rows = [result(), result(new_crown=True), result(new_best=True)]
        self.assertEqual(len(summary.updated_only(rows)), 2)


if __name__ == "__main__":
    unittest.main()
