"""Quick add: one line of text becomes a task, like in todo apps.

    "Call the bank tomorrow !high #finance @me +HOME"

``!urgent|!high|!medium|!low`` sets the priority, ``#word`` adds a label, ``@name`` assigns,
``+KEY`` picks the project, and a date anywhere sets the due date: today, tomorrow, a weekday
(next friday), "in 3 days", "next week", "dec 5", "5 dec" or 2026-12-05. What's left is the
title.
"""

import datetime as dt
import re

PRIORITIES = {"urgent": "urgent", "high": "high", "medium": "medium", "med": "medium",
              "low": "low", "1": "urgent", "2": "high", "3": "medium", "4": "low"}  # fmt: skip
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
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
            return today + dt.timedelta(days=7 - today.weekday())  # next Monday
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


def parse(text: str, today: dt.date | None = None) -> dict:
    """The parts of a quick-add line: title, priority, labels, assignee, project, due."""
    today = today or dt.date.today()
    out: dict = {"labels": []}
    rest = text

    def take(pattern: str, handle) -> None:
        nonlocal rest

        def sub(m: re.Match) -> str:
            return "" if handle(m) else m[0]

        rest = re.sub(pattern, sub, rest)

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

    take(r"(?<!\S)!(\w+)", prio)
    take(r"(?<!\S)#([\w-]{1,40})", label)
    take(r"(?<!\S)@([\w.-]{1,40})", who)
    take(r"(?<!\S)\+([A-Za-z][A-Za-z0-9]{0,9})\b", project)
    due, rest = parse_date(rest, today)
    if due:
        out["due"] = due.isoformat()
    out["title"] = re.sub(r"\s+", " ", rest).strip(" -,") or text.strip()
    return out
