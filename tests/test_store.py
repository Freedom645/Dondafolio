"""SQLite の記録と、セッション・履歴の問い合わせ。"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

from dondafolio.adapters.store import STATUS_ABANDONED, Store
from dondafolio.domain.records import UID_UNASSIGNED, Best, Music


def payload(stamp="20261204-204604", time="2026-12-04 20:46:04", uid=28, course=3,
            score=900000, crown=2, new_best=False, before=None, after=None, play=True):
    return {
        "stamp": stamp, "time": time, "uid": uid, "course": course,
        "course_name": "おに",
        "music": {"uid": uid, "id": "song", "title": "曲名", "subtitle": "", "star": 8},
        "play": ({"uid": uid, "course": course, "score": score, "good": 500, "ok": 50,
                  "bad": 5, "combo": 300, "renda": 40, "crown": crown} if play else None),
        "best_before": None if before is None else {"score": before},
        "best_after": None if after is None else {
            "uid": uid, "course": course, "score": after, "good": 1, "ok": 0, "bad": 0,
            "combo": 1, "renda": 0, "crown": crown, "play_count": 1},
        "new_best": new_best, "new_crown": False, "first_play": before is None,
    }


class Base(unittest.TestCase):

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, "sub", "dondafolio.sqlite3")
        self.store = Store(self.path)
        self.addCleanup(self.store.close)


class Results(Base):

    def test_business_date_follows_the_six_am_cutoff(self):
        p = payload(time="2026-12-05 02:30:00")
        self.store.add_play(p)
        self.assertEqual(self.store.recent(1)[0]["business_date"], "2026-12-04")

    def test_entry_shape(self):
        self.store.upsert_musics([Music(28, "song", "曲名", "副題", 3, (1, 2, 3, 8, 0))])
        self.store.add_play(payload(new_best=True, before=800000, after=900000))
        e = self.store.recent(1)[0]
        self.assertEqual(e["music"]["subtitle"], "副題")
        self.assertEqual(e["music"]["star"], 8)
        self.assertEqual(e["music"]["course_name"], "おに")
        self.assertEqual(e["judge"]["total"], 595)
        self.assertEqual(e["best_before"], {"score": 800000})
        self.assertEqual(e["score_delta"], 100000)
        self.assertIs(e["cleared"], True)
        self.assertIn("T", e["time_iso"])

    def test_a_play_that_could_not_be_read_is_kept(self):
        self.store.add_play(payload(play=False))
        e = self.store.recent(1)[0]
        self.assertIsNone(e["play"])
        self.assertIsNone(e["cleared"])
        self.assertIsNone(e["judge"])

    def test_history_and_day_results(self):
        self.store.add_play(payload(stamp="a", course=3))
        self.store.add_play(payload(stamp="b", course=2))
        self.store.add_play(payload(stamp="c", course=3))
        self.assertEqual([e["stamp"] for e in self.store.history(28, 3)], ["c", "a"])
        self.assertEqual([e["stamp"] for e in self.store.day_results("2026-12-04")],
                         ["a", "b", "c"])

    def test_tables_round_trip(self):
        self.store.upsert_musics([Music(1, "x", "X", "", 2, (1, 2, 3, 4, 5))])
        self.store.upsert_bests([Best(1, 3, score=10, crown=2, play_count=1)])
        musics, records = self.store.tables()
        self.assertEqual(musics[0].stars, (1, 2, 3, 4, 5))
        self.assertEqual(records[(1, 3)].score, 10)

    def test_a_title_added_later_fills_earlier_plays(self):
        p = payload(uid=9)
        p["music"]["title"] = None
        self.store.add_play(p)
        self.store.upsert_musics([Music(9, "x", "後から足した曲")])
        self.assertEqual(self.store.recent(1)[0]["music"]["title"], "後から足した曲")

    def test_an_unreadable_judge_is_not_zero(self):
        p = payload()
        p["play"]["bad"] = None
        self.store.add_play(p)
        e = self.store.recent(1)[0]
        self.assertIsNone(e["judge"])
        self.assertIsNone(e["play"]["bad"])

    def test_record_updates_the_best_and_keeps_every_play(self):
        self.store.upsert_musics([Music(28, "song", "曲名")])
        play_id = self.store.record(payload(new_best=True, after=900000))
        self.store.record(payload(score=1))
        self.store.set_shot(play_id, "a.png")
        self.assertEqual([(b["title"], b["score"]) for b in self.store.bests()], [("曲名", 900000)])
        self.assertEqual([p["shot"] for p in self.store.plays()], [None, "a.png"])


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
        self.assertEqual([(m.uid, m.title) for m in self.store.tables()[0]],
                         [(1, "曲"), (2, "曲"), (3, "別の曲")])

    def test_unknown_values_do_not_erase_known_ones(self):
        self.store.upsert_musics([Music(28, "song", "曲", "", 3, (1, 2, 3, 8, 0))])
        got = self.store.register_songs([self.song("曲", stars=(0, 0, 4, 0, 10)), self.song("新しい曲")])
        self.assertEqual(got, [Music(28, "song", "曲", "", 3, (1, 2, 4, 8, 10)), Music(29, "", "新しい曲")])
        self.assertEqual(self.store.tables()[0], got)

    def test_a_uid_that_only_plays_have_is_not_reused(self):
        self.store.add_play(payload(uid=40))
        self.assertEqual(self.store.register_songs([self.song("曲")])[0].uid, 41)

    def test_nothing_is_registered_when_one_fails(self):
        broken = self.song("壊れた曲", stars=(object(),) * 5)
        with self.assertRaises(sqlite3.Error):
            self.store.register_songs([self.song("曲"), broken])
        self.assertEqual(self.store.tables()[0], [])
        self.assertEqual(self.store.register_songs([self.song("曲")])[0].uid, 1)


class ScoreType(Base):

    def test_the_value_is_kept(self):
        for score_type in ("真打", "通常", None):
            self.store.add_play({**payload(), "score_type": score_type})
        self.assertEqual([p["score_type"] for p in self.store.plays()], [None, "通常", "真打"])

    def test_options_are_kept(self):
        for support, auto in ((True, False), (False, True), (None, None)):
            self.store.add_play({**payload(), "support": support, "auto": auto})
        self.store.add_play(payload())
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
            store.add_play({**payload(stamp=stamp), "score_type": "真打", "support": True, "auto": False})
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
        self.store.add_play(payload())          # リザルトの判定数は数えない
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
        play_id = self.store.add_play(payload())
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
