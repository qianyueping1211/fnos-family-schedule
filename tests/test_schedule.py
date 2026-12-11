import json
import os
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app", "server"))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

from app import create_server  # noqa: E402
from db import ScheduleDB  # noqa: E402


class TestScheduleEngine(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_schedule.db")
        self.db = ScheduleDB(self.db_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_default_2027_january_shift_matches_reference(self):
        """Verify default 6-day cycle matches the reference 2027-01 calendar day-for-day."""
        cal = self.db.get_calendar_range("2027-01-01", "2027-01-31")
        by_date = {d["date"]: d["shift"]["name"] for d in cal["days"]}

        expected = {
            "2027-01-01": "休息",
            "2027-01-02": "休息",
            "2027-01-03": "白班",
            "2027-01-04": "白班",
            "2027-01-05": "大夜",
            "2027-01-06": "小夜",
            "2027-01-07": "休息",
            "2027-01-08": "休息",
            "2027-01-09": "白班",
            "2027-01-10": "白班",
            "2027-01-11": "大夜",
            "2027-01-12": "小夜",
            "2027-01-13": "休息",
            "2027-01-14": "休息",
            "2027-01-15": "白班",
            "2027-01-16": "白班",
            "2027-01-17": "大夜",
            "2027-01-18": "小夜",
            "2027-01-19": "休息",
            "2027-01-20": "休息",
            "2027-01-21": "白班",
            "2027-01-22": "白班",
            "2027-01-23": "大夜",
            "2027-01-24": "小夜",
            "2027-01-25": "休息",
            "2027-01-26": "休息",
            "2027-01-27": "白班",
            "2027-01-28": "白班",
            "2027-01-29": "大夜",
            "2027-01-30": "小夜",
            "2027-01-31": "休息",
        }
        for d, name in expected.items():
            self.assertEqual(by_date[d], name, f"Mismatch on {d}")

    def test_shift_override_and_reset(self):
        sh = self.db.set_shift_override("2027-01-03", "rest", "临时请假")
        self.assertEqual(sh["code"], "rest")
        self.assertTrue(sh["is_override"])

        reset = self.db.clear_shift_override("2027-01-03")
        self.assertEqual(reset["code"], "day")
        self.assertFalse(reset["is_override"])

    def test_course_conflict_and_30min_gap_enforcement(self):
        # 09:00 - 11:30 (150 min) Math
        created, conflict = self.db.create_course_instance(
            {"date": "2027-01-09", "subject_id": "math", "start_time": "09:00"}
        )
        self.assertIsNone(conflict)
        self.assertIsNotNone(created)

        # Overlap: 10:00 - 12:30 -> must reject
        created2, conflict2 = self.db.create_course_instance(
            {"date": "2027-01-09", "subject_id": "chinese", "start_time": "10:00"}
        )
        self.assertIsNone(created2)
        self.assertEqual(conflict2["conflicts"][0]["kind"], "overlap")

        # Gap too short: 11:45 - 14:15 (gap 15 min < 30 min) -> must reject
        created3, conflict3 = self.db.create_course_instance(
            {"date": "2027-01-09", "subject_id": "english", "start_time": "11:45"}
        )
        self.assertIsNone(created3)
        self.assertEqual(conflict3["conflicts"][0]["kind"], "gap")
        self.assertEqual(conflict3["conflicts"][0]["gap_min"], 15)

        # Exact 30 min gap: 12:00 - 14:30 -> must succeed
        created4, conflict4 = self.db.create_course_instance(
            {"date": "2027-01-09", "subject_id": "english", "start_time": "12:00"}
        )
        self.assertIsNone(conflict4)
        self.assertIsNotNone(created4)

        # Verify recommended slots do not violate gap
        rec = self.db.recommend_slots("2027-01-09", 150)
        for slot in rec["slots"]:
            self.assertGreaterEqual(slot["start_min"], 15 * 60)  # >= 15:00 (14:30 + 30min)

    def test_weekly_rule_cancel_and_reschedule(self):
        # Saturday (weekday=6) 09:00-11:30 Math
        rule, conflict = self.db.create_weekly_rule(
            {"weekday": 6, "subject_id": "math", "start_time": "09:00", "duration_min": 150}
        )
        self.assertIsNone(conflict)
        rule_id = rule["id"]

        # 2027-01-09 is Saturday -> should have 1 weekly course
        courses = self.db.get_courses_for_date("2027-01-09")
        self.assertEqual(len(courses), 1)
        self.assertEqual(courses[0]["type"], "weekly")

        # Reschedule 2027-01-09 occurrence to 2027-01-10 14:00
        res, conflict = self.db.reschedule_weekly_occurrence(
            rule_id=rule_id,
            source_date="2027-01-09",
            target_date="2027-01-10",
            start_time="14:00",
        )
        self.assertIsNone(conflict)
        self.assertEqual(len(self.db.get_courses_for_date("2027-01-09")), 0)
        sun_courses = self.db.get_courses_for_date("2027-01-10")
        self.assertEqual(len(sun_courses), 1)
        self.assertEqual(sun_courses[0]["type"], "rescheduled")
        self.assertEqual(sun_courses[0]["start_time"], "14:00")

        # Next Saturday 2027-01-16 still has the weekly course
        self.assertEqual(len(self.db.get_courses_for_date("2027-01-16")), 1)

        # Cancel 2027-01-16 occurrence
        self.db.cancel_weekly_occurrence(rule_id, "2027-01-16")
        self.assertEqual(len(self.db.get_courses_for_date("2027-01-16")), 0)

    def test_weekly_rule_select_all_and_atomic_conflict(self):
        # Select all 7 weekdays -> stored as ONE single rule record!
        res, conflict = self.db.create_weekly_rule(
            {
                "weekdays": [0, 1, 2, 3, 4, 5, 6],
                "subject_id": "chinese",
                "start_time": "09:00",
                "duration_min": 150,
                "effective_from": "2027-01-20",
                "effective_until": "2027-01-26",
            }
        )
        self.assertIsNone(conflict)
        self.assertEqual(res["count"], 1)
        self.assertEqual(len(self.db.get_weekly_rules()), 1)

        cal = self.db.get_calendar_range("2027-01-20", "2027-01-26")
        for day in cal["days"]:
            self.assertEqual(len(day["courses"]), 1, f"Expected 1 course on {day['date']}")

        # Adding overlapping weekly rule is ALLOWED, stored as 1 more rule, and surfaced as warnings
        res2, conflict2 = self.db.create_weekly_rule(
            {
                "weekdays": [1, 2, 3],
                "subject_id": "math",
                "start_time": "11:45",
                "duration_min": 150,
                "effective_from": "2027-01-20",
                "effective_until": "2027-01-26",
            }
        )
        self.assertIsNone(conflict2)
        self.assertEqual(res2["count"], 1)
        self.assertEqual(len(res2["warnings"]), 3)
        self.assertEqual(len(self.db.get_weekly_rules()), 2)
        conflicting_rules = [r for r in self.db.get_weekly_rules() if r["has_conflict"]]
        self.assertEqual(len(conflicting_rules), 2)

        cal2 = self.db.get_calendar_range("2027-01-20", "2027-01-26")
        conflict_days = [d for d in cal2["days"] if d["has_conflict"]]
        self.assertEqual(len(conflict_days), 3)
        self.assertTrue(all(len(d["conflict_messages"]) > 0 for d in conflict_days))

    def test_auto_merge_legacy_split_rules_on_init(self):
        # Simulate 7 legacy split rows created by older version
        with self.db._connect() as conn:
            for wd in range(7):
                conn.execute(
                    "INSERT INTO weekly_rules (subject_id, weekday, weekdays, start_time, duration_min, effective_from, effective_until, location, note, active) "
                    "VALUES ('chinese', ?, ?, '08:00', 120, '2027-01-25', '2027-02-01', '', '', 1)",
                    (wd, str(wd)),
                )
        # Re-initializing ScheduleDB should automatically collapse the 7 rows into 1
        db_reloaded = ScheduleDB(self.db_path)
        rules = db_reloaded.get_weekly_rules()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["weekdays"], [0, 1, 2, 3, 4, 5, 6])

    def test_same_subject_does_not_conflict_only_cross_subject(self):
        # Two Chinese rules overlapping on Sunday -> NO conflict!
        r1, _ = self.db.create_weekly_rule(
            {"weekdays": [0], "subject_id": "chinese", "start_time": "08:00", "duration_min": 120, "note": "语文-突击"}
        )
        r2, _ = self.db.create_weekly_rule(
            {"weekdays": [0], "subject_id": "chinese", "start_time": "09:00", "duration_min": 150}
        )
        self.assertEqual(r2["warnings"], [])
        rules = self.db.get_weekly_rules()
        self.assertTrue(all(not r["has_conflict"] for r in rules))

        # 2027-01-10 is Sunday -> should have 2 Chinese courses and has_conflict=False
        cal = self.db.get_calendar_range("2027-01-10", "2027-01-10")
        self.assertEqual(len(cal["days"][0]["courses"]), 2)
        self.assertFalse(cal["days"][0]["has_conflict"])

        # Add a Math rule overlapping at 10:00 -> cross-subject DOES conflict!
        r3, _ = self.db.create_weekly_rule(
            {"weekdays": [0], "subject_id": "math", "start_time": "10:00", "duration_min": 120}
        )
        self.assertGreater(len(r3["warnings"]), 0)
        cal2 = self.db.get_calendar_range("2027-01-10", "2027-01-10")
        self.assertTrue(cal2["days"][0]["has_conflict"])

    def test_export_import_roundtrip(self):
        self.db.set_shift_override("2027-01-05", "rest", "调休")
        self.db.create_course_instance({"date": "2027-01-05", "subject_id": "chinese", "start_time": "09:00"})
        exported = self.db.export_all()

        db2_path = os.path.join(self.tmpdir.name, "restored.db")
        db2 = ScheduleDB(db2_path)
        db2.import_all(exported)
        cal = db2.get_calendar_range("2027-01-05", "2027-01-05")
        self.assertEqual(cal["days"][0]["shift"]["code"], "rest")
        self.assertEqual(len(cal["days"][0]["courses"]), 1)


class TestHTTPServerAPI(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "http_test.db")
        self.server = create_server("127.0.0.1", 0, self.db_path)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmpdir.cleanup()

    def _req(self, path, method="GET", body=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if resp.headers.get_content_type() == "application/json" else raw
        except HTTPError as e:
            raw = e.read().decode("utf-8")
            return e.code, json.loads(raw)

    def test_health_and_static_assets_no_login(self):
        status, data = self._req("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

        for asset in ("/", "/style.css", "/app.js", "/lunar.js", "/app/family-schedule/", "/app/family-schedule/style.css"):
            st, text = self._req(asset)
            self.assertEqual(st, 200, f"Asset {asset} failed")
            self.assertTrue(len(text) > 100)

        st_gw, data_gw = self._req("/app/family-schedule/api/health")
        self.assertEqual(st_gw, 200)
        self.assertTrue(data_gw["ok"])

        st_idx, html_idx = self._req("/app/family-schedule/")
        self.assertEqual(st_idx, 200)
        self.assertIn("app.js?v=", html_idx)
        self.assertIn("style.css?v=", html_idx)

    def test_unix_socket_empty_client_address_string(self):
        from app import ScheduleRequestHandler

        dummy = object.__new__(ScheduleRequestHandler)
        dummy.client_address = ""
        self.assertEqual(dummy.address_string(), "unix-gateway")
        dummy.client_address = ("127.0.0.1", 55555)
        self.assertEqual(dummy.address_string(), "127.0.0.1")

    def test_course_api_conflict_409(self):
        st, _ = self._req(
            "/api/courses",
            method="POST",
            body={"date": "2027-01-10", "subject_id": "chinese", "start_time": "09:00"},
        )
        self.assertEqual(st, 201)

        # Conflict due to 20 min gap (< 30 min)
        st2, body2 = self._req(
            "/api/courses",
            method="POST",
            body={"date": "2027-01-10", "subject_id": "math", "start_time": "11:50"},
        )
        self.assertEqual(st2, 409)
        self.assertIn("conflicts", body2)
        self.assertIn("recommendations", body2)


if __name__ == "__main__":
    unittest.main()
