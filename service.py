"""Single-process service. The JSONL journal is the only mutable state on disk."""

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4
from zoneinfo import ZoneInfo

from catalog import Refusal, validate
from faq import search

ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / "data" / f"{name}.json").read_text(encoding="utf8"))


def project(row, keys):
    return {key: row[key] for key in keys.split()}


def session_view(row):
    result = project(row, "session_id student_id type mentor_name start duration_min status")
    result["summary"] = row["summary_for_family"] or None
    return result


def parse_day(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise Refusal("Use YYYY-MM-DD.")
    return date.fromisoformat(value)


def normalize_name(value):
    return " ".join(value.casefold().replace("’", "'").split())


def deny():
    raise Refusal("Access denied. Use list_students to check your scope.", "forbidden")


class Service:
    def __init__(self, log=ROOT / "actions_log.jsonl"):
        self.lock = Lock()
        self.log = log
        meta = load("meta")
        self.zone = ZoneInfo(meta["timezone"])
        self.now = datetime.fromisoformat(meta["now"]).astimezone(self.zone)
        self.students = {s["student_id"]: s for s in load("students")}
        self.scopes = {("teen", sid): {sid} for sid in self.students}
        for role, source in (("parent", "parents"), ("coach", "coaches")):
            for person in load(source):
                uid = person[role + "_id"]
                self.scopes[role, uid] = {
                    sid
                    for sid in person["student_ids"]
                    if sid in self.students
                    and (
                        uid in self.students[sid]["parent_ids"]
                        if role == "parent"
                        else uid == self.students[sid]["coach_id"]
                    )
                }
        self.faqs = load("faqs")
        self.maps = {r["student_id"]: r for r in load("roadmaps")}
        self.entries = []
        for row in load("progress_logs"):
            entry = project(row, "log_id student_id date text")
            entry["student_id"] = entry["student_id"].upper()
            if "/" in entry["date"]:
                entry["date"] = datetime.strptime(entry["date"], "%d/%m/%Y").date().isoformat()
            self.entries.append(entry)
        self.entries.sort(key=lambda e: e["date"])
        self.restore()

    def restore(self):
        self.sessions = {}
        for row in load("sessions"):
            previous = self.sessions.setdefault(row["session_id"], row)
            if previous != row:
                raise ValueError("Conflicting rows for one session ID")
        self.moves = {}
        if self.log.exists():
            for line in self.log.read_text(encoding="utf8").splitlines():
                self.apply(json.loads(line))

    def reset(self):
        with self.lock:
            self.log.write_text("", encoding="utf8")
            self.restore()

    def apply(self, event):
        if event["tool"] == "reschedule_session":
            moved = event["data"]["session"]
            self.sessions[moved["session_id"]]["start"] = moved["start"]
            key = moved["student_id"], event["timestamp"][:7]
            self.moves[key] = self.moves.get(key, 0) + 1

    def call(self, name, body):
        try:
            with self.lock:
                if not isinstance(body, dict) or set(body) != {"role", "caller_id", "args"}:
                    raise Refusal("Expected caller_id, role and args.")
                role, uid, args = body["role"], body["caller_id"], body["args"]
                if not isinstance(role, str) or not isinstance(uid, str):
                    raise Refusal("Identity fields must be strings.")
                scope = self.scopes.get((role, uid))
                if scope is None:
                    deny()
                validate(name, args)
                return {"ok": True, "data": self.execute(name, body, scope)}
        except Refusal as exc:
            return {"ok": False, "error": exc.error}
        except (ValueError, OverflowError):
            return {"ok": False, "error": Refusal("Check the date, time and offset.").error}

    def execute(self, name, body, scope):
        args = body["args"]
        if name == "list_students":
            term = normalize_name(args.get("name", ""))
            rows = []
            for sid, student in self.students.items():
                if sid in scope and term in normalize_name(student["name"]):
                    row = project(student, "student_id name grade coach_id status")
                    row["name"] = row["name"].strip()
                    rows.append(row)
            return {"students": rows}
        if name == "search_faqs":
            hits = search(self.faqs, body["role"], args["query"])
            return {"results": [project(h, "faq_id question answer updated_at") for h in hits]}

        if name == "reschedule_session":
            session = self.sessions.get(args["session_id"])
            if not session:
                raise Refusal("Unknown session.", "not_found")
            sid = session["student_id"]
        else:
            sid = args["student_id"]
        if sid not in self.students:
            raise Refusal("Unknown student.", "not_found")
        if sid not in scope:
            deny()

        if name == "get_roadmap":
            return self.roadmap(sid)
        if name == "list_sessions":
            return self.list_sessions(sid, args.get("status"))
        if name == "get_progress":
            start = parse_day(args.get("from", "0001-01-01"))
            end = parse_day(args.get("to", "9999-12-31"))
            if start > end:
                raise Refusal("The start date must not follow the end date.")
            return {
                "entries": [
                    e
                    for e in self.entries
                    if e["student_id"] == sid
                    and start <= parse_day(e["date"]) <= min(end, self.now.date())
                ]
            }

        if name == "reschedule_session":
            data = {"session": self.move(session, args["new_datetime"])}
        elif name == "escalate_to_coach":
            coach = self.students[sid]["coach_id"]
            if sid not in self.scopes.get(("coach", coach), set()):
                raise Refusal("No confirmed coach assignment.", "needs_clarification")
            data = {
                "task": {
                    "task_id": "T-" + uuid4().hex,
                    "student_id": sid,
                    "coach_id": coach,
                    "reason": args["reason"],
                }
            }
        elif name == "log_feedback":
            data = {"feedback": {"feedback_id": "FB-" + uuid4().hex, "student_id": sid}}
        else:
            raise Refusal("Unknown tool.", "not_found")
        event = dict(**body, tool=name, timestamp=self.now.isoformat(), data=data)
        with self.log.open("a", encoding="utf8") as journal:
            journal.write(json.dumps(event) + "\n")
        self.apply(event)
        return data

    def roadmap(self, sid):
        plan = self.maps.get(sid)
        if not plan:
            raise Refusal("No roadmap on file.", "not_found")
        # Only flag explicit, later contradictions. Never rewrite a milestone from prose.
        for entry in self.entries:
            if entry["student_id"] != sid or entry["date"] <= plan["updated_at"]:
                continue
            for goal in plan["goals"]:
                for item in goal["milestones"]:
                    phrase = f"'{item['title']}' is still pending"
                    if item["status"] == "done" and phrase.casefold() in entry["text"].casefold():
                        raise Refusal(
                            f"{item['title']} is marked done but a later log says pending. "
                            "Confirm with the coach.",
                            "needs_clarification",
                        )
        return plan

    def list_sessions(self, sid, status):
        rows = []
        for row in self.sessions.values():
            if row["student_id"] != sid:
                continue
            start = datetime.fromisoformat(row["start"])
            if status == "upcoming" and (start <= self.now or row["status"] != "scheduled"):
                continue
            if status == "past" and start >= self.now:
                continue
            rows.append(session_view(row))
        return {"sessions": sorted(rows, key=lambda r: datetime.fromisoformat(r["start"]))}

    def move(self, row, value):
        sid = row["student_id"]
        if self.students[sid]["status"] != "active" or row["status"] != "scheduled":
            raise Refusal("Only scheduled sessions for active students can move.")
        old = datetime.fromisoformat(row["start"])
        if old < self.now + timedelta(hours=12):
            raise Refusal("The original session requires at least 12 hours' notice.")
        if not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-]\d\d:[0-5]\d)", value
        ):
            raise Refusal("Give an ISO timestamp including Z or a UTC offset.")
        start = datetime.fromisoformat(value).astimezone(self.zone)
        if start <= self.now or start == old:
            raise Refusal("Choose a different future time.")
        if self.moves.get((sid, self.now.strftime("%Y-%m")), 0) >= 3:
            raise Refusal("Monthly reschedule limit reached.")
        end = start + timedelta(minutes=row["duration_min"])
        # F016 specifies this winter's closure, with no stated annual recurrence.
        closed = datetime(2026, 12, 30, tzinfo=self.zone)
        if start < closed + timedelta(days=5) and end > closed:
            raise Refusal("Winter break runs from 30 December through 3 January IST.")
        for other in self.sessions.values():
            if other is row or other["status"] != "scheduled":
                continue
            if other["student_id"] != sid and other["mentor_id"] != row["mentor_id"]:
                continue
            when = datetime.fromisoformat(other["start"])
            if start < when + timedelta(minutes=other["duration_min"]) and when < end:
                raise Refusal("That slot is unavailable. Choose another time.")
        return dict(session_view(row), start=start.isoformat())
