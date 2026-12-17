"""One source for discovery and runtime argument validation."""

import re


class Refusal(Exception):
    def __init__(self, message, code="invalid_request"):
        self.error = {"code": code, "message": message}


def field(description, **rules):
    return dict(type="string", minLength=1, pattern=r"\S", description=description, **rules)


student = field("Exact student_id returned by list_students. Never infer from a name.")
day = field("Inclusive IST calendar day, YYYY-MM-DD.", format="date")
tools = {}


def register(tool_name, description, required=(), **properties):
    tools[tool_name] = {
        "name": tool_name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(required),
            "additionalProperties": False,
        },
    }


register(
    "list_students",
    "Find accessible students before using an ID. Name matches substrings. "
    "On forbidden, stop and check the signed-in account. On not_found, refresh IDs. Ask which student if several match. Never choose the first automatically.",
    name=field("Part or all of a name, case insensitive."),
)
register(
    "get_roadmap",
    "Read dated goals and milestones. On needs_clarification the records "
    "conflict. Ask the coach to verify completion.",
    ["student_id"],
    student_id=student,
)
register(
    "list_sessions",
    "Find session IDs and family summaries in chronological order. "
    "Omit status for all, including cancellations. Upcoming excludes cancellations.",
    ["student_id"],
    student_id=student,
    status=field("Time window relative to the programme clock.", enum=["past", "upcoming"]),
)
register(
    "get_progress",
    "Read dated observations, earliest first. Missing bounds are open. "
    "An empty list means no recorded evidence in this range.",
    ["student_id"],
    student_id=student,
    **{"from": day, "to": day},
)
register(
    "search_faqs",
    "Look up current programme policy by topic. Ask one question at a time. "
    "No results means no supported answer. Do not invent a policy.",
    ["query"],
    query=field("Specific topic or question, e.g. refund window."),
)
register(
    "reschedule_session",
    "Move one confirmed upcoming booking. Check the ID with list_sessions. "
    "Requires 12 hours' notice, at most three moves per student per month. "
    "If invalid_request, ask for a different time or contact the coach.",
    ["session_id", "new_datetime"],
    session_id=field("Exact existing session ID."),
    new_datetime=field("ISO 8601 timestamp with explicit offset or Z.", format="date-time"),
)
register(
    "escalate_to_coach",
    "Create a task for the assigned coach when intervention is requested. "
    "Include the issue and requested outcome. Do not retry a successful task.",
    ["student_id", "reason", "summary"],
    student_id=student,
    reason=field("Issue category, e.g. mentor_change."),
    summary=field("Factual handoff for the coach."),
)
register(
    "log_feedback",
    "Record a comment or complaint once. This does not create a coach task.",
    ["student_id", "text"],
    student_id=student,
    text=field("Feedback in the caller's words."),
)


def validate(name, args):
    if name not in tools:
        raise Refusal("Unknown tool.", "not_found")
    schema = tools[name]["parameters"]
    if not isinstance(args, dict) or args.keys() - schema["properties"].keys():
        raise Refusal("Supply an object with only the documented arguments.")
    for key in schema["required"]:
        if key not in args:
            if key in ("student_id", "session_id"):
                raise Refusal(f"Confirm the {key} before proceeding.", "needs_clarification")
            raise Refusal(f"Missing {key}.")
    for key, value in args.items():
        spec = schema["properties"][key]
        if not isinstance(value, str) or not re.search(spec["pattern"], value):
            raise Refusal(f"Provide nonblank text for {key}.")
        if "enum" in spec and value not in spec["enum"]:
            raise Refusal(f"Unsupported {key}.")
