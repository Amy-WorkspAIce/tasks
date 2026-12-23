"""Habits (AMY-103): a repeating task marked as a habit keeps a streak.

Each finished occurrence of the series is done, skipped (keeps the streak, adds nothing) or
missed (ends it). An open occurrence past its due date counts as missed until it's done.
"""

import datetime as dt

from app.service import Tracker, TrackerError

HISTORY_DAYS = 84


def _state(t: dict) -> str | None:
    if not t.get("done_at"):
        return None
    if t.get("skipped"):
        return "skipped"
    if t.get("missed"):
        return "missed"
    return "done"


def _streaks(states: list[str]) -> tuple[int, int]:
    """(current, best) from oldest to newest: skips keep a streak going without adding."""
    best = run = 0
    for s in states:
        if s == "done":
            run += 1
            best = max(best, run)
        elif s == "missed":
            run = 0
    return run, best


class Habits:
    def __init__(self, tracker: Tracker):
        self.t = tracker

    def _series(self, t: dict) -> list[dict]:
        sid = t.get("series_id") or t["id"]
        rows = self.t.db.find_tasks(["(t.series_id = ? OR t.id = ?)"], [sid, sid],
                                    "COALESCE(t.due, ''), t.created_at", 2000)  # fmt: skip
        return rows

    def summary(self, t: dict, today: dt.date | None = None) -> dict:
        today = today or dt.date.today()
        rows = self._series(t)
        states = [s for s in (_state(r) for r in rows) if s]
        current, best = _streaks(states)
        open_ = next((r for r in reversed(rows) if not r.get("done_at")), None)
        late = bool(open_ and open_.get("due") and open_["due"] < today.isoformat())
        if late:
            current = 0
        start = (today - dt.timedelta(days=HISTORY_DAYS - 1)).isoformat()
        history = {}
        for r in rows:
            s = _state(r)
            if not s:
                continue
            day = r.get("due") or dt.date.fromtimestamp(r["done_at"]).isoformat()
            if day >= start:
                history[day] = s
        return {
            "key": (open_ or rows[-1])["key"], "title": t["title"], "repeat": t.get("repeat"),
            "streak": current, "best": best, "done": states.count("done"),
            "skipped": states.count("skipped"), "missed": states.count("missed") + int(late),
            "due": open_.get("due") if open_ else None, "late": late, "history": history,
        }  # fmt: skip

    def all(self, today: dt.date | None = None) -> list[dict]:
        """Every habit you can see: one line per series, with its open occurrence."""
        seen: set[str] = set()
        out = []
        for t in self.t.list_tasks(include_done=False, limit=2000):
            if not t.get("habit"):
                continue
            sid = t.get("series_id") or t["id"]
            if sid in seen:
                continue
            seen.add(sid)
            out.append(self.summary(t, today))
        return sorted(out, key=lambda h: (h["due"] or "9999", h["title"].lower()))

    def finish(self, ref: str, how: str, by: str = "you") -> dict:
        """Close today's occurrence as skipped or missed; the next one is scheduled as usual."""
        if how not in ("skipped", "missed"):
            raise TrackerError("A habit is skipped or missed.")
        t = self.t.task(ref, "editor")
        if not t.get("habit"):
            raise TrackerError(f"{t['key']} isn't a habit.")
        self.t.db.update_task(t["id"], {how: 1}, by, [])
        self.t.complete(t["id"], True, by)
        return self.summary(self.t.task(t["id"]))
