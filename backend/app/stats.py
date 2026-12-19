"""Progress stats (AMY-112): what you finished, per day and week, by project and label, with
streaks and trends. Private: only ever about the person asking, and off until they turn it on.

A task counts as yours when you finished it (the status change that closed it is yours) or it
was assigned to you when it was done, so work Amy finishes for you counts too.
"""

import datetime as dt
import time
from collections import Counter

WEEKS = 12
SETTING = "progress:{user}"


def enabled(tracker) -> bool:
    return bool(tracker.db.settings().get(SETTING.format(user=tracker.me().lower())))


def set_enabled(tracker, on: bool) -> None:
    tracker.db.set_setting(SETTING.format(user=tracker.me().lower()), True if on else None)


def _day(ts: float) -> dt.date:
    return dt.datetime.fromtimestamp(ts).date()


def progress(tracker, days: int = 30, today: dt.date | None = None) -> dict:
    """{enabled, days, weeks, by_project, by_label, streak, totals} for the person asking."""
    if not enabled(tracker):
        return {"enabled": False}
    today = today or dt.date.today()
    days = max(7, min(int(days), 90))
    monday = today - dt.timedelta(days=today.weekday())
    first_week = monday - dt.timedelta(weeks=WEEKS - 1)
    start = min(first_week, today - dt.timedelta(days=days - 1))
    since = time.mktime(start.timetuple())
    mine = [t for t in _done_since(tracker, since) if _is_mine(tracker, t)]

    per_day = Counter(_day(t["done_at"]) for t in mine)
    window = today - dt.timedelta(days=days - 1)
    recent = [t for t in mine if _day(t["done_at"]) >= window]
    names = {r["key"]: r["name"] for r in tracker.db.rows("SELECT key, name FROM projects")}
    by_project = Counter(t["project_key"] for t in recent)
    by_label = Counter(label for t in recent for label in t["labels"] or [])
    week_of = [first_week + dt.timedelta(weeks=i) for i in range(WEEKS)]
    this_week = sum(per_day[monday + dt.timedelta(days=i)] for i in range(7))
    last_week = sum(per_day[monday - dt.timedelta(days=7 - i)] for i in range(7))
    return {
        "enabled": True,
        "days": [
            {"date": (window + dt.timedelta(days=i)).isoformat(),
             "count": per_day[window + dt.timedelta(days=i)]}
            for i in range(days)
        ],
        "weeks": [
            {"start": w.isoformat(),
             "count": sum(per_day[w + dt.timedelta(days=i)] for i in range(7))}
            for w in week_of
        ],
        "by_project": [
            {"key": k, "name": names.get(k, k), "count": n} for k, n in by_project.most_common(10)
        ],
        "by_label": [{"label": k, "count": n} for k, n in by_label.most_common(10)],
        "streak": _streak(per_day, today, start),
        "totals": {
            "today": per_day[today],
            "this_week": this_week,
            "last_week": last_week,
            "period": len(recent),
            "per_day": round(len(recent) / days, 1),
        },
    }  # fmt: skip


def _done_since(tracker, since: float) -> list[dict]:
    where, params = ["t.done_at >= ?"], [since]
    vis = tracker.visible()
    if vis is not None:
        pids, tids = list(vis.projects), list(vis.tasks)
        where.append(f"(t.project_id IN ({','.join('?' * len(pids)) or 'NULL'}) "
                     f"OR t.id IN ({','.join('?' * len(tids)) or 'NULL'}))")  # fmt: skip
        params += pids + tids
    return tracker.db.find_tasks(where, params, "t.done_at", 20_000)


def _is_mine(tracker, t: dict) -> bool:
    me = tracker.me().lower()
    names = {me, "you"} if me == "me" else {me}
    if (t.get("assignee") or "").lower() in names:
        return True
    row = tracker.db.rows(
        "SELECT author FROM activity WHERE task_id = ? AND field = 'status' AND at <= ? "
        "ORDER BY at DESC LIMIT 1",
        (t["id"], t["done_at"] + 5),
    )
    return bool(row) and row[0]["author"].lower() in names


def _streak(per_day: Counter, today: dt.date, start: dt.date) -> dict:
    """Days in a row with something finished. Today not done yet doesn't break the streak."""
    current, day = 0, today if per_day[today] else today - dt.timedelta(days=1)
    while day >= start and per_day[day]:
        current += 1
        day -= dt.timedelta(days=1)
    best = run = 0
    day = start
    while day <= today:
        run = run + 1 if per_day[day] else 0
        best = max(best, run)
        day += dt.timedelta(days=1)
    return {"current": current, "best": best, "since": start.isoformat()}
