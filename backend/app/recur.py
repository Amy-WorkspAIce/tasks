"""Recurring tasks: the rule, the next date, and the words for both.

A rule is a small dict, stored as JSON on the task:

    {"unit": "day" | "week" | "month" | "year", "every": 1,
     "days": [0, 4],      # weeks only: Monday=0 ... Sunday=6 (empty: the due date's weekday)
     "monthday": 31,      # months only: the day of the month (past the month's end: its last day)
     "from": "due" | "done"}

"due" (on schedule) counts from the due date and skips occurrences already in the past;
"done" (after completion) counts from the day the task was finished.
"""

import calendar
import datetime as dt
import re

UNITS = ("day", "week", "month", "year")
DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class RepeatError(ValueError):
    pass


def normalize(rule) -> dict | None:
    """A clean rule from a dict or words ("every monday"); None clears it."""
    if rule in (None, "", {}, "none", "never"):
        return None
    if isinstance(rule, str):
        parsed, rest = parse(rule)
        if parsed is None or rest.strip():
            raise RepeatError(
                f'"{rule}" isn\'t a repeat rule. Try: daily, weekdays, every monday, '
                "every 2 weeks, "
                "every month on the 1st, yearly, every 3 days after done."
            )
        return parsed
    if not isinstance(rule, dict):
        raise RepeatError("repeat is words (every monday) or a rule object.")
    unit = rule.get("unit")
    if unit not in UNITS:
        raise RepeatError(f"repeat unit is one of: {', '.join(UNITS)}.")
    try:
        every = int(rule.get("every") or 1)
    except (TypeError, ValueError) as exc:
        raise RepeatError("repeat every is a whole number.") from exc
    if not 1 <= every <= 365:
        raise RepeatError("repeat every is between 1 and 365.")
    out: dict = {
        "unit": unit,
        "every": every,
        "from": "done" if rule.get("from") == "done" else "due",
    }
    if unit == "week" and rule.get("days"):
        days = sorted(
            {int(d) for d in rule["days"] if str(d).lstrip("-").isdigit() and 0 <= int(d) <= 6}
        )
        if days:
            out["days"] = days
    if unit == "month" and rule.get("monthday"):
        md = int(rule["monthday"])
        if not 1 <= md <= 31:
            raise RepeatError("monthday is 1-31 (31 means the last day).")
        out["monthday"] = md
    return out


def _add_months(d: dt.date, months: int, day: int | None = None) -> dt.date:
    m = d.month - 1 + months
    year, month = d.year + m // 12, m % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return dt.date(year, month, min(day or d.day, last))


def step(rule: dict, base: dt.date) -> dt.date:
    """The first occurrence after ``base``."""
    unit, every = rule["unit"], rule.get("every", 1)
    if unit == "day":
        return base + dt.timedelta(days=every)
    if unit == "week":
        days = rule.get("days")
        if not days:
            return base + dt.timedelta(weeks=every)
        later = [d for d in days if d > base.weekday()]
        if later:  # another chosen day in the same week
            return base + dt.timedelta(days=later[0] - base.weekday())
        monday = base - dt.timedelta(days=base.weekday())
        return monday + dt.timedelta(weeks=every, days=days[0])
    if unit == "month":
        return _add_months(base, every, rule.get("monthday"))
    return _add_months(base, 12 * every)


def next_due(rule: dict, due: dt.date | None, done_on: dt.date, today: dt.date) -> dt.date:
    """When the next occurrence is due, once the current one is finished on ``done_on``."""
    if rule.get("from") == "done" or due is None:
        return step(rule, done_on)
    nxt = step(rule, due)
    for _ in range(2000):  # on schedule: skip the ones already past
        if nxt > today:
            break
        nxt = step(rule, nxt)
    return nxt


def describe(rule: dict | None) -> str:
    if not rule:
        return ""
    unit, every = rule["unit"], rule.get("every", 1)
    if unit == "week" and rule.get("days") == [0, 1, 2, 3, 4] and every == 1:
        text = "every weekday"
    elif unit == "week" and rule.get("days"):
        names = [DAY_NAMES[d].capitalize() for d in rule["days"]]
        days = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        text = f"every {days}" if every == 1 else f"every {every} weeks on {days}"
    elif unit == "month" and rule.get("monthday"):
        md = rule["monthday"]
        day = "the last day" if md == 31 else f"the {_ordinal(md)}"
        text = f"every month on {day}" if every == 1 else f"every {every} months on {day}"
    else:
        names = {"day": "day", "week": "week", "month": "month", "year": "year"}
        text = f"every {names[unit]}" if every == 1 else f"every {every} {names[unit]}s"
    return text + (" after done" if rule.get("from") == "done" else "")


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


_DAY = r"(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:day|nesday|sday|urday)?"
PATTERN = re.compile(
    r"\b(?:"
    r"(?P<daily>daily|every ?day)"
    r"|(?P<weekdays>weekdays|every ?weekday)"
    r"|(?P<simple>weekly|monthly|yearly|annually)"
    r"|every (?P<n>\d{1,3}) (?P<unit>day|week|month|year)s?"
    rf"|every (?P<days>{_DAY}(?:(?:\s*,\s*|\s+and\s+|\s+){_DAY})*)"
    r"|every (?P<one>week|month|year)"
    r"(?: on the (?P<md>\d{1,2})(?:st|nd|rd|th)?| on the (?P<last>last) day)?"
    r")(?P<after>\s+after (?:done|completion|completing))?\b",
    re.I,
)


def parse(text: str) -> tuple[dict | None, str]:
    """(the first repeat phrase in the text as a rule, the text without it)."""
    m = PATTERN.search(text)
    if not m:
        return None, text
    rule: dict
    if m["daily"]:
        rule = {"unit": "day", "every": 1}
    elif m["weekdays"]:
        rule = {"unit": "week", "every": 1, "days": [0, 1, 2, 3, 4]}
    elif m["simple"]:
        word = m["simple"].lower()
        rule = {"unit": {"weekly": "week", "monthly": "month"}.get(word, "year"), "every": 1}
    elif m["n"]:
        rule = {"unit": m["unit"].lower(), "every": int(m["n"])}
    elif m["days"]:
        found = re.findall(_DAY, m["days"], re.I)
        days = sorted({[d[:3] for d in DAY_NAMES].index(x[:3].lower()) for x in found})
        rule = {"unit": "week", "every": 1, "days": days}
    else:
        rule = {"unit": m["one"].lower(), "every": 1}
        if m["md"]:
            rule["monthday"] = min(31, max(1, int(m["md"])))
            rule["unit"] = "month"
        elif m["last"]:
            rule["monthday"] = 31
            rule["unit"] = "month"
    rule["from"] = "done" if m["after"] else "due"
    return normalize(rule), text[: m.start()] + text[m.end() :]


def first_due(rule: dict, today: dt.date) -> dt.date:
    """A due date for a new repeating task that has none: today if it fits the rule, else the
    first matching day after it."""
    if rule["unit"] == "week" and rule.get("days") and today.weekday() not in rule["days"]:
        return step({**rule, "every": 1}, today)
    if rule["unit"] == "month" and rule.get("monthday"):
        this = _add_months(today, 0, rule["monthday"])
        return this if this >= today else _add_months(today, 1, rule["monthday"])
    return today
