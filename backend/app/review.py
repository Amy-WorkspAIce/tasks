"""The weekly review and report (AMY-106, AMY-164): the end of the planning loop.

Plan the day (time blocks, Today) → do the work → once a week, review it. The review is a
guided pass in five steps, each a list of tasks to decide about:

1. **Inbox**: tasks in your own Inbox with no date, no plan and not parked.
2. **Overdue**: do today, give a new date, park, or let go.
3. **The week ahead**: what's due or starting in the next 7 days.
4. **Someday**: bring back what's ready, delete what you'll never do.
5. **Gone quiet**: lists and projects with open tasks and no change for 14 days.

Steps are marked done as you go, so a review can be left and picked up again; it belongs to
the week (``2026-W52``). The **report** lists what you finished in the last 7 days; numbers and
trends (this week against last, your streak, by project) come from the private progress stats
and only show once you've turned those on. A reminder can come on a chosen day and time.
"""

import datetime as dt
import json
import time

from app import stats
from app.db import Database
from app.service import Tracker, TrackerError

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    username TEXT NOT NULL COLLATE NOCASE,
    week TEXT NOT NULL,
    steps TEXT NOT NULL DEFAULT '[]',
    started_at REAL NOT NULL,
    finished_at REAL,
    PRIMARY KEY (username, week)
);
"""

STEPS = [
    ("inbox", "Empty your Inbox",
     "Give each task a date or a list, park it in Someday, or finish it."),
    ("overdue", "Deal with what's overdue",
     "Do it today, give it a new date, park it, or let it go."),
    ("blocked", "Push what's stuck",
     "Blocked tasks, longest first: chase the blocker, drop the link, or park it."),
    ("next_week", "Look at the week ahead", "What's due or starting in the next 7 days."),
    ("someday", "Review Someday", "Bring back what's ready; delete what you'll never do."),
    ("idle", "Lists and projects gone quiet",
     "Open tasks but no change for 14 days: still needed?"),
]  # fmt: skip
STEP_IDS = [s[0] for s in STEPS]
IDLE_DAYS = 14
PREFS = "review:{user}"
DEFAULT_PREFS = {"day": 4, "time": "16:00", "remind": False}
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def week_of(day: dt.date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def _line(t: dict) -> dict:
    return {"key": t["key"], "title": t["title"], "due": t.get("due"),
            "start": t.get("start"), "project": t.get("project_name"),
            "someday": bool(t.get("someday")), "blocked_since": t.get("blocked_since"),
            "blocked_reason": t.get("blocked_reason")}  # fmt: skip


class Review:
    def __init__(self, db: Database, tracker: Tracker):
        self.db = db
        self.t = tracker
        with db.connect() as conn:
            conn.executescript(SCHEMA)

    def _today(self) -> dt.date:
        return dt.date.today()

    def prefs(self) -> dict:
        raw = self.db.settings().get(PREFS.format(user=self.t.me().lower()))
        return DEFAULT_PREFS | (raw if isinstance(raw, dict) else {})

    def save_prefs(self, body: dict) -> dict:
        p = self.prefs()
        if "day" in body:
            day = body["day"]
            if isinstance(day, str) and day.capitalize() in DAYS:
                day = DAYS.index(day.capitalize())
            if not isinstance(day, int) or not 0 <= day <= 6:
                raise TrackerError("day is 0 (Monday) to 6 (Sunday), or a day's name.")
            p["day"] = day
        if "time" in body:
            try:
                p["time"] = dt.time.fromisoformat(str(body["time"])).strftime("%H:%M")
            except ValueError as exc:
                raise TrackerError("time is HH:MM.") from exc
        if "remind" in body:
            p["remind"] = bool(body["remind"])
        self.db.set_setting(PREFS.format(user=self.t.me().lower()), p)
        return p

    def _state(self, week: str) -> dict | None:
        row = self.db.one("SELECT * FROM reviews WHERE username = ? AND week = ?",
                          (self.t.me(), week))  # fmt: skip
        return row and {**row, "steps": json.loads(row["steps"])}

    def is_due(self, now: dt.datetime | None = None) -> bool:
        """The chosen day and time have come this week, and this week's review isn't done."""
        now = now or dt.datetime.now()
        p = self.prefs()
        if (now.weekday(), now.strftime("%H:%M")) < (p["day"], p["time"]):
            return False
        state = self._state(week_of(now.date()))
        return not (state and state["finished_at"])

    def current(self) -> dict:
        today = self._today()
        week = week_of(today)
        state = self._state(week) or {"steps": [], "started_at": None, "finished_at": None}
        items = self.items()
        steps = [
            {"id": sid, "name": name, "hint": hint, "items": items[sid],
             "done": sid in state["steps"]}
            for sid, name, hint in STEPS
        ]  # fmt: skip
        done = sum(1 for s in steps if s["done"])
        return {
            "week": week, "today": today.isoformat(), "steps": steps,
            "progress": {"done": done, "total": len(steps)},
            "started": bool(state["started_at"]), "finished": bool(state["finished_at"]),
            "due": self.is_due(), "prefs": self.prefs(), "report": self.report(),
        }  # fmt: skip

    def items(self) -> dict[str, list]:
        smart = self.t.smart
        ctx = smart._ctx()
        today = ctx.today.isoformat()
        pool = [t for t in smart._pool(ctx) if smart._yours(t, ctx, "me")]
        inbox_key = self.t.default_project()
        inbox = [
            t for t in pool
            if t.get("project_key") == inbox_key and not t.get("due") and not t.get("start")
            and not t.get("someday") and not t.get("plan") and not t.get("parent_id")
        ]  # fmt: skip
        overdue = sorted((t for t in pool if t.get("due") and t["due"] < today),
                         key=lambda t: t["due"])  # fmt: skip
        week_end = (ctx.today + dt.timedelta(days=7)).isoformat()
        ahead = sorted(
            (t for t in pool if not t.get("someday") and (
                (t.get("due") and today <= t["due"] <= week_end)
                or (t.get("start") and today < t["start"] <= week_end))),
            key=lambda t: min(x for x in (t.get("due"), t.get("start")) if x and x >= today),
        )  # fmt: skip
        someday = [t for t in pool if t.get("someday")]
        stuck = sorted((t for t in pool if t.get("blocked")),
                       key=lambda t: t.get("blocked_since") or 0)  # fmt: skip
        return {
            "inbox": [_line(t) for t in inbox[:100]],
            "overdue": [_line(t) for t in overdue[:100]],
            "blocked": [_line(t) for t in stuck[:100]],
            "next_week": [_line(t) for t in ahead[:100]],
            "someday": [_line(t) for t in someday[:100]],
            "idle": self.idle(),
        }

    def idle(self) -> list[dict]:
        cutoff = time.time() - IDLE_DAYS * 86400
        mine = {p["id"]: p for p in self.t.projects() if not p.get("personal")}
        if not mine:
            return []
        marks = ",".join("?" * len(mine))
        rows = self.db.rows(
            f"SELECT project_id, MAX(updated_at) AS last, "  # noqa: S608
            f"SUM(CASE WHEN done_at IS NULL THEN 1 ELSE 0 END) AS open "
            f"FROM tasks WHERE deleted_at IS NULL AND project_id IN ({marks}) "
            f"GROUP BY project_id",
            list(mine),
        )
        out = []
        for r in rows:
            if r["open"] and (r["last"] or 0) < cutoff:
                p = mine[r["project_id"]]
                days = int((time.time() - (r["last"] or 0)) // 86400)
                out.append({"key": p["key"], "name": p["name"], "kind": p.get("kind"),
                            "open": r["open"], "quiet_days": days})  # fmt: skip
        return sorted(out, key=lambda x: -x["quiet_days"])

    def report(self) -> dict:
        today = self._today()
        since = today - dt.timedelta(days=6)
        done = [t for t in stats._done_since(self.t, time.mktime(since.timetuple()))
                if stats._is_mine(self.t, t)]  # fmt: skip
        done.sort(key=lambda t: -t["done_at"])
        out: dict = {
            "since": since.isoformat(),
            "finished": [
                {"key": t["key"], "title": t["title"], "project": t.get("project_name")}
                for t in done[:100]
            ],  # fmt: skip
            "stats_on": stats.enabled(self.t),
            "stats": None,
        }
        if out["stats_on"]:
            p = stats.progress(self.t, 7, today)
            last7 = sum(d["count"] for d in p["days"])
            before = stats.progress(self.t, 14, today)["days"][:7]
            out["stats"] = {
                "finished": last7, "week_before": sum(d["count"] for d in before),
                "streak": p["streak"]["current"], "best_streak": p["streak"]["best"],
                "by_project": p["by_project"][:5],
            }  # fmt: skip
        return out

    def summary_line(self) -> str | None:
        """One line for Home and digests, only when progress stats are on."""
        r = self.report()
        s = r["stats"]
        if not s:
            return None
        diff = s["finished"] - s["week_before"]
        trend = (f", {diff} more than the week before" if diff > 0
                 else f", {-diff} fewer than the week before" if diff < 0
                 else ", the same as the week before")  # fmt: skip
        return f"You finished {s['finished']} task(s) in the last 7 days{trend}."

    def mark(self, step: str, done: bool = True) -> dict:
        if step not in STEP_IDS:
            raise TrackerError(f"No step {step!r}. Steps: {', '.join(STEP_IDS)}.")
        week = week_of(self._today())
        state = self._state(week)
        steps = set(state["steps"]) if state else set()
        steps = steps | {step} if done else steps - {step}
        ordered = [s for s in STEP_IDS if s in steps]
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO reviews (username, week, steps, started_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(username, week) DO UPDATE SET steps = excluded.steps",
                (self.t.me(), week, json.dumps(ordered), time.time()),
            )
        return self.current()

    def finish(self, done: bool = True) -> dict:
        week = week_of(self._today())
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO reviews (username, week, steps, started_at, finished_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(username, week) DO UPDATE SET "
                "finished_at = excluded.finished_at",
                (self.t.me(), week, json.dumps(STEP_IDS), time.time(),
                 time.time() if done else None),
            )  # fmt: skip
        return self.current()
