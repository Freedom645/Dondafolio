"""SQLite の記録と、セッション・履歴の問い合わせ。"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from unittest import mock

from donderfolio.adapters.store import OLD_BEST, STATUS_ABANDONED, Store
from donderfolio.domain.records import UID_UNASSIGNED, Best, Music


def payload(stamp="20261204-204604", time="2026-12-04 20:46:04", uid=28, course=3,
            score=900000, crown=2, play=True):
    return {
        "stamp": stamp, "time": time, "uid": uid, "course": course,
        "course_name": "おに",
        "music": {"uid": uid, "id": "song", "title": "曲名", "subtitle": "", "star": 8},
        "play": ({"uid": uid, "course": course, "score": score, "good": 500, "ok": 50,
                  "bad": 5, "combo": 300, "renda": 40, "crown": crown} if play else None),
    }


def eligible(score_type="通常", **options):
    """自己ベストの対象になる結果。"""
    return {**payload(**options), "score_type": score_type, "support": False, "auto": False}


class Base(unittest.TestCase):

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, "sub", "donderfolio.sqlite3")
        self.store = Store(self.path)
        self.addCleanup(self.store.close)


class Results(Base):

    def test_business_date_follows_the_six_am_cutoff(self):
        p = payload(time="2026-12-05 02:30:00")
        self.store.record(p)
        self.assertEqual(self.store.recent(1)[0]["business_date"], "2026-12-04")

    def test_entry_shape(self):
        self.store.upsert_musics([Music(28, "song", "曲名", "副題", 3, (1, 2, 3, 8, 0))])
        self.store.record(eligible(score=800000))
        self.store.record(eligible(score=900000))
        e = self.store.recent(1)[0]
        self.assertEqual(e["music"]["subtitle"], "副題")
        self.assertEqual(e["music"]["star"], 8)
        self.assertEqual(e["music"]["course_name"], "おに")
        self.assertEqual(e["judge"]["total"], 595)
        self.assertEqual(e["best_before"], {"score": 800000})
        self.assertEqual(e["best_after"], {"score": 900000})
        self.assertEqual((e["new_best"], e["new_crown"], e["first_play"]), (True, False, False))
        self.assertEqual(e["score_delta"], 100000)
        self.assertIs(e["cleared"], True)
        self.assertIn("T", e["time_iso"])

    def test_a_play_that_could_not_be_read_is_kept(self):
        self.store.record(payload(play=False))
        e = self.store.recent(1)[0]
        self.assertIsNone(e["play"])
        self.assertIsNone(e["cleared"])
        self.assertIsNone(e["judge"])

    def test_history_and_day_results(self):
        self.store.record(payload(stamp="a", course=3))
        self.store.record(payload(stamp="b", course=2))
        self.store.record(payload(stamp="c", course=3))
        self.assertEqual([e["stamp"] for e in self.store.history(28, 3)], ["c", "a"])
        self.assertEqual([e["stamp"] for e in self.store.day_results("2026-12-04")],
                         ["a", "b", "c"])

    def test_tables_round_trip(self):
        self.store.upsert_musics([Music(1, "x", "X", "", 2, (1, 2, 3, 4, 5))])
        normal = Best(1, 3, score=10, crown=2, play_count=1, score_type="通常")
        shinuchi = Best(1, 3, score=0, play_count=1, score_type="真打")  # 読めなかった値は None のまま
        self.store.upsert_bests([normal, shinuchi])
        musics, records = self.store.tables("通常")
        self.assertEqual(musics[0].stars, (1, 2, 3, 4, 5))
        self.assertEqual(records, {(1, 3): normal})
        self.assertEqual(self.store.tables("真打")[1], {(1, 3): shinuchi})

    def test_a_title_added_later_fills_earlier_plays(self):
        p = payload(uid=9)
        p["music"]["title"] = None
        self.store.record(p)
        self.store.upsert_musics([Music(9, "x", "後から足した曲")])
        self.assertEqual(self.store.recent(1)[0]["music"]["title"], "後から足した曲")

    def test_an_unreadable_judge_is_not_zero(self):
        p = payload()
        p["play"]["bad"] = None
        self.store.record(p)
        e = self.store.recent(1)[0]
        self.assertIsNone(e["judge"])
        self.assertIsNone(e["play"]["bad"])

    def test_record_updates_the_best_and_keeps_every_play(self):
        self.store.upsert_musics([Music(28, "song", "曲名")])
        play_id = self.store.record(eligible()).play_id
        self.store.record(eligible(score=1))
        self.store.set_shot(play_id, "a.png")
        self.assertEqual([(b["title"], b["score"]) for b in self.store.bests()], [("曲名", 900000)])
        self.assertEqual([p["shot"] for p in self.store.plays()], [None, "a.png"])


class Bests(Base):

    BEST = Best(28, 3, 900000, 500, 50, 5, 300, 40, 2, 1, "通常")

    def judged(self):
        """履歴の自己ベストの列。古い順。"""
        return [tuple(p[k] for k in ("best_before", "best_after", "new_best", "new_crown", "first_play"))
                for p in reversed(self.store.plays())]

    def test_the_judgement_is_returned_and_kept_in_the_history(self):
        first = self.store.record(eligible())
        self.assertEqual((first.play_id, first.update.before, first.update.best), (1, None, self.BEST))
        self.store.record(eligible(score=1, crown=3))
        self.store.record(eligible(score=None, crown=None))
        self.assertEqual(self.judged(), [
            (None, 900000, 1, 1, 1), (900000, 900000, 0, 1, 0), (900000, 900000, None, None, 0)])
        self.assertEqual(self.store.tables("通常")[1], {(28, 3): replace(self.BEST, crown=3, play_count=3)})

    def test_ineligible_results_only_add_history(self):
        self.store.record(eligible())
        cases = [{"uid": None}, {"course": None}, {"score_type": None},
                 {"support": True}, {"support": None}, {"auto": True}, {"auto": None}]
        for case in cases:
            with self.subTest(case=case):
                # 呼び出し側が渡した自己ベストの値は使わない
                given = {"best_after": {"score": 999999}, "new_best": True, "new_crown": True, "first_play": True}
                self.assertIsNone(self.store.record({**eligible(score=950000, crown=4), **given, **case}).update)
                self.assertEqual(self.judged()[-1], (None,) * 5)
                entry = self.store.recent(1)[0]
                self.assertEqual((entry["new_best"], entry["new_crown"], entry["first_play"]), (None,) * 3)
        self.assertEqual(self.store.counts(), (0, 1, 1 + len(cases)))
        self.assertEqual(self.store.tables("通常")[1], {(28, 3): self.BEST})

    def test_score_types_do_not_affect_each_other(self):
        self.store.record(eligible("通常"))
        self.assertTrue(self.store.record(eligible("真打", score=500000, crown=0)).update.first_play)
        self.store.record(eligible("真打", score=600000, crown=0))
        self.assertEqual(self.store.tables("通常")[1], {(28, 3): self.BEST})
        self.assertEqual({(b["score_type"], b["score"], b["crown_name"], b["play_count"]) for b in self.store.bests()},
                         {("通常", 900000, "クリア", 1), ("真打", 600000, "未クリア", 2)})

    def test_neither_is_kept_when_one_fails(self):
        self.store.record(eligible())
        for table in ("best", "play"):
            with self.subTest(table=table):
                self.store.db.execute(f"CREATE TRIGGER fail BEFORE INSERT ON {table}"
                                      " BEGIN SELECT RAISE(ABORT, 'わざと'); END")
                with self.assertRaisesRegex(sqlite3.Error, "わざと"):
                    self.store.record(eligible(score=950000))
                self.store.db.execute("DROP TRIGGER fail")
                self.assertEqual(self.store.counts(), (0, 1, 1))
                self.assertEqual(self.store.tables("通常")[1], {(28, 3): self.BEST})
        self.store.record(eligible(score=950000))  # 失敗のあとも書ける
        self.assertEqual(self.store.counts(), (0, 1, 2))


class OldBests(Base):
    """自己ベストをスコアの種類で分けていなかったころのデータベース。"""

    def setUp(self):
        super().setUp()
        for result in (eligible(score=800000, crown=3), eligible(), eligible("真打", score=1, crown=0),
                       payload(score=990000), {**eligible(score=990000), "auto": True}):
            self.store.record(result)
        self.expected = [self.store.tables(t)[1] for t in ("通常", "真打")]
        self.db = self.store.db
        self.db.executescript("""
            DROP TABLE best;
            CREATE TABLE best (
                uid INTEGER, course INTEGER,
                score INTEGER, good INTEGER, ok INTEGER, bad INTEGER,
                combo INTEGER, renda INTEGER, crown INTEGER, play_count INTEGER,
                updated_at TEXT,
                PRIMARY KEY (uid, course)
            );
            UPDATE play SET best_before=NULL, best_after=NULL, new_best=0, new_crown=0, first_play=0;
        """)

    def rows(self, table):
        return [tuple(row) for row in self.db.execute(f"SELECT * FROM {table}")]

    def names(self):
        return {row[0] for row in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def add_old_row(self):
        self.db.execute("INSERT INTO best VALUES (28, 3, 123, 1, 2, 3, 4, 5, 2, 9, 'むかし')")
        self.db.commit()
        return self.rows("best")

    def test_bests_are_made_from_the_history_once(self):
        old, plays = self.add_old_row(), self.rows("play")
        self.assertEqual(self.expected[0][28, 3], replace(Bests.BEST, crown=3, play_count=2))
        for _ in range(2):
            store = Store(self.path)
            self.assertEqual([store.tables(t)[1] for t in ("通常", "真打")], self.expected)
            store.close()
        self.assertEqual(self.rows(OLD_BEST), old)
        self.assertEqual(self.rows("play"), plays)

    def test_an_empty_old_table_is_not_kept(self):
        Store(self.path).close()
        self.assertNotIn(OLD_BEST, self.names())
        self.assertEqual(len(self.rows("best")), 2)

    def test_the_old_shape_stays_when_rebuilding_fails(self):
        old = self.add_old_row()
        with (mock.patch.object(Store, "_put_bests", side_effect=sqlite3.OperationalError("わざと")),
              self.assertRaisesRegex(sqlite3.Error, "わざと")):
            Store(self.path)
        self.assertEqual(self.rows("best"), old)
        self.assertNotIn(OLD_BEST, self.names())
        store = Store(self.path)  # 次に開いたときに作り直せる
        self.assertEqual(store.tables("通常")[1], self.expected[0])
        store.close()


class Songs(Base):

    @staticmethod
    def song(title, subtitle="", stars=(0, 0, 0, 0, 0)):
        return Music(UID_UNASSIGNED, "", title, subtitle, stars=stars)

    def test_uids_do_not_change(self):
        a, b, c = self.song("曲"), self.song("曲", "副題"), self.song("別の曲")
        first = self.store.register_songs([a, b])
        self.assertEqual(first, [Music(1, "", "曲"), Music(2, "", "曲", "副題")])
        self.assertEqual(self.store.register_songs([a, b]), first)
        self.assertEqual([m.uid for m in self.store.register_songs([c, b])], [3, 2])
        # リストから外した曲も残る
        self.assertEqual([(m.uid, m.title) for m in self.store.tables("通常")[0]],
                         [(1, "曲"), (2, "曲"), (3, "別の曲")])

    def test_unknown_values_do_not_erase_known_ones(self):
        self.store.upsert_musics([Music(28, "song", "曲", "", 3, (1, 2, 3, 8, 0))])
        got = self.store.register_songs([self.song("曲", stars=(0, 0, 4, 0, 10)), self.song("新しい曲")])
        self.assertEqual(got, [Music(28, "song", "曲", "", 3, (1, 2, 4, 8, 10)), Music(29, "", "新しい曲")])
        self.assertEqual(self.store.tables("通常")[0], got)

    def test_a_uid_that_only_plays_have_is_not_reused(self):
        self.store.record(payload(uid=40))
        self.assertEqual(self.store.register_songs([self.song("曲")])[0].uid, 41)

    def test_nothing_is_registered_when_one_fails(self):
        broken = self.song("壊れた曲", stars=(object(),) * 5)
        with self.assertRaises(sqlite3.Error):
            self.store.register_songs([self.song("曲"), broken])
        self.assertEqual(self.store.tables("通常")[0], [])
        self.assertEqual(self.store.register_songs([self.song("曲")])[0].uid, 1)


class ScoreType(Base):

    def test_the_value_is_kept(self):
        for score_type in ("真打", "通常", None):
            self.store.record({**payload(), "score_type": score_type})
        self.assertEqual([p["score_type"] for p in self.store.plays()], [None, "通常", "真打"])

    def test_options_are_kept(self):
        for support, auto in ((True, False), (False, True), (None, None)):
            self.store.record({**payload(), "support": support, "auto": auto})
        self.store.record(payload())
        self.assertEqual([(p["support"], p["auto"]) for p in self.store.plays()],
                         [(None, None), (None, None), (0, 1), (1, 0)])

    def test_an_old_database_gets_the_columns_at_the_end(self):
        self.check_old_database({})

    def test_a_database_with_only_score_type_gets_the_rest(self):
        self.check_old_database({"score_type": "通常"})

    def check_old_database(self, known):
        """known は、すでに足してある列とその値。"""
        path = self.path + ".old"
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        # score_type が無かったころの play 表
        db.execute("""CREATE TABLE play (
            id INTEGER PRIMARY KEY AUTOINCREMENT, stamp TEXT, played_at TEXT, uid INTEGER, course INTEGER, title TEXT,
            score INTEGER, good INTEGER, ok INTEGER, bad INTEGER, combo INTEGER, renda INTEGER, crown INTEGER,
            best_before INTEGER, best_after INTEGER, new_best INTEGER, new_crown INTEGER, first_play INTEGER,
            shot TEXT, business_date TEXT, session_id INTEGER, star INTEGER)""")
        db.execute("INSERT INTO play (stamp, score, shot) VALUES ('old', 123, 'a.png')")
        before = dict(db.execute("SELECT * FROM play").fetchone())
        for name, value in known.items():
            db.execute(f"ALTER TABLE play ADD COLUMN {name} TEXT")
            db.execute(f"UPDATE play SET {name} = ?", (value,))
        db.commit()
        for stamp in ("b", "c"):  # 2 回目に開いたときは、もう列がある
            store = Store(path)
            store.record({**payload(stamp=stamp), "score_type": "真打", "support": True, "auto": False})
            store.close()
        old, *new = [dict(row) for row in db.execute("SELECT * FROM play ORDER BY id")]
        self.assertEqual(old, {**before, "score_type": None, "support": None, "auto": None, **known})
        self.assertEqual([(r["stamp"], r["score_type"], r["support"], r["auto"]) for r in new],
                         [("b", "真打", 1, 0), ("c", "真打", 1, 0)])
        # 新しく作った表も、同じ順番
        columns = [row["name"] for row in self.store.db.execute("PRAGMA table_info(play)")]
        self.assertEqual(columns, [*before, "score_type", "support", "auto"])
        self.assertEqual(list(old), columns)


class Sessions(Base):

    def test_daily_judge_sums_sessions_not_results(self):
        sid = self.store.start_session("2026-12-04", {"uid": 28, "course": 3})
        self.store.finish_session(sid, {"good": 10, "ok": 1, "bad": 0, "renda": 4})
        self.store.record(payload())          # リザルトの判定数は数えない
        self.assertEqual(self.store.daily_judge("2026-12-04")["total"], 15)

    def test_abandoned_plays_are_counted_but_running_ones_are_not(self):
        a = self.store.start_session("2026-12-04")
        self.store.finish_session(a, {"good": 3}, status=STATUS_ABANDONED)
        self.store.start_session("2026-12-04")     # まだ演奏中
        self.assertEqual(self.store.daily_judge("2026-12-04")["total"], 3)
        self.assertEqual(len(self.store.day_sessions("2026-12-04")), 1)

    def test_leftover_sessions_are_closed_on_the_next_start(self):
        self.store.start_session("2026-12-04")
        self.assertEqual(self.store.abandon_open_sessions(), 1)
        self.assertEqual(self.store.day_sessions("2026-12-04")[0]["status"], STATUS_ABANDONED)

    def test_a_result_links_back_to_its_session(self):
        sid = self.store.start_session("2026-12-04", {"uid": 28, "course": 3})
        self.store.finish_session(sid, {"good": 1})
        play_id = self.store.record(payload()).play_id
        self.store.link_session(play_id, sid)
        self.assertEqual(self.store.day_sessions("2026-12-04")[0]["result_id"], play_id)
        self.assertEqual(self.store.recent(1)[0]["session_id"], sid)
        self.assertIsNotNone(self.store.recent(1)[0]["duration_sec"])

    def test_judge_by_date_returns_only_days_that_have_plays(self):
        sid = self.store.start_session("2026-12-04")
        self.store.finish_session(sid, {"good": 2, "renda": 2})
        got = self.store.judge_by_date(["2026-12-03", "2026-12-04"])
        self.assertEqual(list(got), ["2026-12-04"])
        self.assertEqual(got["2026-12-04"]["judge"]["total"], 4)
        self.assertEqual(self.store.judge_by_date([]), {})


if __name__ == "__main__":
    unittest.main()


def test_song_bests_uses_the_score_type_of_the_newest_play(tmp_path):
    with closing(Store(tmp_path / "bests.sqlite3")) as store:
        [song] = store.register_songs([Music(0, "", "架空の曲")])
        store.upsert_bests([Best(song.uid, 3, 900000, score_type="通常"), Best(song.uid, 3, 1000000, score_type="真打"),
                            Best(song.uid, 2, 800000, score_type="通常")])
        bests, score_type = store.song_bests(song.uid)
        assert (score_type, {course: best.score for course, best in bests.items()}) == ("通常", {3: 900000, 2: 800000})
        store.db.execute("INSERT INTO play (stamp, score_type) VALUES ('a', '真打')")
        bests, score_type = store.song_bests(song.uid)
        assert (score_type, {course: best.score for course, best in bests.items()}) == ("真打", {3: 1000000})
        assert store.song_bests(999)[0] == {}


def test_fill_stars_keeps_the_stars_already_known(tmp_path):
    with closing(Store(tmp_path / "stars.sqlite3")) as store:
        [song] = store.register_songs([Music(0, "", "架空の曲", stars=(0, 4, 0, 0, 0))])
        store.fill_stars(song.uid, (3, 5, None, 8, None))
        assert store.stars(song.uid) == (3, 4, 0, 8, 0)
        assert store.stars(999) == (0, 0, 0, 0, 0)
