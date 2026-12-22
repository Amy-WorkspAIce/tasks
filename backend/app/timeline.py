"""Timelines: a project's tasks laid out in time (planned start to due, plus when work really
started and finished), and one task's history (created, started, each move, done) with how
long it spent in each status. Both are rebuilt from the activity log, so they work for
tasks made before start dates existed."""

import datetime as dt
import json
import re
import time

from app.access import AccessError
from app.db import new_id
from app.service import Tracker, TrackerError

STEPS = {"created", "status", "start", "due", "assignee", "sprint_id", "parent_id",
         "blocked_reason", "someday", "imported", "type"}  # fmt: skip
ITEM_FIELDS = ("id", "key", "title", "type", "status", "priority", "assignee", "parent_id",
               "start", "due", "someday", "blocked", "created_at", "done_at",
               "estimate")  # fmt: skip


STALE_BLOCK_DAYS = 3


def blockers(tracker: Tracker, task_id: str) -> list[dict]:
    """The open tasks this one waits on."""
    return tracker.db.rows(
        "SELECT p.key || '-' || b.number AS key, b.title, b.assignee FROM relations r "
        "JOIN tasks b ON b.id = r.task_id JOIN projects p ON p.id = b.project_id "
        "WHERE r.other_id = ? AND r.kind = 'blocks' AND b.done_at IS NULL "
        "AND b.deleted_at IS NULL ORDER BY r.created_at",
        (task_id,),
    )


def blocked_days(t: dict, now: float | None = None) -> int | None:
    """Whole days a task has been blocked, or None when it isn't."""
    since = t.get("blocked_since")
    if not t.get("blocked") or since is None or t.get("done_at"):
        return None
    return int(max(0.0, (now or time.time()) - since) // 86400)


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


def timeline(tracker: Tracker, project_ref: str, include_done: bool = True,
             baseline_id: str | None = None) -> dict:  # fmt: skip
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
        "critical": critical_path(items, links),
        "baseline": compare(tracker, p, items, baseline_id) if baseline_id else None,
    }


MAX_BASELINES = 50


def baselines(tracker: Tracker, project_ref: str) -> list[dict]:
    """A project's saved baselines, newest first (without their dates)."""
    p = tracker.project(project_ref)
    rows = tracker.db.rows(
        "SELECT id, name, dates, created_by, created_at FROM baselines WHERE project_id = ? "
        "ORDER BY created_at DESC",
        (p["id"],),
    )
    return [{"id": r["id"], "name": r["name"], "created_by": r["created_by"],
             "created_at": r["created_at"], "tasks": len(json.loads(r["dates"]))}
            for r in rows]  # fmt: skip


def save_baseline(tracker: Tracker, project_ref: str, name: str = "", by: str = "you") -> dict:
    """Keep every dated task's start and due as they are now, to compare against later."""
    p = tracker.project(project_ref, "editor")
    have = tracker.db.one("SELECT count(*) AS n FROM baselines WHERE project_id = ?", (p["id"],))
    if have and have["n"] >= MAX_BASELINES:
        raise TrackerError(f"{p['key']} has {MAX_BASELINES} baselines; delete an old one first.")
    dates = {
        r["id"]: [r["start"], r["due"]]
        for r in tracker.db.rows(
            "SELECT id, start, due FROM tasks WHERE project_id = ? AND deleted_at IS NULL "
            "AND (start IS NOT NULL OR due IS NOT NULL)",
            (p["id"],),
        )
    }
    if not dates:
        raise TrackerError(f"Nothing in {p['key']} has a start or due date to keep yet.")
    now = time.time()
    day = dt.date.today()
    name = re.sub(r"\s+", " ", name or "").strip()[:80] or f"Baseline {day:%b} {day.day}"
    bid = new_id()
    with tracker.db.connect() as conn:
        conn.execute(
            "INSERT INTO baselines (id, project_id, name, dates, created_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (bid, p["id"], name, json.dumps(dates), by, now),
        )
    return {"id": bid, "name": name, "created_by": by, "created_at": now, "tasks": len(dates)}


def delete_baseline(tracker: Tracker, project_ref: str, baseline_id: str) -> None:
    p = tracker.project(project_ref, "owner")
    with tracker.db.connect() as conn:
        gone = conn.execute(
            "DELETE FROM baselines WHERE id = ? AND project_id = ?", (baseline_id, p["id"])
        ).rowcount
    if not gone:
        raise TrackerError(f"No baseline {baseline_id!r} in {p['key']}.")


def _end(pair: list | tuple) -> str | None:
    return pair[1] or pair[0]


def compare(tracker: Tracker, p: dict, items: list[dict], baseline_id: str) -> dict:
    """A baseline next to today's dates: each task's dates then, and what slipped (its due,
    or its start when it has no due, moved later) or came in early, by how many days."""
    row = tracker.db.one(
        "SELECT * FROM baselines WHERE id = ? AND project_id = ?", (baseline_id, p["id"])
    )
    if row is None:
        raise TrackerError(f"No baseline {baseline_id!r} in {p['key']}.")
    then: dict[str, list] = json.loads(row["dates"])
    now = {i["id"]: i for i in items}
    changed, added = [], []
    for tid, pair in then.items():
        i = now.get(tid)
        if i is None:
            continue
        was, is_ = _end(pair), i.get("due") or i.get("start")
        if not was or not is_ or was == is_:
            continue
        days = (dt.date.fromisoformat(is_) - dt.date.fromisoformat(was)).days
        changed.append({"id": tid, "key": i["key"], "title": i["title"], "was": pair,
                        "now": [i.get("start"), i.get("due")], "days": days})  # fmt: skip
    for i in items:
        if i["id"] not in then and (i.get("start") or i.get("due")):
            added.append({"id": i["id"], "key": i["key"], "title": i["title"]})
    changed.sort(key=lambda c: -c["days"])
    ends_then = [d for pair in then.values() if (d := _end(pair))]
    ends_now = [d for i in items if i["id"] in then and (d := i.get("due") or i.get("start"))]
    return {
        "id": row["id"], "name": row["name"], "created_at": row["created_at"],
        "created_by": row["created_by"], "dates": then,
        "slipped": [c for c in changed if c["days"] > 0],
        "early": [c for c in changed if c["days"] < 0],
        "added": added,
        "finish_then": max(ends_then) if ends_then else None,
        "finish_now": max(ends_now) if ends_now else None,
    }  # fmt: skip


def slipped_line(tracker: Tracker, project_ref: str) -> str | None:
    """For Amy: what slipped since the newest baseline, in one line."""
    latest = baselines(tracker, project_ref)
    if not latest:
        return None
    data = timeline(tracker, project_ref, True, latest[0]["id"])
    b = data["baseline"]
    when = dt.datetime.fromtimestamp(b["created_at"]).date().isoformat()
    if not b["slipped"]:
        return f'Slipped since baseline "{b["name"]}" ({when}): nothing.'
    parts = [f"{c['key']} +{c['days']}d" for c in b["slipped"][:15]]
    more = f" and {len(b['slipped']) - 15} more" if len(b["slipped"]) > 15 else ""
    return f'Slipped since baseline "{b["name"]}" ({when}): {", ".join(parts)}{more}.'


def _span(i: dict) -> tuple[dt.date, dt.date] | None:
    """A task's planned days: start to due (a milestone, or a task with one date, is a day)."""
    if i.get("type") == "milestone":
        return (dt.date.fromisoformat(i["due"]),) * 2 if i.get("due") else None
    first, last = i.get("start") or i.get("due"), i.get("due") or i.get("start")
    if not first:
        return None
    return dt.date.fromisoformat(first), dt.date.fromisoformat(last)


def critical_path(items: list[dict], links: list[dict]) -> list[str]:
    """The chains of open, dated tasks that decide when the project ends: from the task that
    ends last, and from each open milestone, walk back through what blocks it, always taking
    the blocker that finishes latest (the one actually holding it up). Only chains of two or
    more tasks count; a lone task isn't a path."""
    live = {i["id"]: i for i in items if i.get("category") != "done" and _span(i)}
    before: dict[str, list[str]] = {}
    for x in links:
        if x["from"] in live and x["to"] in live:
            before.setdefault(x["to"], []).append(x["from"])
    if not before:
        return []
    ends = [max(live, key=lambda k: (_span(live[k])[1], k in before))]
    ends += [k for k, i in live.items() if i.get("type") == "milestone"]
    out: list[str] = []
    for end in ends:
        chain, cur = [end], end
        while before.get(cur):
            cur = max(before[cur], key=lambda k: _span(live[k])[1])
            if cur in chain:
                break
            chain.append(cur)
        if len(chain) > 1:
            out += [k for k in chain if k not in out]
    return out


def push_dependents(tracker: Tracker, ref: str, by: str = "you", client: str | None = None,
                    dry_run: bool = False) -> dict:  # fmt: skip
    """Move the open tasks a task blocks (and theirs, down the chain) just far enough that each
    starts the day after its blocker ends, keeping each one's length. Tasks with room to spare
    stay put. Returns the moves ({key, title, start, due, was_start, was_due, days}) and the
    tasks that needed moving but the person asking can't change."""
    root = tracker.task(ref)
    dates: dict[str, dict] = {root["id"]: root}
    moves: dict[str, dict] = {}
    locked: list[str] = []
    queue = [root["id"]]
    for _ in range(5000):
        if not queue:
            break
        cur = dates[queue.pop(0)]
        span = _span(cur)
        if not span:
            continue
        for r in tracker.db.rows(
            "SELECT other_id FROM relations WHERE task_id = ? AND kind = 'blocks'", (cur["id"],)
        ):
            nxt = dates.get(r["other_id"]) or tracker.db.task(r["other_id"])
            if nxt is None or nxt.get("done_at") or nxt["id"] == root["id"]:
                continue
            dates.setdefault(nxt["id"], nxt)
            theirs = _span(nxt)
            if not theirs or theirs[0] > span[1]:
                continue
            try:
                tracker.task(nxt["id"], "editor")
            except (AccessError, TrackerError):
                if nxt["key"] not in locked:
                    locked.append(nxt["key"])
                continue
            days = (span[1] - theirs[0]).days + 1
            moved = dict(nxt)
            for f in ("start", "due"):
                if nxt.get(f) and not (f == "start" and nxt.get("type") == "milestone"):
                    moved[f] = (dt.date.fromisoformat(nxt[f]) + dt.timedelta(days=days)).isoformat()
            first = moves.get(nxt["id"])
            moves[nxt["id"]] = {
                "key": nxt["key"], "title": nxt["title"],
                "start": moved.get("start"), "due": moved.get("due"),
                "was_start": first["was_start"] if first else nxt.get("start"),
                "was_due": first["was_due"] if first else nxt.get("due"),
            }  # fmt: skip
            dates[nxt["id"]] = moved
            queue.append(nxt["id"])
    out = []
    for m in moves.values():
        old, new = m["was_due"] or m["was_start"], m["due"] or m["start"]
        m["days"] = (dt.date.fromisoformat(new) - dt.date.fromisoformat(old)).days
        out.append(m)
    if not dry_run:
        for m in out:
            tracker.update_task(m["key"], {"start": m["start"], "due": m["due"]}, by, client)
    return {"key": root["key"], "moves": out, "locked": locked, "applied": not dry_run}


def time_in_status(t: dict, moves: list[dict], now: float) -> dict[str, float]:
    """Seconds a task spent in each status, from its status moves (the current one counts up
    to now unless it's done)."""
    spans: dict[str, float] = {}
    current = moves[0]["old"] if moves else t["status"]
    since = t["created_at"]
    for m in moves:
        spans[current or ""] = spans.get(current or "", 0) + max(0.0, m["at"] - since)
        current, since = m["new"], m["at"]
    if t.get("done_at") is None:
        spans[current or ""] = spans.get(current or "", 0) + max(0.0, now - since)
    return spans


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
    spans = time_in_status(t, moves, now)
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
