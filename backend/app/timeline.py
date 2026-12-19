"""Timelines: a project's tasks laid out in time (planned start to due, plus when work really
started and finished), and one task's history (created, started, each move, done) with how
long it spent in each status. Both are rebuilt from the activity log, so they work for
tasks made before start dates existed."""

import datetime as dt
import time

from app.service import Tracker

STEPS = {"created", "status", "start", "due", "assignee", "sprint_id", "parent_id",
         "blocked_reason", "someday", "imported", "type"}  # fmt: skip
ITEM_FIELDS = ("id", "key", "title", "type", "status", "priority", "assignee", "parent_id",
               "start", "due", "someday", "blocked", "created_at", "done_at",
               "estimate")  # fmt: skip


def _status_rows(tracker: Tracker, ids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {i: [] for i in ids}
    for chunk in range(0, len(ids), 500):
        part = ids[chunk : chunk + 500]
        marks = ",".join("?" * len(part))
        rows = tracker.db.rows(
            "SELECT task_id, old, new, at FROM activity WHERE field = 'status' "  # noqa: S608
            f"AND task_id IN ({marks}) ORDER BY at, id",
            part,
        )
        for r in rows:
            out[r["task_id"]].append(r)
    return out


def _started(p: dict, t: dict, moves: list[dict]) -> float | None:
    """When work began: the first move into an in-progress status (or creation, if it was
    made already in progress or done without a move)."""
    for m in moves:
        if Tracker.category(p, m["new"] or "") == "doing":
            return m["at"]
    first = moves[0]["old"] if moves else t["status"]
    return t["created_at"] if Tracker.category(p, first or "") == "doing" else None


def timeline(tracker: Tracker, project_ref: str, include_done: bool = True) -> dict:
    p = tracker.project(project_ref)
    tasks = tracker.list_tasks(project=project_ref, include_done=include_done)
    ids = [t["id"] for t in tasks]
    moves = _status_rows(tracker, ids)
    items = []
    for t in tasks:
        item = {k: t.get(k) for k in ITEM_FIELDS}
        item["category"] = Tracker.category(p, t["status"])
        item["started_at"] = _started(p, t, moves[t["id"]])
        items.append(item)
    links = []
    known = set(ids)
    for chunk in range(0, len(ids), 500):
        part = ids[chunk : chunk + 500]
        marks = ",".join("?" * len(part))
        for r in tracker.db.rows(
            "SELECT task_id, other_id FROM relations WHERE kind = 'blocks' "  # noqa: S608
            f"AND task_id IN ({marks})",
            part,
        ):
            if r["other_id"] in known:
                links.append({"from": r["task_id"], "to": r["other_id"]})
    return {
        "project": {"key": p["key"], "name": p["name"], "statuses": p["statuses"]},
        "today": dt.date.today().isoformat(),
        "items": items,
        "links": links,
    }


def history(tracker: Tracker, ref: str) -> dict:
    """One task's story: the key moments in order and the time spent in each status."""
    t = tracker.task(ref)
    p = tracker.db.project(t["project_id"])
    names = {s["id"]: s["name"] for s in p["statuses"]}
    rows = tracker.db.rows(
        "SELECT author, field, old, new, at FROM activity WHERE task_id = ? ORDER BY at, id",
        (t["id"],),
    )
    now = time.time()
    events = []
    moves = [r for r in rows if r["field"] == "status"]
    started = _started(p, t, moves)
    seen_start = False
    for r in rows:
        if r["field"] not in STEPS:
            continue
        e = {"at": r["at"], "author": r["author"], "field": r["field"], "old": r["old"],
             "new": r["new"], "kind": "change"}  # fmt: skip
        if r["field"] in ("created", "imported"):
            e["kind"] = "created"
        elif r["field"] == "status":
            e["old_name"] = names.get(r["old"] or "", r["old"])
            e["new_name"] = names.get(r["new"] or "", r["new"])
            was, cat = Tracker.category(p, r["old"] or ""), Tracker.category(p, r["new"] or "")
            if cat == "done" and was != "done":
                e["kind"] = "done"
            elif was == "done" and cat != "done":
                e["kind"] = "reopened"
            elif cat == "doing" and not seen_start and r["at"] == started:
                e["kind"] = "started"
                seen_start = True
            else:
                e["kind"] = "moved"
        elif r["field"] in ("start", "due"):
            e["kind"] = "scheduled"
        events.append(e)
    if started and not seen_start:
        events.insert(1 if events else 0, {"at": started, "kind": "started", "field": "status",
                                           "author": t["created_by"]})  # fmt: skip
    spans: dict[str, float] = {}
    current = moves[0]["old"] if moves else t["status"]
    since = t["created_at"]
    for m in moves:
        spans[current or ""] = spans.get(current or "", 0) + max(0.0, m["at"] - since)
        current, since = m["new"], m["at"]
    if t.get("done_at") is None:
        spans[current or ""] = spans.get(current or "", 0) + max(0.0, now - since)
    in_status = [
        {"status": s["id"], "name": s["name"], "category": s["category"],
         "seconds": round(spans[s["id"]])}
        for s in p["statuses"] if spans.get(s["id"])
    ]  # fmt: skip
    done = t.get("done_at")
    return {
        "key": t["key"],
        "created_at": t["created_at"],
        "started_at": started,
        "done_at": done,
        "start": t.get("start"),
        "due": t.get("due"),
        "waited": round((started or done or now) - t["created_at"]),
        "worked": round((done or now) - started) if started else None,
        "in_status": in_status,
        "events": events,
    }
