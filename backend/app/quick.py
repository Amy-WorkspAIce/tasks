"""Quick add: one line of text becomes a task, like in todo apps.

    "Call the bank tomorrow !high #finance @me +HOME"

``!urgent|!high|!medium|!low`` sets the priority, ``#word`` adds a label, ``@name`` assigns,
``+KEY`` picks the project, ``/Name`` a section in it (AMY-92), and a date anywhere sets the
due date: today, tomorrow, a weekday (next friday), "in 3 days", "next week", "dec 5",
"5 dec" or 2026-12-05. "every monday", "daily", "every 2 weeks", "every month on the 1st"
make it repeat (see app.recur), and "remind 9am" / "at 3pm" sets a reminder. "start monday"
(or "starts dec 5") sets the start date, and "someday" parks the task without a date. What's
left is the title.

With ``with_tokens``, ``tokens`` lists each part that was understood, with the words it came
from, so a live preview can show it as a chip and take it back out of the text (AMY-96).
"""

import datetime as dt
import re

from app import recur

PRIORITIES = {"urgent": "urgent", "high": "high", "medium": "medium", "med": "medium",
              "low": "low", "1": "urgent", "2": "high", "3": "medium", "4": "low"}  # fmt: skip
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DUE_WEEKDAY = re.compile(
    r"\b(?:due|by)(?:\s+on)?\s+(?:next\s+)?(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\b", re.I
)
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]

_WD = r"(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:day|nesday|sday|urday)?"
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
DATE_PATTERNS = [
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(r"\b(today|tonight|tomorrow|tmrw|tmr)\b", re.I),
    re.compile(r"\bin (\d{1,3}) (day|days|week|weeks)\b", re.I),
    re.compile(r"\bnext (week|month)\b", re.I),
    re.compile(rf"\b(?:next |on |this )?{_WD}\b", re.I),
    re.compile(rf"\b{_MON} (\d{{1,2}})\b", re.I),
    re.compile(rf"\b(\d{{1,2}}) {_MON}\b", re.I),
]


def _weekday(token: str) -> int:
    t = token.lower()[:3]
    return [w[:3] for w in WEEKDAYS].index(t)


def _month(token: str) -> int:
    return MONTHS.index(token.lower()[:3]) + 1


def parse_date(text: str, today: dt.date) -> tuple[dt.date | None, str]:
    """(the first date found, the text without it)."""
    for i, pat in enumerate(DATE_PATTERNS):
        m = pat.search(text)
        if not m:
            continue
        try:
            d = _date(i, m, today)
        except ValueError:
            continue
        if d is not None:
            return d, (text[: m.start()] + text[m.end() :])
    return None, text


def _date(kind: int, m: re.Match, today: dt.date) -> dt.date | None:
    if kind == 0:
        return dt.date(int(m[1]), int(m[2]), int(m[3]))
    if kind == 1:
        return today if m[1].lower() in ("today", "tonight") else today + dt.timedelta(days=1)
    if kind == 2:
        n = int(m[1])
        return today + dt.timedelta(days=n * (7 if m[2].lower().startswith("week") else 1))
    if kind == 3:
        if m[1].lower() == "week":
            return today + dt.timedelta(days=7 - today.weekday())
        month = today.month % 12 + 1
        return dt.date(today.year + (today.month == 12), month, 1)
    if kind == 4:
        wd = _weekday(m[1])
        ahead = (wd - today.weekday()) % 7 or 7
        if m[0].lower().startswith("next ") and ahead < 7 and (wd - today.weekday()) % 7 == 0:
            ahead = 7
        return today + dt.timedelta(days=ahead)
    if kind in (5, 6):
        mon, day = (m[1], m[2]) if kind == 5 else (m[2], m[1])
        d = dt.date(today.year, _month(mon), int(day))
        return d if d >= today else d.replace(year=today.year + 1)
    return None


START = re.compile(r"\bstart(?:s|ing)?(?:\s+on)?\s+", re.I)
DUE = re.compile(r"\b(?:due|by)(?:\s+on)?\s+", re.I)
SOMEDAY = re.compile(r"(?<!\S)someday\b", re.I)


def parse_start(text: str, today: dt.date, word: re.Pattern = START) -> tuple[dt.date | None, str]:
    """("start monday" / "starts dec 5" as a date, the text without it)."""
    for m in word.finditer(text):
        after = text[m.end() :]
        for i, pat in enumerate(DATE_PATTERNS):
            d = pat.match(after)
            if not d:
                continue
            try:
                day = _date(i, d, today)
            except ValueError:
                continue
            if day is not None:
                return day, text[: m.start()] + after[d.end() :]
    return None, text


REMIND = re.compile(
    r"\b(?:remind(?: me)?(?: at)?\s+(?P<h1>\d{1,2})(?::(?P<m1>\d{2}))?\s*(?P<p1>am|pm)?"
    r"|at\s+(?P<h2>\d{1,2})(?::(?P<m2>\d{2})\s*(?P<p2>am|pm)?|\s*(?P<p3>am|pm)))\b",
    re.I,
)


RELATIVE = re.compile(
    r"\bremind(?: me)?\s+(?:(?P<n>\d{1,3})\s*(?P<u>m|mins?|minutes?|h|hrs?|hours?|d|days?|w|weeks?)"
    r"\s+before(?:\s+(?:the\s+)?(?P<of>due|start)(?:\s+date)?)?|(?:at|on)\s+(?:the\s+)?start)\b",
    re.I,
)
UNITS = {"m": 1, "h": 60, "d": 1440, "w": 10080}


def parse_relative(text: str) -> tuple[list[dict], str]:
    """("remind 1h before", "remind 2 days before start", "remind at start") as reminders
    that move with the dates (AMY-105), and the text without them."""
    found: list[dict] = []

    def take(m: re.Match) -> str:
        if m["n"]:
            found.append({"before": int(m["n"]) * UNITS[m["u"][0].lower()],
                          "of": (m["of"] or "due").lower()})  # fmt: skip
        else:
            found.append({"before": 0, "of": "start"})
        return ""

    return found, RELATIVE.sub(take, text)


def parse_time(text: str) -> tuple[dt.time | None, str]:
    """("remind 9am" / "at 3pm" / "at 15:30" as a time, the text without it)."""
    m = REMIND.search(text)
    if not m:
        return None, text
    hour = int(m["h1"] or m["h2"])
    minute = int(m["m1"] or m["m2"] or 0)
    ampm = (m["p1"] or m["p2"] or m["p3"] or "").lower()
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None, text
    return dt.time(hour, minute), text[: m.start()] + text[m.end() :]


def _cut(before: str, after: str) -> str:
    """The words one parse step took out of ``before``."""
    i = 0
    while i < min(len(before), len(after)) and before[i] == after[i]:
        i += 1
    j = 0
    while j < min(len(before), len(after)) - i and before[-1 - j] == after[-1 - j]:
        j += 1
    return before[i : len(before) - j].strip()


def parse(
    text: str,
    today: dt.date | None = None,
    now: dt.datetime | None = None,
    with_tokens: bool = False,
) -> dict:
    """The parts of a quick-add line: title, priority, labels, assignee, project, section,
    start, due, repeat, reminder, someday (and, ``with_tokens``, the words each came from)."""
    now = now or dt.datetime.now()
    today = today or now.date()
    out: dict = {"labels": []}
    tokens: list[dict] = []
    rest = text

    def take(pattern: str, handle, field: str) -> None:
        nonlocal rest

        def sub(m: re.Match) -> str:
            if handle(m):
                tokens.append({"field": field, "text": m[0].strip(), "value": m[1]})
                return ""
            return m[0]

        rest = re.sub(pattern, sub, rest)

    def step(field: str, before: str, after: str, value) -> None:
        if value is not None and value is not False:
            tokens.append({"field": field, "text": _cut(before, after), "value": value})

    def prio(m: re.Match) -> bool:
        p = PRIORITIES.get(m[1].lower())
        if p:
            out["priority"] = p
        return bool(p)

    def label(m: re.Match) -> bool:
        if m[1].lower() not in out["labels"]:
            out["labels"].append(m[1].lower())
        return True

    def who(m: re.Match) -> bool:
        out["assignee"] = m[1].lower() if m[1].lower() in ("me", "amy") else m[1]
        return True

    def project(m: re.Match) -> bool:
        out["project"] = m[1].upper()
        return True

    def section(m: re.Match) -> bool:
        out["section"] = m[1].replace("_", " ")
        return True

    take(r"(?<!\S)!(\w+)", prio, "priority")
    take(r"(?<!\S)#([\w-]{1,40})", label, "label")
    take(r"(?<!\S)@([\w.-]{1,40})", who, "assignee")
    take(r"(?<!\S)\+([A-Za-z][A-Za-z0-9]{0,9})\b", project, "project")
    take(r"(?<!\S)/([A-Za-z][\w-]{0,40})", section, "section")
    before = rest
    rule, rest = recur.parse(rest)
    step("repeat", before, rest, recur.describe(rule) if rule else None)
    before = rest
    relative, rest = parse_relative(rest)
    if relative:
        out["reminders"] = relative
    step("remind", before, rest, _cut(before, rest) if relative else None)
    before = rest
    at, rest = parse_time(rest)
    step("remind", before, rest, at.strftime("%H:%M") if at else None)
    before = rest
    start, rest = parse_start(rest, today)
    step("start", before, rest, start.isoformat() if start else None)
    if SOMEDAY.search(rest):
        out["someday"] = True
        tokens.append({"field": "someday", "text": SOMEDAY.search(rest)[0], "value": True})
        rest = SOMEDAY.sub("", rest)
    before = rest
    due, rest = parse_start(rest, today, DUE)
    if due is None:
        due, rest = parse_date(rest, today)
    step("due", before, rest, due.isoformat() if due else None)
    if start and due and due < start and DUE_WEEKDAY.search(text):
        due += dt.timedelta(days=7 * -(-(start - due).days // 7))
    if rule:
        out["repeat"] = rule
        due = due or recur.first_due(rule, today)
    if at:
        day = due or today
        if due is None and dt.datetime.combine(day, at) <= now:
            day = today + dt.timedelta(days=1)
        out["remind_at"] = dt.datetime.combine(day, at).strftime("%Y-%m-%dT%H:%M")
    if due:
        out["due"] = due.isoformat()
    if start:
        out["start"] = start.isoformat()
    out["title"] = re.sub(r"\s+", " ", rest).strip(" -,") or text.strip()
    if with_tokens:
        out["tokens"] = tokens
    return out
