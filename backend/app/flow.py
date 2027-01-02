"""Flow stats for a project (AMY-169), from the same status history as each task's own story:
how long work takes once started (cycle time) and from asking to done (lead time), where
tasks spend their time, how much gets finished each week, and a cumulative flow chart (how
many tasks were in each status at the end of each day).

Cycle and lead times are over the tasks finished in the window; a task reopened and finished
again counts once, at its last finish.

Opened vs closed ("keeping up"): each week, how many tasks were opened (made, or reopened from
done) and how many were closed (moved to done). A reopen counts as opened again, because the
work came back; closing it again counts again. So the two sides balance, and their difference
is how much open work grew or shrank."""

import bisect
import datetime as dt
import math
import time

from app.service import Tracker, TrackerError
from app.timeline import _started, _status_rows, time_in_status

DAY = 86400


def _summary(values: list[float]) -> dict | None:
    """Days: count, average, median and 85th percentile (nearest rank: 85 of 100 finished
    within it)."""
    if not values:
        return None
    xs = sorted(values)
    n = len(xs)

    def rank(q: float) -> float:
        return xs[max(0, math.ceil(q * n) - 1)]

    return {"count": n, "avg": round(sum(xs) / n / DAY, 1), "median": round(rank(0.5) / DAY, 1),
            "p85": round(rank(0.85) / DAY, 1)}  # fmt: skip


def _under(epic_id: str, all_tasks: list[dict]) -> set[str]:
    """Ids of every task below an epic, however deep."""
    kids: dict[str, list[str]] = {}
    for t in all_tasks:
        if t.get("parent_id"):
            kids.setdefault(t["parent_id"], []).append(t["id"])
    out: set[str] = set()
    todo = [epic_id]
    while todo:
        for k in kids.get(todo.pop(), []):
            if k not in out:
                out.add(k)
                todo.append(k)
    return out


def _keeping_up(p: dict, tasks: list[dict], moves: dict[str, list[dict]],
                weeks: list[tuple[str, float, float]], now: float) -> dict:  # fmt: skip
    cats = {s["id"]: s["category"] for s in p["statuses"]}
    opened: list[float] = []
    closed: list[float] = []
    for t in tasks:
        opened.append(t["created_at"])
        into_done = False
        for m in moves[t["id"]]:
            was, now_done = cats.get(m["old"] or "") == "done", cats.get(m["new"] or "") == "done"
            if now_done and not was:
                closed.append(m["at"])
                into_done = True
            elif was and not now_done:
                opened.append(m["at"])
        if not into_done and t.get("done_at"):
            closed.append(t["done_at"])
    rows = []
    for start, lo, hi in weeks:
        o = sum(1 for x in opened if lo <= x < hi)
        c = sum(1 for x in closed if lo <= x < hi)
        rows.append({"week": start, "opened": o, "closed": c, "net": c - o})
    total_o = sum(r["opened"] for r in rows)
    total_c = sum(r["closed"] for r in rows)
    open_now = sum(1 for t in tasks if cats.get(t["status"]) != "done" and not t.get("done_at"))
    return {"weeks": rows, "opened": total_o, "closed": total_c, "net": total_c - total_o,
            "close_rate": round(total_c / total_o, 2) if total_o else None,
            "open_now": open_now}  # fmt: skip


def flow(tracker: Tracker, project_ref: str, days: int = 90, type_: str | None = None,
         label: str | None = None, now: float | None = None, epic: str | None = None,
         assignee: str | None = None) -> dict:  # fmt: skip
    p = tracker.project(project_ref)
    if p.get("kind") == "list":
        raise TrackerError(f"{p['key']} is a list; flow stats are for projects.")
    days = max(7, min(int(days or 90), 365))
    now = now or time.time()
    today = dt.date.fromtimestamp(now)
    first = today - dt.timedelta(days=days - 1)
    since = time.mktime(first.timetuple())
    want = (label or "").lower()
    every = tracker.list_tasks(project=project_ref, include_done=True, limit=20_000)
    inside = None
    if epic:
        e = tracker.task(epic)
        if e.get("project_id") != p["id"]:
            raise TrackerError(f"{epic} isn't in {p['key']}.")
        inside = _under(e["id"], every)
    who = (assignee or "").strip().lstrip("@").lower()
    tasks = [t for t in every
             if t["type"] not in ("epic", "milestone")
             and (inside is None or t["id"] in inside)
             and (not who or (t.get("assignee") or "").lower() == who
                  or (who == "nobody" and not t.get("assignee")))
             and (not type_ or t["type"] == type_.lower())
             and (not want or want in [x.lower() for x in t["labels"] or []])]  # fmt: skip
    moves = _status_rows(tracker, [t["id"] for t in tasks])
    cats = {s["id"]: s["category"] for s in p["statuses"]}

    finished = [t for t in tasks if t.get("done_at") and t["done_at"] >= since]
    cycle, lead, by_type = [], [], {}
    waits: dict[str, list[float]] = {}
    for t in finished:
        started = _started(p, t, moves[t["id"]])
        lead.append(t["done_at"] - t["created_at"])
        if started is not None:
            cycle.append(max(0.0, t["done_at"] - started))
            by_type.setdefault(t["type"], []).append(max(0.0, t["done_at"] - started))
        for sid, secs in time_in_status(t, moves[t["id"]], now).items():
            if cats.get(sid) != "done" and secs > 0:
                waits.setdefault(sid, []).append(secs)
    in_status = [
        {"status": s["id"], "name": s["name"], "category": s["category"],
         "tasks": len(waits[s["id"]]),
         "avg_days": round(sum(waits[s["id"]]) / len(waits[s["id"]]) / DAY, 1),
         "share": round(sum(waits[s["id"]]) / max(1.0, sum(map(sum, waits.values()))), 3)}
        for s in p["statuses"] if s["id"] in waits
    ]  # fmt: skip

    ends = [time.mktime((first + dt.timedelta(days=i + 1)).timetuple()) for i in range(days)]
    counts = [{s["id"]: 0 for s in p["statuses"]} for _ in range(days)]
    for t in tasks:
        ms = moves[t["id"]]
        at = [t["created_at"]] + [m["at"] for m in ms]
        states = [(ms[0]["old"] if ms else t["status"])] + [m["new"] for m in ms]
        for i, end in enumerate(ends):
            if end <= t["created_at"]:
                continue
            sid = states[bisect.bisect_right(at, min(end, now)) - 1]
            if sid in counts[i]:
                counts[i][sid] += 1
    cfd = [{"date": (first + dt.timedelta(days=i)).isoformat(), "counts": c}
           for i, c in enumerate(counts)]  # fmt: skip

    monday = today - dt.timedelta(days=today.weekday())
    weeks = max(1, math.ceil(days / 7))
    throughput = []
    spans = []
    for w in range(weeks - 1, -1, -1):
        start = monday - dt.timedelta(weeks=w)
        lo = time.mktime(start.timetuple())
        hi = time.mktime((start + dt.timedelta(7)).timetuple())
        n = sum(1 for t in tasks if lo <= (t.get("done_at") or 0) < hi)
        throughput.append({"week": start.isoformat(), "done": n})
        spans.append((start.isoformat(), lo, hi))
    wip = sum(1 for t in tasks if cats.get(t["status"]) == "doing")
    return {
        "project": {"key": p["key"], "name": p["name"], "statuses": p["statuses"]},
        "days": days, "since": first.isoformat(), "today": today.isoformat(),
        "filter": {"type": type_ or None, "label": label or None, "epic": epic or None,
                   "assignee": assignee or None},
        "finished": len(finished), "in_progress": wip,
        "cycle": _summary(cycle), "lead": _summary(lead),
        "by_type": [{"type": k, **_summary(v)} for k, v in sorted(by_type.items())],
        "in_status": in_status, "throughput": throughput, "cfd": cfd,
        "keeping_up": _keeping_up(p, tasks, moves, spans, now),
    }  # fmt: skip


def keeping_up_line(k: dict) -> str:
    """One sentence on whether closing keeps up with opening, as the Insights headline says it."""
    o, c, net = k["opened"], k["closed"], k["net"]
    weeks = len(k["weeks"])
    span = f"over the last {weeks} week{'s' if weeks != 1 else ''}"
    if not o and not c:
        return f"Nothing opened or closed {span}."
    cr = k.get("close_rate")
    rate = f" (close rate {round(cr * 100)}%)" if cr is not None else ""
    if net > 0:
        return f"Keeping up: closed {net} more than opened {span}; {c} closed, {o} opened{rate}."
    if net < 0:
        return f"Falling behind: open work grew by {-net} {span}; {o} opened, {c} closed{rate}."
    return f"Even: {o} opened and {c} closed {span}{rate}."
