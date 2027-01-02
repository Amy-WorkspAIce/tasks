"""A project's home (AMY-110): progress by epic, milestones, recent activity, status updates
(on track / at risk / off track, which Amy can draft), the workload per person by week, and a
portfolio across projects."""

import datetime as dt
import time

from app.db import Database, new_id
from app.service import Tracker, TrackerError

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_updates (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS project_updates_by_project ON project_updates(project_id, created_at);
"""

STATES = {"on_track": "On track", "at_risk": "At risk", "off_track": "Off track"}
WEEKS = 4


def _monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


class Overview:
    def __init__(self, db: Database, tracker: Tracker):
        self.db = db
        self.t = tracker
        with db.connect() as conn:
            conn.executescript(SCHEMA)

    def updates(self, key: str, limit: int = 20) -> list[dict]:
        p = self.t.project(key, "viewer")
        return self.db.rows(
            "SELECT id, status, body, author, created_at FROM project_updates "
            "WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
            (p["id"], limit),
        )

    def post_update(self, key: str, status: str, body: str, by: str) -> dict:
        p = self.t.project(key, "editor")
        if status not in STATES:
            raise TrackerError("The status is on_track, at_risk or off_track.")
        row = {"id": new_id(), "status": status, "body": (body or "").strip()[:10_000],
               "author": by, "created_at": time.time()}  # fmt: skip
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO project_updates VALUES (?, ?, ?, ?, ?, ?)",
                (row["id"], p["id"], status, row["body"], by, row["created_at"]),
            )
        self.t.events.publish({"kind": "project", "type": "status", "id": p["id"], "by": by})
        return row

    @staticmethod
    def _late(t: dict, iso: str) -> bool:
        return bool(t.get("due") and t["due"] < iso and not t.get("done_at"))

    def overview(self, key: str, today: dt.date | None = None) -> dict:
        today = today or dt.date.today()
        iso = today.isoformat()
        p = self.t.project(key, "viewer")
        tasks = self.t.list_tasks(project=p["key"], limit=20_000)
        work = [t for t in tasks if t["type"] not in ("epic", "milestone")]
        open_ = [t for t in work if not t.get("done_at")]
        children: dict[str, list[dict]] = {}
        for t in tasks:
            if t.get("parent_id"):
                children.setdefault(t["parent_id"], []).append(t)
        epics = []
        for e in (t for t in tasks if t["type"] == "epic"):
            kids = children.get(e["id"], [])
            done = sum(1 for k in kids if k.get("done_at"))
            epics.append({"key": e["key"], "title": e["title"], "done": done, "total": len(kids),
                          "closed": bool(e.get("done_at")), "due": e.get("due"),
                          "late": self._late(e, iso)})  # fmt: skip
        epics.sort(
            key=lambda e: (e["closed"], e["total"] == e["done"] and e["total"] > 0, e["key"])
        )
        milestones = sorted(
            ({"key": m["key"], "title": m["title"], "due": m.get("due"),
              "done": bool(m.get("done_at")),
              "late": bool(m.get("due") and m["due"] < iso and not m.get("done_at"))}
             for m in tasks if m["type"] == "milestone"),
            key=lambda m: (m["done"], m["due"] or "9999"),
        )  # fmt: skip
        ids = {t["id"]: t for t in tasks}
        recent = []
        if ids:
            marks = ",".join("?" * min(len(ids), 900))
            rows = self.db.rows(
                "SELECT task_id, author, field, old, new, at FROM activity "  # noqa: S608
                f"WHERE task_id IN ({marks}) ORDER BY at DESC LIMIT 15",
                tuple(list(ids)[:900]),
            )
            recent = [{**r, "key": ids[r["task_id"]]["key"], "title": ids[r["task_id"]]["title"]}
                      for r in rows]  # fmt: skip
        latest = self.db.one(
            "SELECT status, body, author, created_at FROM project_updates WHERE project_id = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (p["id"],),
        )
        return {
            "project": {"key": p["key"], "name": p["name"], "description": p.get("description")},
            "counts": {"open": len(open_), "done": len(work) - len(open_), "total": len(work),
                       "overdue": sum(1 for t in open_ if t.get("due") and t["due"] < iso),
                       "blocked": sum(1 for t in open_ if t.get("blocked")),
                       "unassigned": sum(1 for t in open_ if not t.get("assignee"))},
            "by_status": [{"status": st["id"], "name": st["name"], "category": st["category"],
                           "count": sum(1 for t in work if t["status"] == st["id"])}
                          for st in p["statuses"]],
            "epics": epics, "milestones": milestones, "recent": recent, "status": latest,
            "workload": self.workload(open_, today),
        }  # fmt: skip

    @staticmethod
    def workload(open_: list[dict], today: dt.date) -> dict:
        """Open work per person: overdue, each of the next weeks by due date, and undated."""
        first = _monday(today)
        weeks = [(first + dt.timedelta(weeks=i)).isoformat() for i in range(WEEKS)]
        people: dict[str, dict] = {}
        for t in open_:
            who = t.get("assignee") or ""
            blank = {"who": who, "overdue": 0, "later": 0, "undated": 0, "weeks": [0] * WEEKS,
                     "estimate": 0.0, "open": 0}  # fmt: skip
            row = people.setdefault(who, blank)
            row["open"] += 1
            row["estimate"] += float(t.get("estimate") or 0)
            due = t.get("due")
            if not due:
                row["undated"] += 1
            elif due < today.isoformat():
                row["overdue"] += 1
            else:
                i = (dt.date.fromisoformat(due) - first).days // 7
                if 0 <= i < WEEKS:
                    row["weeks"][i] += 1
                else:
                    row["later"] += 1
        rows = sorted(people.values(), key=lambda r: (r["who"] == "", -r["open"], r["who"]))
        return {"weeks": weeks, "people": rows}

    def portfolio(self, today: dt.date | None = None) -> list[dict]:
        """Every project you can see (not lists), with its progress and latest status."""
        today = today or dt.date.today()
        iso = today.isoformat()
        out = []
        for p in self.t.projects():
            if (p.get("kind") or "project") != "project":
                continue
            tasks = self.t.list_tasks(project=p["key"], limit=20_000)
            work = [t for t in tasks if t["type"] not in ("epic", "milestone")]
            done = sum(1 for t in work if t.get("done_at"))
            nxt = min((m for m in tasks if m["type"] == "milestone" and not m.get("done_at")
                       and m.get("due")), key=lambda m: m["due"], default=None)  # fmt: skip
            latest = self.db.one(
                "SELECT status, created_at FROM project_updates WHERE project_id = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (p["id"],),
            )
            out.append({
                "key": p["key"], "name": p["name"], "owner": p.get("owner"),
                "done": done, "total": len(work),
                "overdue": sum(1 for t in work if not t.get("done_at") and t.get("due")
                               and t["due"] < iso),
                "blocked": sum(1 for t in work if not t.get("done_at") and t.get("blocked")),
                "status": latest["status"] if latest else None,
                "status_at": latest["created_at"] if latest else None,
                "next_milestone": {"key": nxt["key"], "title": nxt["title"], "due": nxt["due"]}
                if nxt else None,
            })  # fmt: skip
        return out
