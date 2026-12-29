"""自己ベスト一覧の組み立てと絞り込み（`domain/bests.py`）。"""
from __future__ import annotations

import unittest

from donderfolio.domain import bests
from donderfolio.domain.records import CROWN_CLEAR, CROWN_FAILED, CROWN_FULL_COMBO, Best, Music

HARD, ONI, URA = 2, 3, 4

MUSICS = [
    Music(1, "aaa", "Alpha", "副題A", 0, (2, 4, 6, 8, 0)),
    Music(2, "bbb", "Beta", "", 1, (3, 5, 7, 9, 10)),
    Music(3, "ccc", "", "", 0, (1, 1, 1, 1, 0)),       # 名前の無い枠
]
RECORDS = {
    (1, ONI): Best(1, ONI, score=950000, crown=CROWN_FULL_COMBO, play_count=4),
    (2, HARD): Best(2, HARD, score=800000, crown=CROWN_CLEAR, play_count=2),
    (2, ONI): Best(2, ONI, score=500000, crown=CROWN_FAILED, play_count=1),
    # 0 点で 0 回なら、まだ遊んでいない
    (1, HARD): Best(1, HARD, score=0, crown=-1, play_count=0),
}


def rows():
    return bests.build(MUSICS, RECORDS)


class Build(unittest.TestCase):

    def test_charts_come_from_the_music_table_not_the_records(self):
        r = rows()
        # Alpha 4 譜面（裏なし）+ Beta 5 譜面。名前の無い枠は落ちる
        self.assertEqual(len(r), 9)
        self.assertNotIn(3, {e["uid"] for e in r})

    def test_an_unplayed_chart_has_no_score(self):
        e = next(e for e in rows() if e["uid"] == 1 and e["course"] == HARD)
        self.assertFalse(e["played"])
        self.assertIsNone(e["score"])
        self.assertIsNone(e["crown"])
        self.assertEqual(e["play_count"], 0)

    def test_a_record_is_laid_over_the_chart(self):
        e = next(e for e in rows() if e["uid"] == 1 and e["course"] == ONI)
        self.assertTrue(e["played"])
        self.assertEqual(e["score"], 950000)
        self.assertEqual(e["crown_name"], "フルコンボ")
        self.assertEqual(e["star"], 8)
        self.assertEqual(e["course_name"], "おに")

    def test_unknown_values_stay_unknown(self):
        records = {(1, ONI): Best(1, ONI, play_count=1), (1, HARD): Best(1, HARD, score=1), (2, ONI): Best(2, ONI)}
        entries = {(e["uid"], e["course"]): e for e in bests.build(MUSICS, records)}
        self.assertEqual([entries[1, ONI][k] for k in ("played", "score", "good", "crown", "crown_name")],
                         [True, None, None, None, None])
        self.assertEqual([entries[k]["played"] for k in ((1, HARD), (2, ONI))], [True, False])
        for sort in bests.SORTS:
            self.assertEqual(bests.select(entries.values(), sort=sort)[0], 9)

    def test_a_played_chart_without_a_known_star_is_kept(self):
        musics = [Music(1, "", "Alpha")]
        [e] = bests.build(musics, {(1, ONI): Best(1, ONI, score=1, play_count=1), (1, HARD): Best(1, HARD)})
        self.assertEqual((e["course"], e["star"]), (ONI, None))

    def test_ura_only_when_charted(self):
        r = rows()
        self.assertFalse(any(e["uid"] == 1 and e["course"] == URA for e in r))
        self.assertTrue(any(e["uid"] == 2 and e["course"] == URA for e in r))


class Select(unittest.TestCase):

    def test_the_default_is_star_ascending(self):
        _, page = bests.select(rows())
        stars = [e["star"] for e in page]
        self.assertEqual(stars, sorted(stars))

    def test_score_desc_puts_the_best_first_and_unplayed_last(self):
        _, page = bests.select(rows(), sort="score")
        self.assertEqual(page[0]["score"], 950000)
        self.assertIsNone(page[-1]["score"])

    def test_score_asc_also_puts_unplayed_last(self):
        _, page = bests.select(rows(), sort="score", order="asc")
        self.assertEqual(page[0]["score"], 500000)
        self.assertIsNone(page[-1]["score"])

    def test_search_looks_at_title_and_subtitle(self):
        self.assertEqual(bests.select(rows(), q="beta")[0], 5)
        self.assertEqual(bests.select(rows(), q="副題")[0], 4)

    def test_filter_by_course(self):
        total, page = bests.select(rows(), course=ONI)
        self.assertEqual(total, 2)
        self.assertTrue(all(e["course"] == ONI for e in page))

    def test_filter_by_crown(self):
        total, page = bests.select(rows(), crown=CROWN_FAILED)
        self.assertEqual(total, 1)
        self.assertEqual(page[0]["score"], 500000)

    def test_filter_by_played(self):
        self.assertEqual(bests.select(rows(), played="played")[0], 3)
        self.assertEqual(bests.select(rows(), played="unplayed")[0], 6)

    def test_paging(self):
        total, page = bests.select(rows(), offset=4, limit=3)
        self.assertEqual((total, len(page)), (9, 3))
        self.assertEqual(bests.select(rows(), offset=100)[1], [])

    def test_the_limit_is_clamped_and_an_unknown_sort_falls_back(self):
        _, page = bests.select(rows(), limit=10_000, sort="nope")
        self.assertEqual(len(page), 9)


if __name__ == "__main__":
    unittest.main()
