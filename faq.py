"""Curated topic vocabulary for the small supplied corpus. No nearest-match fallback."""

import re

TOPICS = {
    "alcovia programme": r"what is (?:the )?(?:alcovia|program(?:me)?)(?: program(?:me)?)?$|about alcovia|age group|eligible|how old|program(?:me)? duration|^alcovia$|how long.*program(?:me)?$",
    "reschedule": r"reschedul\w*|(?:move|shift|change) (?:my |a |the )?session|notice period|move (?:my |a )?mentor session|session.*(?:move|shift)",
    "refund": r"refund\w*|money back",
    "mentor session": r"(?:how long|duration|length|minutes?).*(?:sessions?|check.ins?)|(?:sessions?|check.ins?).*(?:last|duration|length|minutes?|how long)",
    "misses": r"miss(?:ed|es|ing)?.*session|session.*miss(?:ed|es|ing)?|no show",
    "contact": r"(?:contact|reach|message|talk to|connect with).*coach|coach.*(?:contact|reply|respond)",
    "report": r"reports?|parent.*(?:updates?|progress)|progress updates?",
    "download": r"download.*app|install.*app|app (?:link|download)|^download$",
    "workshops": r"workshops?",
    "change my mentor": r"(?:change|switch|replace|new|different|swap).*mentors?|mentor (?:change|switch|replacement)",
    "paused": r"paus\w*|put .*on hold|freeze",
    "roadmap": r"road ?maps?|milestones?",
    "tracked": r"track\w*.*progress|progress.*track\w*|^progress$",
    "payment": r"payment methods?|^payments?$|pay (?:by|using|with|in)|how (?:do|can) (?:i|we) pay|upi|instal+ments?|net banking",
    "sibling": r"siblings?.*(?:discount|off|fee)|discount.*sibling|second child|family discount|^siblings?$",
    "winter": r"winter (?:break|holidays?|vacation)|holiday break|christmas|new year|^winter$",
    "protected": r"privacy|data protection|student data|(?:see|access) (?:my|student) (?:data|information)|data.*protected",
    "retention": r"retention discounts?|renewal discounts?|coach.*discount|discount.*coach",
    "escalation": r"escalation\w*|sla",
    "whatsapp": r"whats ?app|support hours|support timings",
    "certificate": r"certificat\w*|portfolio",
    "university": r"university|universities|college applications?|admissions?",
}


def normalize(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def search(rows, role, query):
    latest = {}
    for row in sorted(rows, key=lambda x: x["updated_at"]):
        if row["audience"] == "all" or (row["audience"] == "internal" and role == "coach"):
            latest[normalize(row["question"])] = row
    q = normalize(query)
    if q in latest:
        return [latest[q]]
    for topic, pattern in TOPICS.items():
        if re.search(r"\b(?:" + pattern + r")\b", q):
            return [row for question, row in latest.items() if topic in question]
    return []
