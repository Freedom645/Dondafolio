"""WebSocket メッセージの形。キー名・種別名を変えたらここが落ちる。"""
from __future__ import annotations

import datetime
import unittest

from donderfolio.adapters import protocol as p
from donderfolio.domain.records import Best

RESULT = {
    "stamp": "20261204-204604", "time": "2026-12-04 20:46:04", "uid": 28,
    "music": {"uid": 28, "id": "song", "title": "曲名", "subtitle": "副題", "star": 7},
    "course": 2, "course_name": "むずかしい",
    "play": {"uid": 28, "course": 2, "score": 676500, "good": 277, "ok": 186, "bad": 63,
             "combo": 44, "renda": 100, "crown": 2},
    "score": 676500, "crown": 2, "crown_name": "クリア",
    "best_before": None, "best_after": None,
    "new_best": True, "new_crown": True, "first_play": True, "score_delta": 676500,
    "updated": ["score", "crown"],
}


class Envelope(unittest.TestCase):

    def test_keys(self):
        m = p.envelope("x", {"a": 1})
        self.assertEqual(set(m), {"type", "ts", "schema", "payload"})
        self.assertEqual(m["schema"], "v1")

    def test_ts_is_iso8601_with_offset(self):
        ts = p.envelope("x", {})["ts"]
        self.assertIsNotNone(datetime.datetime.fromisoformat(ts).tzinfo)

    def test_message_types(self):
        """種別名は互換契約。"""
        self.assertEqual(
            (p.T_STATE, p.T_SELECT, p.T_PLAY_STARTED, p.T_JUDGE, p.T_LOG,
             p.T_RESULT, p.T_DAY_ROLLED, p.T_ERROR),
            ("state.changed", "select.changed", "play.started", "judge.tick",
             "log.appended", "result.recorded", "day.rolled", "error"))
        self.assertEqual(p.REQUEST_TYPES, ("history.request", "recent.request",
                                           "day.request", "bests.request", "tweet.request"))


class MusicObject(unittest.TestCase):

    KEYS = {"uid", "id", "title", "subtitle", "genre", "course", "course_name", "star"}

    def test_from_selection(self):
        m = p.music_object({"uid": 1, "title": "t", "course": 3, "star": 8})
        self.assertEqual(set(m), self.KEYS)
        self.assertEqual(m["course_name"], "おに")

    def test_from_result_json_the_course_comes_from_outside(self):
        m = p.music_object(RESULT["music"], RESULT["course"])
        self.assertEqual(set(m), self.KEYS)
        self.assertEqual((m["course"], m["course_name"], m["star"]), (2, "むずかしい", 7))

    def test_none(self):
        self.assertIsNone(p.music_object(None))


class RecordObject(unittest.TestCase):

    def test_a_best_and_a_dict_give_the_same(self):
        b = Best(1, 3, score=900000, good=500, crown=3, play_count=2)
        self.assertEqual(p.record_object(b), p.record_object(b.to_dict()))
        self.assertEqual(p.record_object(b)["crown_name"], "フルコンボ")

    def test_unknown_values_stay_none(self):
        r = p.record_object(Best(1, 3, play_count=1))
        self.assertEqual((r["score"], r["good"], r["crown"], r["crown_name"], r["play_count"]),
                         (None, None, None, None, 1))

    def test_an_unplayed_chart_is_none(self):
        self.assertIsNone(p.record_object(Best(1, 3)))
        self.assertIsNone(p.record_object(None))


class Notifications(unittest.TestCase):

    def test_state(self):
        m = p.state_changed("プレイ中", "選曲画面")
        self.assertEqual(m["payload"], {"state": "プレイ中", "previous_state": "選曲画面"})

    def test_judge_tick(self):
        m = p.judge_tick({"total": 1}, {"total": 2}, "2026-12-04", {"score": 10, "combo": 3})
        self.assertEqual(set(m["payload"]), {"current", "daily", "business_date", "live"})
        self.assertEqual(m["payload"]["live"], {"score": 10, "combo": 3})


class ResultRecorded(unittest.TestCase):

    def test_keeps_result_json_keys(self):
        body = p.result_recorded(RESULT, "2026-12-04")["payload"]
        for k in RESULT:
            self.assertIn(k, body)

    def test_adds_business_date_iso_time_and_cleared(self):
        body = p.result_recorded(RESULT, "2026-12-04")["payload"]
        self.assertEqual(body["business_date"], "2026-12-04")
        self.assertTrue(body["time_iso"].startswith("2026-12-04T20:46:04"))
        self.assertIs(body["cleared"], True)
        self.assertEqual(body["music"]["course_name"], "むずかしい")

    def test_does_not_mutate_the_caller_payload(self):
        before = dict(RESULT)
        p.result_recorded(RESULT, "2026-12-04")
        self.assertEqual(RESULT, before)
        self.assertNotIn("course", RESULT["music"])

    def test_a_result_without_a_play_has_unknown_clear(self):
        body = p.result_recorded(dict(RESULT, play=None), "2026-12-04")["payload"]
        self.assertIsNone(body["cleared"])


class Requests(unittest.TestCase):

    def parse(self, type_name, **payload):
        return p.parse_request({"type": type_name, "payload": payload})

    def test_history(self):
        t, rid, args = self.parse("history.request", request_id="r1", uid=28, course=3)
        self.assertEqual((t, rid), ("history.request", "r1"))
        self.assertEqual(args, {"uid": 28, "course": 3, "limit": 10})

    def test_history_needs_uid_and_course(self):
        for payload in ({"course": 3}, {"uid": 1}, {"uid": "1", "course": 3},
                        {"uid": 1, "course": 5}, {"uid": True, "course": 3}):
            with self.subTest(payload=payload), self.assertRaises(p.ProtocolError):
                self.parse("history.request", **payload)

    def test_unknown_type_is_rejected(self):
        with self.assertRaises(p.ProtocolError) as cm:
            self.parse("nope")
        self.assertEqual(cm.exception.code, p.E_INVALID)

    def test_no_write_requests_exist(self):
        """**読み取り専用。** ゲームを操作する要求は仕様に無い。"""
        for t in p.REQUEST_TYPES:
            self.assertTrue(t.endswith(".request"))
            self.assertIn(t.split(".")[0], ("history", "recent", "day", "bests", "tweet"))

    def test_day_defaults_and_validation(self):
        self.assertEqual(self.parse("day.request")[2], {"date": None, "days": 7})
        self.assertEqual(self.parse("day.request", date="2026-12-04", days=30)[2],
                         {"date": "2026-12-04", "days": 30})
        for payload in ({"date": "12/04"}, {"date": 1}, {"days": 0}, {"days": 91}):
            with self.subTest(payload=payload), self.assertRaises(p.ProtocolError):
                self.parse("day.request", **payload)

    def test_bests_defaults(self):
        self.assertEqual(self.parse("bests.request")[2], {
            "q": None, "course": None, "crown": None, "played": "all", "sort": "star",
            "order": None, "offset": 0, "limit": 50, "score_type": None})

    def test_bests_accepts_every_filter(self):
        args = self.parse("bests.request", q="x", course=4, crown=3, played="played",
                          sort="score", order="asc", offset=50, limit=200)[2]
        self.assertEqual((args["course"], args["crown"], args["sort"]), (4, 3, "score"))

    def test_bests_rejects_bad_values(self):
        for payload in ({"sort": "level"}, {"played": "x"}, {"crown": 9}, {"course": -1},
                        {"limit": 201}, {"offset": -1}, {"q": 1}, {"score_type": "x"}):
            with self.subTest(payload=payload), self.assertRaises(p.ProtocolError):
                self.parse("bests.request", **payload)

    def test_limit_out_of_range(self):
        with self.assertRaises(p.ProtocolError):
            self.parse("recent.request", limit=51)

    def test_error_carries_the_request_id_back(self):
        out = p.answer('{"type": "history.request", "payload": {"request_id": "r9"}}',
                       lambda msg: p.parse_request(msg) and [])
        self.assertEqual(out[0]["type"], "error")
        self.assertEqual(out[0]["payload"]["request_id"], "r9")

    def test_broken_json_and_internal_errors(self):
        self.assertEqual(p.answer("{", lambda m: [])[0]["payload"]["code"], p.E_INVALID)

        def boom(msg):
            raise RuntimeError("x")
        self.assertEqual(p.answer("{}", boom)[0]["payload"]["code"], p.E_INTERNAL)


if __name__ == "__main__":
    unittest.main()
