"""Smart views, saved filters and reusable lists (AMY-94, AMY-101, AMY-102).

**Smart views** look across every list and project the person can see. "Yours" means every
task in a list plus the project tasks assigned to you (or, for ``who="amy"``, Amy's):

- **today**: overdue, due today, started (start date reached), in progress, or planned for
  today; "This evening" holds what you moved there.
- **upcoming**: an agenda by day (due and start dates, plus the next occurrences of repeating
  tasks) for the coming weeks.
- **anytime**: everything open you can start now. **someday**: parked tasks.
- **logbook**: finished tasks, newest first.

Planning for today and the evening is per person (``task_plans``), so putting a team task in
*your* Today changes nothing for anyone else.

**Saved filters** use a small query language (see ``parse``): terms joined by ``&`` (and) or
``|`` (or), each one negatable with ``-`` or ``not``. Without a word about being done, a filter
shows open tasks only.

**Reusable lists**: tick everything off a list and "uncheck all" starts it again; a list can be
saved as a list template (titles, labels, checklists, subtasks) and new lists made from it. A
few built-in templates come with the app.
"""

import datetime as dt
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app import recur
from app.db import Database, new_id
from app.quick import parse_date
from app.service import PRIORITIES, Tracker, TrackerError
from app.timeline import STALE_BLOCK_DAYS, blocked_days

SCHEMA = """
CREATE TABLE IF NOT EXISTS task_plans (
    username TEXT NOT NULL COLLATE NOCASE,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    evening INTEGER NOT NULL DEFAULT 0,
    ord REAL,
    only_order INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (username, task_id)
);
CREATE TABLE IF NOT EXISTS filters (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL COLLATE NOCASE,
    name TEXT NOT NULL,
    query TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 1,
    sort TEXT NOT NULL DEFAULT '',
    grp TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS filters_by_owner ON filters(owner);
CREATE TABLE IF NOT EXISTS list_templates (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL COLLATE NOCASE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    items TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""

NEW_COLUMNS = [
    ("task_plans", "ord", "REAL"),
    ("task_plans", "only_order", "INTEGER NOT NULL DEFAULT 0"),
    ("filters", "sort", "TEXT NOT NULL DEFAULT ''"),
    ("filters", "grp", "TEXT NOT NULL DEFAULT ''"),
]
SORTS = {"due": "due date", "priority": "priority", "created": "newest first",
         "updated": "last changed", "title": "title", "blocked": "blocked longest"}  # fmt: skip
GROUPS = {"list": "list or project", "due": "due day", "assignee": "assignee",
          "priority": "priority"}  # fmt: skip
VIEWS = ("today", "upcoming", "anytime", "someday", "logbook")
COLORS = ("", "magenta", "cyan", "violet", "amber", "green", "red")
PRIORITY_CODES = {"p1": "urgent", "p2": "high", "p3": "medium", "p4": "low"}
MAX_ITEMS = 300


def _item(title: str, *children: str, labels: list[str] | None = None) -> dict:
    return {"title": title, "labels": labels or [], "children": [_item(c) for c in children]}


BUILT_IN = [
    {
        "id": "builtin-groceries", "name": "Weekly groceries",
        "description": "The usual shop. Tick things off, then uncheck all for next week.",
        "items": [_item(t) for t in ("Milk", "Bread", "Eggs", "Fruit", "Vegetables", "Coffee",
                                     "Rice or pasta", "Cleaning things")],
    },
    {
        "id": "builtin-packing", "name": "Packing for a trip",
        "description": "Clothes, papers and chargers, so nothing is left behind.",
        "items": [
            _item("Papers", "Passport or ID", "Tickets", "Bank card and some cash"),
            _item("Clothes", "Tops", "Trousers", "Underwear and socks", "Sleepwear", "A jacket"),
            _item("Toiletries", "Toothbrush and paste", "Shampoo", "Medicines"),
            _item("Tech", "Phone charger", "Headphones", "Travel adapter"),
            _item("Before leaving", "Water the plants", "Take out the bins", "Lock up"),
        ],
    },
    {
        "id": "builtin-morning", "name": "Morning routine",
        "description": "A short routine to tick through each morning.",
        "items": [_item(t) for t in ("Drink a glass of water", "Stretch for 5 minutes",
                                     "Check today's plan", "Tidy the desk")],
    },
    {
        "id": "builtin-moving", "name": "Moving house",
        "description": "The jobs before, on and after moving day.",
        "items": [
            _item("Before", "Book the movers or a van", "Get boxes", "Tell the bank and employer "
                  "the new address", "Set up internet at the new place"),
            _item("Moving day", "Read the meters", "Check every room is empty", "Hand in keys"),
            _item("After", "Register at the new address", "Update the address with deliveries"),
        ],
    },
]  # fmt: skip


@dataclass
class Ctx:
    today: dt.date
    me: str
    projects: dict
    plans: dict
    order: dict = field(default_factory=dict)
    forms: dict = field(default_factory=dict)


Pred = Callable[[dict, Ctx], bool]


class QueryError(ValueError):
    pass


def _date_expr(text: str, today: dt.date) -> dt.date:
    s = text.strip().lower()
    if not s:
        raise QueryError("A date is missing after the comparison.")
    words = {"yesterday": -1, "last week": -7, "this week": 6 - today.weekday(), "next week": 7,
             "next month": 30, "last month": -30}  # fmt: skip
    if s in words:
        return today + dt.timedelta(days=words[s])
    m = re.fullmatch(r"(\d{1,3}) (day|days|week|weeks) ago", s)
    if m:
        n = int(m[1]) * (7 if m[2].startswith("week") else 1)
        return today - dt.timedelta(days=n)
    d, rest = parse_date(s, today)
    if d is None or rest.strip():
        raise QueryError(f'"{text.strip()}" isn\'t a date I know (try today, friday, dec 5, '
                         "in 3 days, next week or 2027-01-31).")  # fmt: skip
    return d


OPS = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b,
       ">=": lambda a, b: a >= b, "=": lambda a, b: a == b}  # fmt: skip
OP_WORDS = {"<": "before", "<=": "on or before", ">": "after", ">=": "on or after", "=": "on"}


def _done(t: dict) -> bool:
    return bool(t.get("done_at"))


def _startable(t: dict, c: Ctx) -> bool:
    return not t.get("someday") and (not t.get("start") or t["start"] <= c.today.isoformat())


def _project_match(t: dict, ctx: Ctx, name: str) -> bool:
    p = ctx.projects.get(t["project_id"]) or {}
    n = name.lower()
    return (t.get("project_key") or "").lower() == n or n in (p.get("name") or "").lower()


def _atom(term: str, today: dt.date) -> tuple[Pred, str, bool]:
    """One condition: (test, how to say it, whether it is about being done)."""
    s = term.strip()
    low = s.lower()
    m = re.fullmatch(r"(due|start|starts|created|done)\s*(<=|>=|<|>|=)\s*(.+)", low)
    if m:
        field, op, d = m[1].rstrip("s") if m[1] == "starts" else m[1], m[2], _date_expr(m[3], today)
        iso = d.isoformat()

        def by_date(t: dict, _c: Ctx, field=field, op=op, iso=iso) -> bool:
            if field in ("created", "done"):
                ts = t.get(f"{field}_at")
                v = dt.date.fromtimestamp(ts).isoformat() if ts else None
            else:
                v = t.get(field)
            return v is not None and OPS[op](v, iso)

        label = {"due": "due", "start": "starts", "created": "created", "done": "finished"}[field]
        return by_date, f"{label} {OP_WORDS[op]} {d:%b} {d.day}", field == "done"
    if low in ("done", "finished", "completed"):
        return lambda t, c: _done(t), "finished", True
    if low in ("open", "!done", "not done", "undone"):
        return lambda t, c: not _done(t), "not finished", True
    if low in ("overdue", "due:overdue"):
        return (lambda t, c: bool(t.get("due")) and t["due"] < c.today.isoformat()
                and not _done(t)), "overdue", False  # fmt: skip
    if low in ("due:today", "today"):
        return lambda t, c: t.get("due") == c.today.isoformat(), "due today", False
    if low in ("no date", "nodate", "no dates"):
        return lambda t, c: not t.get("due") and not t.get("start"), "no date", False
    if low in ("no due", "due:none"):
        return lambda t, c: not t.get("due"), "no due date", False
    if low == "someday":
        return lambda t, c: bool(t.get("someday")), "someday", False
    if low == "blocked":
        return lambda t, c: bool(t.get("blocked")), "blocked", False
    m = re.fullmatch(r"(?:blocked\s*(>=|>)\s*(\d+)\s*(?:d|days?)?|stuck)", low)
    if m:
        op, n = (m[1], int(m[2])) if m[1] else (">=", STALE_BLOCK_DAYS)
        least = n + (1 if op == ">" else 0)

        def stuck(t: dict, _c: Ctx, least=least) -> bool:
            days = blocked_days(t)
            return days is not None and days >= least

        return stuck, f"blocked {least}+ days", False
    m = re.fullmatch(r"from:\s*form(?::\s*(.+))?", low)
    if m:
        name = (m[1] or "").strip().strip('"')

        def from_form(t: dict, c: Ctx, name=name) -> bool:
            form = c.forms.get(t["id"])
            return form is not None and (not name or name in form.lower())

        return from_form, f"from the form “{name}”" if name else "from a form", False
    if low in ("repeating", "repeats"):
        return lambda t, c: bool(t.get("repeat")), "repeating", False
    if low in ("available", "startable"):
        return _startable, "can start", False
    if low in PRIORITY_CODES:
        pr = PRIORITY_CODES[low]
        return lambda t, c, pr=pr: t.get("priority") == pr, f"{pr} priority", False
    if low.startswith("#") and len(low) > 1:
        lab = low[1:]
        return (
            lambda t, c, lab=lab: lab in [x.lower() for x in t.get("labels") or []],
            f"#{lab}",
            False,
        )
    if low.startswith("@") and len(low) > 1:
        low = "assigned:" + low[1:]
    m = re.fullmatch(r"(\w+):\s*(.+)", low)
    if m:
        key, val = m[1], m[2].strip().strip('"')
        if key in ("assigned", "assignee", "who"):
            if val in ("none", "nobody", "unassigned"):
                return lambda t, c: not t.get("assignee"), "unassigned", False
            return ((lambda t, c, v=val: (t.get("assignee") or "").lower()
                     == (c.me.lower() if v == "me" else v)),
                    "assigned to you" if val == "me" else f"assigned to {val}", False)  # fmt: skip
        if key in ("list", "project", "in"):
            return lambda t, c, v=val: _project_match(t, c, v), f"in {val}", False
        if key in ("priority", "p"):
            if val not in PRIORITIES:
                raise QueryError(f"priority is one of {', '.join(PRIORITIES)}.")
            return lambda t, c, v=val: t.get("priority") == v, f"{val} priority", False
        if key == "type":
            return lambda t, c, v=val: t.get("type") == v, f"type {val}", False
        if key == "status":
            return (lambda t, c, v=val: _status_name(t, c) == v
                    or _status_cat(t, c) == v, f"status {val}", val == "done")  # fmt: skip
        if key == "label":
            return (
                lambda t, c, v=val: v in [x.lower() for x in t.get("labels") or []],
                f"#{val}",
                False,
            )
        raise QueryError(
            f'"{key}:" isn\'t something I can filter by. Try list:, assigned:, priority:, type:, '
            "status: or label:."
        )
    if re.fullmatch(r"(due|start|starts|created|done)\b.*", low):
        raise QueryError(f'"{s}": compare a date like "due < next week" or "start >= today".')
    words = low.strip('"')
    return ((lambda t, c, w=words: w in (t.get("title") or "").lower()
             or w in (t.get("description") or "").lower()), f'"{words}"', False)  # fmt: skip


def _status_name(t: dict, c: Ctx) -> str:
    p = c.projects.get(t["project_id"]) or {}
    return next((s["name"].lower() for s in p.get("statuses", []) if s["id"] == t["status"]), "")


def _status_cat(t: dict, c: Ctx) -> str:
    p = c.projects.get(t["project_id"]) or {}
    return next((s["category"] for s in p.get("statuses", []) if s["id"] == t["status"]), "")


COMPOUND = re.compile(
    r"^((due|start|starts|created|done)\s*(<=|>=|<|>|=).*|blocked\s*(>=|>).*"
    r'|no dates?|no due|\w+:\s*".*"|".*")$',
    re.I,
)


def _term(term: str, today: dt.date) -> tuple[Pred, str, bool]:
    s = term.strip()
    neg = False
    if s.lower().startswith("not ") and s.lower() != "not done":
        neg, s = True, s[4:].strip()
    elif s.startswith("-") and len(s) > 1:
        neg, s = True, s[1:]
    words = _split_words(s)
    if len(words) > 1 and not COMPOUND.match(s) and s.lower() != "not done":
        return _all([_term(w, today) for w in words], neg)
    pred, text, about_done = _atom(s, today)
    if neg:
        return (lambda t, c, p=pred: not p(t, c)), f"not {text}", about_done
    return pred, text, about_done


def _split_words(s: str) -> list[str]:
    return re.findall(r'"[^"]*"|\S+', s)


def _all(parts: list[tuple[Pred, str, bool]], neg: bool) -> tuple[Pred, str, bool]:
    preds = [p for p, _, _ in parts]

    def both(t: dict, c: Ctx) -> bool:
        ok = all(p(t, c) for p in preds)
        return not ok if neg else ok

    text = " · ".join(x for _, x, _ in parts)
    return both, f"not ({text})" if neg else text, any(d for _, _, d in parts)


OPTION = re.compile(r"(?<![^\s&|])(sort|group):\s*([\w-]*)", re.I)


def options(query: str) -> tuple[str, str, str]:
    """``sort:due`` and ``group:list`` taken out of a filter: (the rest, sort, group)."""
    found = {"sort": "", "group": ""}

    def take(m: re.Match) -> str:
        key, val = m.group(1).lower(), m.group(2).lower()
        table = SORTS if key == "sort" else GROUPS
        if val not in table and val != "none":
            raise QueryError(f"{key}:{val} isn't known. Try {key}: {', '.join(table)} or none.")
        found[key] = "" if val == "none" else val
        return "\0"

    rest = OPTION.sub(take, query or "")
    rest = re.sub(r"\s*[&|]\s*\0|\0\s*[&|]\s*", " ", rest).replace("\0", " ").strip()
    return rest, found["sort"], found["group"]


def arrange(tasks: list[dict], sort: str) -> list[dict]:
    """Filter results in an order: list order (no sort), due date, priority, newest, last
    changed or title."""
    if sort == "due":
        return sorted(tasks, key=lambda t: (not t.get("due"), t.get("due") or ""))
    if sort == "priority":
        rank = {p: i for i, p in enumerate(PRIORITIES)}
        return sorted(tasks, key=lambda t: rank.get(t.get("priority") or "none", len(rank)))
    if sort in ("created", "updated"):
        return sorted(tasks, key=lambda t: -(t.get(f"{sort}_at") or 0))
    if sort == "blocked":
        return sorted(tasks, key=lambda t: (not t.get("blocked"), t.get("blocked_since") or 0))
    if sort == "title":
        return sorted(tasks, key=lambda t: (t.get("title") or "").lower())
    return tasks


def group_by(tasks: list[dict], group: str, order: dict[str, int] | None = None) -> list[dict]:
    """Filter results in groups: ``[{id, name, ids}]`` (empty when not grouped). Lists and
    projects come in the person's sidebar ``order`` (project id → place)."""
    if not group:
        return []
    out: dict[str, dict] = {}
    for t in tasks:
        if group == "list":
            gid, name = t["project_id"], t.get("project_name") or t.get("project_key") or ""
        elif group == "due":
            gid = t.get("due") or ""
            name = gid or "No due date"
        elif group == "assignee":
            gid = (t.get("assignee") or "").lower()
            name = t.get("assignee") or "Nobody"
        else:
            gid = t.get("priority") or "none"
            name = "No priority" if gid == "none" else gid.title()
        out.setdefault(gid, {"id": gid, "name": name, "ids": []})["ids"].append(t["id"])
    groups = list(out.values())
    if group == "due":
        groups.sort(key=lambda g: (not g["id"], g["id"]))
    elif group == "assignee":
        groups.sort(key=lambda g: (not g["id"], g["id"]))
    elif group == "priority":
        groups.sort(key=lambda g: PRIORITIES.index(g["id"]) if g["id"] in PRIORITIES else 99)
    elif group == "list" and order:
        groups.sort(key=lambda g: order.get(g["id"], len(order)))
    return groups


def parse(query: str, today: dt.date) -> tuple[Pred, str]:
    """A filter from its text: (test, a plain description). Raises QueryError."""
    q = options(query)[0]
    if not q:
        return (lambda t, c: not _done(t)), "all open tasks"
    if len(q) > 500:
        raise QueryError("A filter is at most 500 characters.")
    groups = []
    for alt in re.split(r"\s*\|\s*", q):
        terms = re.split(r"\s*&\s*", alt)
        if not all(x.strip() for x in terms):
            raise QueryError('Something is missing around "&" or "|".')
        groups.append(_all([_term(x, today) for x in terms], False))
    about_done = any(d for _, _, d in groups)
    preds = [p for p, _, _ in groups]

    def test(t: dict, c: Ctx) -> bool:
        if not about_done and _done(t):
            return False
        return any(p(t, c) for p in preds)

    text = " or ".join(x for _, x, _ in groups)
    return test, text if about_done else f"{text} (open tasks)"


class Smart:
    def __init__(self, db: Database, tracker: Tracker):
        self.db = db
        self.t = tracker
        with db.connect() as conn:
            conn.executescript(SCHEMA)
            for table, column, definition in NEW_COLUMNS:
                have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
                if column not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _today(self) -> dt.date:
        return dt.date.today()

    def _order(self) -> dict[str, int]:
        o = getattr(self.t, "organize", None)
        return {p["id"]: p["order"] for p in o.ordered(self.t.projects())} if o else {}

    def _ctx(self) -> Ctx:
        me = self.t.me()
        rows = self.db.rows(
            "SELECT task_id, day, evening, ord, only_order FROM task_plans WHERE username = ?",
            (me,),
        )
        plans = {r["task_id"]: {"day": r["day"], "evening": bool(r["evening"])}
                 for r in rows if not r["only_order"]}  # fmt: skip
        order = {r["task_id"]: r["ord"] for r in rows if r["ord"] is not None}
        projects = {p["id"]: p for p in self.t.projects()}
        tpl = getattr(self.t, "templates", None)
        forms = {k: v["form"] for k, v in tpl.origins().items()} if tpl else {}
        return Ctx(self._today(), me, projects, plans, order, forms)

    def _pool(self, ctx: Ctx, done: bool | None = False) -> list[dict]:
        ts = self.t.list_tasks(include_done=done is not False, limit=20_000)
        if done is True:
            ts = [t for t in ts if t.get("done_at")]
        for t in ts:
            t["plan"] = ctx.plans.get(t["id"])
        return ts

    def _yours(self, t: dict, ctx: Ctx, who: str) -> bool:
        a = (t.get("assignee") or "").lower()
        if who == "amy":
            return a == "amy"
        p = ctx.projects.get(t["project_id"])
        return bool(p and p.get("kind") == "list") or a in ("me", ctx.me.lower())

    def _cat(self, t: dict, ctx: Ctx) -> str:
        return _status_cat(t, ctx)

    def view(self, name: str, who: str = "me", days: int = 28) -> dict:
        if name not in VIEWS:
            raise TrackerError(f"No view {name!r}. Views: {', '.join(VIEWS)}.")
        if who not in ("me", "amy"):
            raise TrackerError('who is "me" or "amy".')
        ctx = self._ctx()
        today = ctx.today.isoformat()
        pool = [t for t in self._pool(ctx, True if name == "logbook" else False)
                if self._yours(t, ctx, who)]  # fmt: skip
        if name == "today":
            return {"view": name, "today": today, "groups": self._today_groups(pool, ctx)}
        if name == "upcoming":
            return {"view": name, "today": today, "days": self._upcoming(pool, ctx, days)}
        if name == "anytime":
            ready = [t for t in pool if not t.get("someday")
                     and (not t.get("start") or t["start"] <= today)]  # fmt: skip
            return {"view": name, "today": today, "tasks": ready}
        if name == "someday":
            return {"view": name, "today": today, "tasks": [t for t in pool if t.get("someday")]}
        pool.sort(key=lambda t: -(t.get("done_at") or 0))
        return {"view": name, "today": today, "tasks": pool[:500]}

    def _today_groups(self, pool: list[dict], ctx: Ctx) -> list[dict]:
        today = ctx.today.isoformat()
        overdue, now, evening, blocked, habits = [], [], [], [], []
        for t in pool:
            plan = t.get("plan")
            planned = plan and plan["day"] <= today
            if t.get("habit") and (not t.get("due") or t["due"] <= today):
                habits.append(t)
            elif plan and plan["evening"] and plan["day"] == today:
                evening.append(t)
            elif t.get("blocked") and not t.get("someday"):
                blocked.append(t)
            elif t.get("due") and t["due"] < today:
                overdue.append(t)
            elif (
                planned
                or t.get("due") == today
                or (t.get("start") and t["start"] <= today and not t.get("someday"))
                or self._cat(t, ctx) == "doing"
            ):
                now.append(t)
        overdue.sort(key=lambda t: t["due"])
        mine = ctx.order
        for part in (now, evening):
            part.sort(key=lambda t: (mine.get(t["id"]) is None, mine.get(t["id"]) or 0))
        return [
            {"id": "overdue", "name": "Overdue", "tasks": overdue},
            {"id": "today", "name": "Today", "tasks": now},
            {"id": "evening", "name": "This evening", "tasks": evening},
            {"id": "habits", "name": "Habits", "tasks": habits},
            {"id": "blocked", "name": "Blocked",
             "tasks": sorted(blocked, key=lambda t: t.get("blocked_since") or 0)},
        ]  # fmt: skip

    def _upcoming(self, pool: list[dict], ctx: Ctx, days: int) -> list[dict]:
        days = max(1, min(days, 120))
        first = ctx.today + dt.timedelta(days=1)
        last = ctx.today + dt.timedelta(days=days)
        out: dict[str, list[dict]] = {
            (first + dt.timedelta(days=i)).isoformat(): [] for i in range(days)
        }
        for t in pool:
            if t.get("due") and t["due"] in out:
                out[t["due"]].append({"task": t, "kind": "due"})
            if t.get("start") and t["start"] in out and t["start"] != t.get("due"):
                out[t["start"]].append({"task": t, "kind": "start"})
            rule = recur.normalize(t.get("repeat")) if t.get("repeat") else None
            if rule and t.get("due"):
                d = dt.date.fromisoformat(t["due"])
                for _ in range(60):
                    d = recur.step(rule, d)
                    if d > last:
                        break
                    if d >= first:
                        out[d.isoformat()].append({"task": t, "kind": "repeat"})
        return [{"date": d, "items": items} for d, items in out.items()]

    def plan(self, ref: str, day: str | None, evening: bool = False,
             after: str | None = None) -> dict:  # fmt: skip
        """Put a task in *your* Today (``day`` "today", "tomorrow" or a date), its evening part,
        or take it out (``day`` None). Nobody else's view changes. With ``after`` (a task key,
        or "" for the top) it goes to that place in your Today or This evening."""
        t = self.t.task(ref)
        me = self.t.me()
        if after is not None:
            return self._place(t, me, bool(evening), after)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM task_plans WHERE username = ? AND task_id = ?", (me, t["id"]))
            if day:
                d, rest = parse_date(day, self._today())
                if d is None or rest.strip():
                    raise TrackerError(f"{day!r} isn't a day (try today, tomorrow or a date).")
                conn.execute(
                    "INSERT INTO task_plans (username, task_id, day, evening) VALUES (?, ?, ?, ?)",
                    (me, t["id"], d.isoformat(), int(bool(evening))),
                )
        t["plan"] = {"day": d.isoformat(), "evening": bool(evening)} if day else None
        return t

    def _place(self, t: dict, me: str, evening: bool, after: str) -> dict:
        """Your own order in Today or This evening: ``t`` goes after ``after`` (or first). The
        other tasks there keep their places; ones that were only there because they're due
        or started get an order without being planned."""
        ctx = self._ctx()
        today = ctx.today.isoformat()
        pool = [x for x in self._pool(ctx) if self._yours(x, ctx, "me")]
        groups = {g["id"]: g for g in self._today_groups(pool, ctx)}
        part = groups["evening" if evening else "today"]
        if not evening and any(x["id"] == t["id"] for x in groups["overdue"]["tasks"]):
            raise TrackerError(f"{t['key']} is overdue: change its due date to move it into Today.")
        order = [x["id"] for x in part["tasks"] if x["id"] != t["id"]]
        if after:
            a = self.t.task(after)
            if a["id"] not in order:
                raise TrackerError(f"{a['key']} isn't in {part['name']}.")
            order.insert(order.index(a["id"]) + 1, t["id"])
        else:
            order.insert(0, t["id"])
        with self.db.connect() as conn:
            conn.execute("DELETE FROM task_plans WHERE username = ? AND only_order = 1 "
                         "AND day < ?", (me, today))  # fmt: skip
            for i, tid in enumerate(order):
                if tid == t["id"]:
                    conn.execute(
                        "INSERT OR REPLACE INTO task_plans (username, task_id, day, evening, ord, "
                        "only_order) VALUES (?, ?, ?, ?, ?, 0)",
                        (me, tid, today, int(evening), i),
                    )
                    continue
                cur = conn.execute("UPDATE task_plans SET ord = ? WHERE username = ? "
                                   "AND task_id = ?", (i, me, tid))  # fmt: skip
                if cur.rowcount == 0:
                    conn.execute(
                        "INSERT INTO task_plans (username, task_id, day, evening, ord, only_order) "
                        "VALUES (?, ?, ?, 0, ?, 1)",
                        (me, tid, today, i),
                    )
        t["plan"] = {"day": today, "evening": evening}
        return t

    def find(self, query: str, sort: str | None = None, group: str | None = None) -> dict:
        """Tasks matching a filter, with what the filter was understood to mean. ``sort`` and
        ``group`` (or ``sort:``/``group:`` in the query, which win) order and group them."""
        ctx = self._ctx()
        try:
            test, text = parse(query, ctx.today)
            _, q_sort, q_group = options(query)
        except QueryError as exc:
            raise TrackerError(str(exc)) from None
        sort, group = q_sort or (sort or ""), q_group or (group or "")
        if sort not in SORTS and sort:
            raise TrackerError(f"sort is one of {', '.join(SORTS)}.")
        if group not in GROUPS and group:
            raise TrackerError(f"group is one of {', '.join(GROUPS)}.")
        tasks = arrange([t for t in self._pool(ctx, None) if test(t, ctx)], sort)[:1000]
        if sort:
            text += f" · sorted by {SORTS[sort]}"
        if group:
            text += f" · grouped by {GROUPS[group]}"
        groups = group_by(tasks, group, self._order())
        return {"query": query, "description": text, "count": len(tasks), "tasks": tasks,
                "sort": sort, "group": group, "groups": groups}  # fmt: skip

    def filters(self, counts: bool = True) -> list[dict]:
        rows = self.db.rows("SELECT * FROM filters WHERE owner = ? ORDER BY created_at",
                            (self.t.me(),))  # fmt: skip
        out = []
        ctx = self._ctx() if counts and rows else None
        pool = self._pool(ctx, None) if ctx else []
        for r in rows:
            f = {**r, "pinned": bool(r["pinned"]), "group": r["grp"]}
            f.pop("grp", None)
            if ctx:
                try:
                    test, f["description"] = parse(r["query"], ctx.today)
                    f["count"] = sum(1 for t in pool if test(t, ctx))
                except QueryError as exc:
                    f["error"], f["count"] = str(exc), 0
            out.append(f)
        return out

    def _filter(self, fid: str) -> dict:
        r = self.db.one("SELECT * FROM filters WHERE id = ? AND owner = ?", (fid, self.t.me()))
        if r is None:
            raise TrackerError("There's no such saved filter.")
        return r

    def _clean_filter(self, body: dict, old: dict | None = None) -> dict:
        out = {}
        if "name" in body or old is None:
            out["name"] = str(body.get("name") or "").strip()[:60]
            if not out["name"]:
                raise TrackerError("Give the filter a name.")
        if "query" in body or old is None:
            out["query"] = str(body.get("query") or "").strip()
            try:
                parse(out["query"], self._today())
            except QueryError as exc:
                raise TrackerError(str(exc)) from None
        if "color" in body:
            if body["color"] not in COLORS:
                raise TrackerError(f"color is one of {', '.join(c for c in COLORS if c)}.")
            out["color"] = body["color"]
        if "pinned" in body:
            out["pinned"] = int(bool(body["pinned"]))
        if "sort" in body:
            if body["sort"] not in SORTS and body["sort"]:
                raise TrackerError(f"sort is one of {', '.join(SORTS)} (or empty for list order).")
            out["sort"] = body["sort"] or ""
        if "group" in body:
            if body["group"] not in GROUPS and body["group"]:
                raise TrackerError(f"group is one of {', '.join(GROUPS)} (or empty for none).")
            out["grp"] = body["group"] or ""
        return out

    def save_filter(self, body: dict) -> dict:
        f = self._clean_filter(body)
        fid = new_id()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO filters (id, owner, name, query, color, pinned, sort, grp, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (fid, self.t.me(), f["name"], f["query"], f.get("color", ""), f.get("pinned", 1),
                 f.get("sort", ""), f.get("grp", ""), time.time()),
            )  # fmt: skip
        return next(x for x in self.filters() if x["id"] == fid)

    def update_filter(self, fid: str, body: dict) -> dict:
        old = self._filter(fid)
        change = self._clean_filter(body, old)
        if change:
            cols = ", ".join(f"{k} = ?" for k in change)
            with self.db.connect() as conn:
                conn.execute(f"UPDATE filters SET {cols} WHERE id = ?", (*change.values(), fid))  # noqa: S608
        return next(x for x in self.filters() if x["id"] == fid)

    def delete_filter(self, fid: str) -> None:
        self._filter(fid)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM filters WHERE id = ?", (fid,))

    def uncheck_all(self, ref: str, by: str = "you", client: str | None = None) -> dict:
        """Reopen every finished task in a list, to use it again (groceries, packing)."""
        p = self.t.project(ref, "editor")
        done = [t for t in self.t.list_tasks(project=p["id"], limit=20_000) if t.get("done_at")]
        for t in done:
            self.t.complete(t["id"], False, by, client)
        return {"project": p["key"], "reopened": len(done)}

    def list_templates(self) -> list[dict]:
        mine = [
            {**r, "items": json.loads(r["items"]), "built_in": False}
            for r in self.db.rows(
                "SELECT * FROM list_templates WHERE owner = ? ORDER BY name COLLATE NOCASE",
                (self.t.me(),),
            )
        ]
        return mine + [{**b, "built_in": True} for b in BUILT_IN]

    def template(self, tid: str) -> dict:
        found = next((x for x in self.list_templates() if x["id"] == tid), None)
        if found is None:
            raise TrackerError("There's no such list template.")
        return found

    def save_list_template(self, ref: str, name: str = "", description: str = "") -> dict:
        """Keep a list's tasks (titles, labels, checklists, subtasks) to start new lists from."""
        p = self.t.project(ref)
        ts = self.t.list_tasks(project=p["id"], limit=20_000)
        ts.sort(key=lambda t: (t["rank"], t["created_at"]))
        ids = {t["id"] for t in ts}

        def kids(parent: str | None, depth: int = 0) -> list[dict]:
            return [
                {"title": t["title"], "labels": t.get("labels") or [],
                 "checklist": [c["text"] for c in t.get("checklist") or []],
                 "children": kids(t["id"], depth + 1) if depth < 3 else []}
                for t in ts
                if (t["parent_id"] if t["parent_id"] in ids else None) == parent
            ][:MAX_ITEMS]  # fmt: skip

        items = kids(None)
        if not items:
            raise TrackerError(f"{p['name']} is empty; add some tasks first.")
        tid = new_id()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO list_templates (id, owner, name, description, items, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (tid, self.t.me(), (name or p["name"]).strip()[:120], description[:500],
                 json.dumps(items), time.time()),
            )  # fmt: skip
        return self.template(tid)

    def delete_list_template(self, tid: str) -> None:
        if tid.startswith("builtin-"):
            raise TrackerError("Built-in templates can't be deleted.")
        t = self.template(tid)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM list_templates WHERE id = ?", (t["id"],))

    def fill(self, project: dict, template_id: str, by: str = "you") -> int:
        """Add a template's tasks to a list, in order, subtasks under their task."""
        tpl = self.template(template_id)
        made = 0

        def add(items: list[dict], parent: str | None) -> None:
            nonlocal made
            for it in items:
                if made >= MAX_ITEMS:
                    return
                checks = [{"text": c, "done": False} for c in it.get("checklist") or []]
                fields = {"title": str(it.get("title") or "").strip()[:300] or "Untitled",
                          "labels": it.get("labels") or [], "checklist": checks}  # fmt: skip
                if parent:
                    fields["parent_id"] = parent
                t = self.t.create_task(project["id"], fields, by)
                self.db.update_task(t["id"], {"rank": float(made)}, by, [])
                made += 1
                add(it.get("children") or [], t["id"])

        add(tpl["items"], None)
        return made
