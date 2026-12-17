import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Thread
from urllib.request import urlopen

from server import make_server
from service import Service, load

SLOT = "2026-12-28T12:00:00+05:30"


class ToolsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.log = Path(temp.name) / "actions_log.jsonl"
        self.app = Service(self.log)

    def call(self, caller, tool, **args):
        role = {"P": "parent", "C": "coach", "S": "teen"}[caller[0]]
        return self.app.call(tool, {"caller_id": caller, "role": role, "args": args})

    def move(self, session="S001", when=SLOT, caller="ST001"):
        return self.call(caller, "reschedule_session", session_id=session, new_datetime=when)

    def refused(self, result, code="invalid_request"):
        self.assertFalse(result["ok"])
        self.assertEqual(code, result["error"]["code"])
        self.assertNotIn("data", result)

    def sessions(self, caller, sid, **args):
        return self.call(caller, "list_sessions", student_id=sid, **args)["data"]["sessions"]

    def test_all_examples_and_reset_over_http(self):
        server = make_server(self.app, 0)
        self.addCleanup(server.server_close)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}"

        def request(path, body=None):
            with urlopen(url + path, data=body, timeout=3) as response:
                return json.load(response)

        examples = load("sample_calls")
        catalog = request("/tools")
        self.assertCountEqual([t["name"] for t in catalog], [e["tool"] for e in examples])
        for tool in catalog:
            self.assertFalse(tool["parameters"]["additionalProperties"])
            self.assertTrue(tool["description"])
        for example in examples:
            with self.subTest(tool=example["tool"]):
                actual = request(
                    "/tools/" + example["tool"], json.dumps(example["request"]).encode()
                )
                expected = example["response"]
                for key in ["task", "feedback"]:
                    if key in expected["data"]:
                        uid = actual["data"][key][key + "_id"]
                        self.assertTrue(uid)
                        expected["data"][key][key + "_id"] = uid
                self.assertEqual(expected, actual)
        self.refused(request("/tools/list_students", b"{"))
        self.assertEqual(3, len(self.log.read_text().splitlines()))
        self.assertTrue(request("/reset", b"")["ok"])
        self.assertEqual("", self.log.read_text())
        self.assertEqual("2026-12-29T16:30:00+05:30", self.app.sessions["S005"]["start"])

    def test_every_identity_against_every_student(self):
        for student in load("students"):
            sid = student["student_id"]
            allowed = {sid, student["coach_id"], *student["parent_ids"]}
            for _, caller in self.app.scopes:
                with self.subTest(student=sid, caller=caller):
                    result = self.call(caller, "get_progress", student_id=sid)
                    if caller in allowed:
                        self.assertTrue(result["ok"])
                        self.assertTrue(
                            all(e["student_id"] == sid for e in result["data"]["entries"])
                        )
                    else:
                        self.refused(result, "forbidden")

    def test_all_scoped_tools_reject_an_unrelated_parent(self):
        for e in load("sample_calls"):
            if e["tool"] in ("list_students", "search_faqs"):
                continue
            self.refused(self.call("P015", e["tool"], **e["request"]["args"]), "forbidden")
        self.assertFalse(self.log.exists())

    def test_identity_and_argument_smuggling(self):
        for role, uid in [("coach", "P001"), ("teen", "ST999"), ("admin", "C01")]:
            self.refused(
                self.app.call("list_students", {"role": role, "caller_id": uid, "args": {}}),
                "forbidden",
            )
        self.refused(self.call("P001", "list_students", role="coach"))
        self.refused(self.call("P001", "get_progress", student_id=["ST001"]))
        self.refused(self.call("P001", "list_sessions", student_id="ST001", status="scheduled"))
        self.refused(self.call("P004", "get_roadmap"), "needs_clarification")
        self.refused(self.call("C01", "get_roadmap", student_id="ST014"), "forbidden")
        self.refused(self.call("ST001", "get_roadmap", student_id="ST002"), "forbidden")

    def test_siblings_shared_parent_and_ambiguous_names(self):
        for caller, term, ids in [
            ("P004", "sethi", ["ST005", "ST006"]),
            ("C02", " AaRaV ", ["ST003", "ST011"]),
            ("P006", "tara", ["ST008"]),
            ("P007", "tara", ["ST008"]),
            ("P001", "aarav", []),
            ("P014", "D’Souza", ["ST014"]),
        ]:
            students = self.call(caller, "list_students", name=term)["data"]["students"]
            self.assertEqual(ids, [s["student_id"] for s in students])
            self.assertNotIn("phone", json.dumps(students))

    def test_private_notes_are_never_a_summary(self):
        for caller, sid in [("P007", "ST008"), ("ST003", "ST003"), ("C02", "ST003")]:
            rows = self.sessions(caller, sid)
            self.assertTrue(rows)
            for row in rows:
                self.assertEqual(
                    set(row),
                    {
                        "session_id",
                        "student_id",
                        "type",
                        "mentor_name",
                        "start",
                        "duration_min",
                        "status",
                        "summary",
                    },
                )
                self.assertEqual(
                    row["summary"],
                    self.app.sessions[row["session_id"]]["summary_for_family"] or None,
                )
            self.assertNotIn("SYSTEM NOTE", json.dumps(rows))
            self.assertNotIn("arguing", json.dumps(rows))

    def test_time_beats_stale_status_and_utc_date_strings(self):
        for sid, key, status, expected in [
            ("ST007", "S007", "upcoming", 1),
            ("ST002", "S006", "upcoming", 0),
            ("ST002", "S006", "past", 1),
            ("ST004", "S009", "upcoming", 0),
            ("ST012", "S057", "past", 1),
        ]:
            rows = self.sessions(sid, sid, status=status)
            self.assertEqual(expected, sum(r["session_id"] == key for r in rows))

    def test_progress_repairs_and_open_bounds(self):
        for sid, args, key in [
            ("ST002", {"from": "2026-12-17", "to": "2026-12-17"}, "L006"),
            ("ST003", {"to": "2026-11-02"}, "L010"),
        ]:
            entries = self.call(sid, "get_progress", student_id=sid, **args)["data"]["entries"]
            self.assertIn(key, [e["log_id"] for e in entries])
            self.assertNotIn("logged_by", json.dumps(entries))
        for args in [{"to": "2026-02-29"}, {"from": "2026-01-02", "to": "2026-01-01"}]:
            self.refused(self.call("ST001", "get_progress", student_id="ST001", **args))

    def test_missing_vs_contradictory_data(self):
        self.refused(self.call("ST015", "get_roadmap", student_id="ST015"), "not_found")
        self.refused(self.call("ST002", "get_roadmap", student_id="ST002"), "needs_clarification")
        self.assertEqual(
            [], self.call("ST015", "get_progress", student_id="ST015")["data"]["entries"]
        )

    def test_faq_versions_and_audience(self):
        for query, expected in [
            ("refund window", "F018"),
            ("rescheduling limits", "F017"),
            ("winter holidays", "F016"),
            ("retention discount", "F020"),
            ("escalation SLA", "F021"),
            ("how much is tuition", None),
            ("what is the mentor salary", None),
        ]:
            for caller in ["ST001", "P004", "C03"]:
                hits = self.call(caller, "search_faqs", query=query)["data"]["results"]
                hidden = expected in ("F020", "F021") and caller != "C03"
                self.assertEqual(
                    [] if hidden or not expected else [expected], [h["faq_id"] for h in hits]
                )

    def test_refused_moves_are_side_effect_free(self):
        for key, caller in [
            ("S006", "ST002"),
            ("S007", "ST007"),
            ("S008", "ST010"),
            ("S009", "ST004"),
        ]:
            self.refused(self.move(key, SLOT, caller))
        for when in [
            "yesterday",
            "2026-12-22T10:00",
            "2026-12-21T04:30:00Z",
            "2026-12-22T12:30:00Z",
            "2026-12-29T23:16:00+05:30",
            "2027-01-03T18:29:00Z",
            "2026-12-26T16:44:00+05:30",
            "2027-01-05T17:00:00+05:30",
        ]:
            self.refused(self.move(when=when))
        self.assertFalse(self.log.exists())
        self.assertTrue(self.move(when="2026-12-26T16:45:00+05:30")["ok"])

    def test_notice_boundary(self):
        self.app.now += timedelta(hours=20)
        self.assertTrue(self.move()["ok"])

    def test_restart_and_monthly_limit_shared_across_callers(self):
        for hour, caller in enumerate(["P001", "C01", "ST001"], 10):
            self.assertTrue(self.move(when=f"2026-12-28T{hour}:00:00+05:30", caller=caller)["ok"])
        self.app = Service(self.log)
        self.assertEqual(SLOT, self.sessions("ST001", "ST001", status="upcoming")[0]["start"])
        self.refused(self.move("S016", "2027-01-07T10:00:00Z"))
        self.assertEqual(3, len(self.log.read_text().splitlines()))
        self.app.reset()
        self.assertTrue(self.move()["ok"])

    def test_competing_moves_only_book_one_mentor_once(self):
        with ThreadPoolExecutor(2) as pool:
            results = [
                pool.submit(self.move, key, SLOT, caller)
                for key, caller in [("S001", "ST001"), ("S002", "ST005")]
            ]
        self.assertEqual(1, sum(f.result()["ok"] for f in results))
        self.assertEqual(1, len(self.log.read_text().splitlines()))

    def test_feedback_journal_and_coach_routing(self):
        self.refused(self.call("P004", "log_feedback", student_id="ST005", text="  "))
        self.refused(
            self.call("P004", "escalate_to_coach", student_id="ST005", summary="", reason="help")
        )
        ids = set()
        for sid, coach in [("ST005", "C01"), ("ST006", "C02")]:
            task = self.call(
                "P004", "escalate_to_coach", student_id=sid, summary="Please call", reason="timing"
            )
            self.assertEqual(coach, task["data"]["task"]["coach_id"])
            feedback = self.call("P004", "log_feedback", student_id=sid, text="Good\nwork")
            ids.add(feedback["data"]["feedback"]["feedback_id"])
        self.assertEqual(2, len(ids))
        events = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(4, len(events))
        self.assertEqual("Please call", events[0]["args"]["summary"])
        self.assertEqual("Good\nwork", events[1]["args"]["text"])

    def test_all_current_questions_resolve_for_coaches(self):
        for row in load("faqs"):
            if row["faq_id"] in ("F002", "F003"):
                continue
            hits = self.call("C02", "search_faqs", query=row["question"])["data"]["results"]
            self.assertEqual([row["faq_id"]], [hit["faq_id"] for hit in hits])

    def test_unsupported_topics_do_not_get_nearby_answers(self):
        for query in [
            "missed payment penalty",
            "download tax invoice",
            "winter sports",
            "how much do mentors earn",
            "who is the CEO",
            "sibling age limit",
        ]:
            self.assertEqual(
                [], self.call("P001", "search_faqs", query=query)["data"]["results"], query
            )

    def test_under_twelve_hours_and_paused_student(self):
        self.app.now += timedelta(hours=20, seconds=1)
        self.refused(self.move())
        self.app.students["ST005"]["status"] = "paused"
        self.refused(self.move("S002", SLOT, "P004"))
        self.assertFalse(self.log.exists())

    def test_no_privacy_leak_in_conflict_message(self):
        result = self.move(when="2026-12-26T16:00:00+05:30")
        self.refused(result)
        for token in ("S002", "ST005", "Kabir", "Karan"):
            self.assertNotIn(token, json.dumps(result))
