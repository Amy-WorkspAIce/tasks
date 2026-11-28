"""Everything the web API and Amy's tools do to projects, tasks, sprints and notes: the rules
(validation, numbering, workflow, ranks, the activity log) plus change events."""

import asyncio
import datetime as dt
import re
import time
from collections import defaultdict

from app.db import Database

ALL = "*"

TYPES = ("task", "bug", "story", "epic")
PRIORITIES = ("urgent", "high", "medium", "low", "none")
CATEGORIES = ("todo", "doing", "done")
DEFAULT_STATUSES = [
    {"id": "todo", "name": "To do", "category": "todo"},
    {"id": "doing", "name": "In progress", "category": "doing"},
    {"id": "review", "name": "In review", "category": "doing"},
    {"id": "done", "name": "Done", "category": "done"},
]
KEY = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
EDITABLE = ("title", "description", "type", "status", "priority", "assignee", "labels", "due",
            "estimate", "sprint_id", "parent_id", "checklist")  # fmt: skip


class TrackerError(ValueError):
    """Something that doesn't fit; the message says how to fix it."""


class Events:
    """Change notices for open pages (server-sent events)."""

    def __init__(self):
        self.queues: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def publish(self, event: dict) -> None:
        for q in list(self.queues.get(ALL, ())):
            if not q.full():
                q.put_nowait(event)

    def subscribe(self, channel: str = ALL) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.queues[channel].add(q)
        return q

    def unsubscribe(self, channel: str, q: asyncio.Queue) -> None:
        self.queues[channel].discard(q)
        if not self.queues[channel]:
            self.queues.pop(channel, None)


def _date(v) -> str | None:
    if v in (None, ""):
        return None
    try:
        return dt.date.fromisoformat(str(v)[:10]).isoformat()
    except ValueError as exc:
        raise TrackerError(f'"{v}" isn\'t a date; use YYYY-MM-DD.') from exc


def _labels(v) -> list[str]:
    if v in (None, ""):
        return []
    items = v if isinstance(v, list) else str(v).split(",")
    out: list[str] = []
    for x in items:
        x = str(x).strip().lstrip("#").lower()[:40]
        if x and x not in out:
            out.append(x)
    return out[:20]


def _checklist(v) -> list[dict]:
    if not isinstance(v, list):
        raise TrackerError('A checklist is a list: [{"text": "Draft", "done": false}].')
    out = []
    for item in v[:100]:
        if isinstance(item, str):
            item = {"text": item}
        text = str((item or {}).get("text") or "").strip()[:500]
        if text:
            out.append({"text": text, "done": bool(item.get("done"))})
    return out


def _show(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, list):
        if v and isinstance(v[0], dict):
            return f"{sum(1 for i in v if i.get('done'))}/{len(v)} done"
        return ", ".join(map(str, v))
    return str(v)


class Tracker:
    def __init__(self, db: Database, events: Events):
        self.db = db
        self.events = events

    def _changed(self, kind: str, action: str, item: dict, by: str, client: str | None = None):
        self.events.publish({"kind": kind, "type": action, "id": item.get("id"),
                             "project": item.get("project_id"), "by": by, "client": client})  # fmt: skip

    # ---- projects ----

    def ensure_default(self) -> None:
        if not self.db.projects() and not self.db.projects(archived=True):
            self.create_project("ME", "My tasks", "Your own to-dos.", by="you")

    def project(self, ref: str) -> dict:
        p = self.db.project((ref or "").strip())
        if p is None:
            keys = ", ".join(f'{x["key"]} ("{x["name"]}")' for x in self.db.projects())
            raise TrackerError(f'No project "{ref}". Projects: {keys or "none yet"}.')
        return p

    def create_project(self, key: str, name: str, description: str = "", statuses=None,
                       by: str = "you") -> dict:  # fmt: skip
        key = (key or "").strip().upper()
        if not KEY.match(key):
            raise TrackerError(
                "A project key is 2-10 letters or digits, starting with a letter (like WEB)."
            )
        if self.db.project(key):
            raise TrackerError(f"There is already a project with the key {key}.")
        name = (name or "").strip()[:120] or key
        p = self.db.insert_project(key, name, (description or "")[:5000],
                                   self._statuses(statuses) if statuses else DEFAULT_STATUSES)  # fmt: skip
        self._changed("project", "created", p, by)
        return p

    def _statuses(self, statuses) -> list[dict]:
        if not isinstance(statuses, list) or not statuses:
            raise TrackerError("Give at least one status.")
        out, seen = [], set()
        for s in statuses[:20]:
            if isinstance(s, str):
                s = {"name": s}
            name = str(s.get("name") or "").strip()[:40]
            if not name:
                continue
            sid = str(s.get("id") or re.sub(r"\W+", "-", name.lower()).strip("-") or "s")[:40]
            while sid in seen:
                sid += "-2"
            seen.add(sid)
            cat = s.get("category")
            if cat not in CATEGORIES:
                low = name.lower()
                cat = (
                    "done"
                    if low in ("done", "closed", "complete", "completed", "finished")
                    else ("todo" if low in ("to do", "todo", "backlog", "open", "new") else "doing")
                )
            out.append({"id": sid, "name": name, "category": cat})
        if not any(s["category"] == "done" for s in out):
            raise TrackerError("One status needs to mean done (category done).")
        return out

    def update_project(self, ref: str, fields: dict, by: str = "you") -> dict:
        p = self.project(ref)
        change: dict = {}
        if fields.get("name") is not None:
            change["name"] = str(fields["name"]).strip()[:120] or p["name"]
        if fields.get("description") is not None:
            change["description"] = str(fields["description"])[:5000]
        if fields.get("statuses") is not None:
            statuses = self._statuses(fields["statuses"])
            change["statuses"] = statuses
            ids = {s["id"] for s in statuses}
            orphans = self.db.find_tasks(["t.project_id = ?"], [p["id"]], "t.rank", 100_000)
            for t in orphans:
                if t["status"] not in ids:  # its status was removed: back to the first one
                    self.db.update_task(t["id"], {"status": statuses[0]["id"]}, by,
                                        [("status", t["status"], statuses[0]["id"])])  # fmt: skip
        if fields.get("archived") is not None:
            change["archived_at"] = time.time() if fields["archived"] else None
        p = self.db.update_project(p["id"], change)
        self._changed("project", "changed", p, by)
        return p

    # ---- tasks ----

    def task(self, ref: str) -> dict:
        t = self.db.task(ref)
        if t is None:
            raise TrackerError(
                f'No task "{ref}". Use list_tasks to find it (keys look like WEB-12).'
            )
        return t

    def detail(self, t: dict) -> dict:
        """A task with its comments, activity, subtasks and parent."""
        subs = self.db.find_tasks(["t.parent_id = ?"], [t["id"]], "t.rank", 200)
        parent = self.db.task(t["parent_id"]) if t["parent_id"] else None
        sprint = self.db.sprint(t["sprint_id"]) if t["sprint_id"] else None
        return {
            **t,
            "comments": self.db.comments(t["id"]),
            "activity": self.db.activity(t["id"]),
            "children": [_brief(s) for s in subs],
            "parent": _brief(parent) if parent else None,
            "sprint": sprint,
        }

    def _clean(self, p: dict, fields: dict, current: dict | None = None) -> dict:
        out: dict = {}
        for k, v in fields.items():
            if k not in EDITABLE:
                continue
            if k == "title":
                v = re.sub(r"\s+", " ", str(v or "")).strip()[:300]
                if not v:
                    raise TrackerError("A task needs a title.")
            elif k == "description":
                v = str(v or "")[:50_000]
            elif k == "type":
                v = str(v or "task").lower()
                if v not in TYPES:
                    raise TrackerError(f"type is one of: {', '.join(TYPES)}.")
            elif k == "priority":
                v = str(v or "none").lower()
                if v not in PRIORITIES:
                    raise TrackerError(f"priority is one of: {', '.join(PRIORITIES)}.")
            elif k == "status":
                v = self.status_id(p, v)
            elif k == "assignee":
                v = str(v or "").strip()[:60]
                v = v.lower() if v.lower() in ("me", "amy") else v
            elif k == "labels":
                v = _labels(v)
            elif k == "due":
                v = _date(v)
            elif k == "estimate":
                if v in (None, ""):
                    v = None
                else:
                    try:
                        v = max(0.0, float(v))
                    except (TypeError, ValueError) as exc:
                        raise TrackerError("estimate is a number (points or hours).") from exc
            elif k == "sprint_id":
                if v in (None, "", "backlog"):
                    v = None
                else:
                    s = self.db.sprint(str(v)) or next(
                        (
                            x
                            for x in self.db.sprints(p["id"])
                            if x["name"].lower() == str(v).lower()
                        ),
                        None,
                    )
                    if s is None or s["project_id"] != p["id"]:
                        raise TrackerError(f'No sprint "{v}" in {p["key"]}. Use list_sprints.')
                    if s["state"] == "closed":
                        raise TrackerError(f'Sprint "{s["name"]}" is closed.')
                    v = s["id"]
            elif k == "parent_id":
                if v in (None, ""):
                    v = None
                else:
                    par = self.db.task(str(v))
                    if par is None or par["project_id"] != p["id"]:
                        raise TrackerError(f'No task "{v}" in {p["key"]} to put this under.')
                    if current and (
                        par["id"] == current["id"] or self._descends(par, current["id"])
                    ):
                        raise TrackerError("A task can't be under itself.")
                    v = par["id"]
            elif k == "checklist":
                v = _checklist(v)
            out[k] = v
        return out

    def _descends(self, t: dict, ancestor: str) -> bool:
        seen = 0
        while t and t.get("parent_id") and seen < 50:
            if t["parent_id"] == ancestor:
                return True
            t = self.db.task(t["parent_id"])
            seen += 1
        return False

    def status_id(self, p: dict, value) -> str:
        v = str(value or "").strip().lower()
        for s in p["statuses"]:
            if v in (s["id"].lower(), s["name"].lower()):
                return s["id"]
        names = ", ".join(f'"{s["name"]}"' for s in p["statuses"])
        raise TrackerError(f'No status "{value}" in {p["key"]}. Its statuses: {names}.')

    @staticmethod
    def category(p: dict, status: str) -> str:
        return next((s["category"] for s in p["statuses"] if s["id"] == status), "todo")

    def create_task(self, project_ref: str, fields: dict, by: str = "you",
                    client: str | None = None) -> dict:  # fmt: skip
        p = self.project(project_ref)
        clean = self._clean(p, {"type": "task", "priority": "none", **fields})
        if "title" not in clean:
            raise TrackerError("A task needs a title.")
        clean.setdefault("status", p["statuses"][0]["id"])
        if self.category(p, clean["status"]) == "done":
            clean["done_at"] = time.time()
        t = self.db.insert_task(p["id"], clean, by)
        self._changed("task", "created", t, by, client)
        return t

    def update_task(
        self, ref: str, fields: dict, by: str = "you", client: str | None = None
    ) -> dict:
        t = self.task(ref)
        p = self.project(t["project_id"])
        clean = self._clean(p, fields, current=t)
        change = {k: v for k, v in clean.items() if t.get(k) != v}
        if not change:
            return t
        log = []
        for k, v in change.items():
            old, new = t.get(k), v
            if k == "description":
                old, new = None, None  # just "changed the description"
            elif k == "sprint_id":
                old = (self.db.sprint(old) or {}).get("name") if old else None
                new = (self.db.sprint(new) or {}).get("name") if new else None
            elif k == "parent_id":
                old = (self.db.task(old) or {}).get("key") if old else None
                new = (self.db.task(new) or {}).get("key") if new else None
            log.append((k, _show(old), _show(new)))
        if "status" in change:
            was = self.category(p, t["status"]) == "done"
            now = self.category(p, change["status"]) == "done"
            if now and not was:
                change["done_at"] = time.time()
            elif was and not now:
                change["done_at"] = None
            if "rank" not in change:
                change["rank"] = self.db.neighbours_rank(p["id"], change["status"], None, t["id"])
        t = self.db.update_task(t["id"], change, by, log)
        self._changed("task", "changed", t, by, client)
        return t

    def move_task(self, ref: str, status: str, after: str | None, by: str = "you",
                  client: str | None = None) -> dict:  # fmt: skip
        """Put a task in a status column, right after another task (at the top if None)."""
        t = self.task(ref)
        p = self.project(t["project_id"])
        sid = self.status_id(p, status)
        after_id = self.db.task(after)["id"] if after and self.db.task(after) else None
        rank = self.db.neighbours_rank(p["id"], sid, after_id, t["id"])
        if sid != t["status"]:
            t = self.update_task(t["id"], {"status": sid}, by, client)
        t = self.db.update_task(t["id"], {"rank": rank}, by, [])
        self._changed("task", "changed", t, by, client)
        return t

    def complete(
        self, ref: str, done: bool = True, by: str = "you", client: str | None = None
    ) -> dict:
        t = self.task(ref)
        p = self.project(t["project_id"])
        want = "done" if done else "todo"
        target = (
            next(s["id"] for s in p["statuses"] if s["category"] == want)
            if any(s["category"] == want for s in p["statuses"])
            else p["statuses"][0]["id"]
        )
        return self.update_task(t["id"], {"status": target}, by, client)

    def comment(self, ref: str, body: str, by: str = "you", client: str | None = None) -> dict:
        t = self.task(ref)
        body = (body or "").strip()[:20_000]
        if not body:
            raise TrackerError("A comment needs some text.")
        c = self.db.add_comment(t["id"], by, body)
        self._changed("task", "changed", t, by, client)
        return c

    def delete_task(self, ref: str, by: str = "you") -> dict:
        t = self.task(ref)
        self.db.set_deleted("tasks", t["id"], True)
        self._changed("task", "deleted", t, by)
        return t

    def restore_task(self, tid: str, by: str = "you") -> bool:
        ok = self.db.set_deleted("tasks", tid, False)
        if ok:
            self._changed("task", "created", {"id": tid}, by)
        return ok

    def list_tasks(self, *, project: str | None = None, status: str | None = None,
                   assignee: str | None = None, sprint: str | None = None, query: str = "",
                   due: str | None = None, label: str | None = None, include_done: bool = True,
                   parent: str | None = None, priority: str | None = None,
                   limit: int = 2000) -> list[dict]:  # fmt: skip
        where: list[str] = []
        params: list = []
        p = None
        if project:
            p = self.project(project)
            where.append("t.project_id = ?")
            params.append(p["id"])
        if status:
            if p is None:
                raise TrackerError("Filtering by status needs a project.")
            where.append("t.status = ?")
            params.append(self.status_id(p, status))
        if assignee:
            a = assignee.strip().lstrip("@")
            if a.lower() in ("none", "nobody", "unassigned"):
                where.append("t.assignee = ''")
            else:
                where.append("lower(t.assignee) = lower(?)")
                params.append(a)
        if sprint:
            if sprint == "backlog":
                where.append("t.sprint_id IS NULL")
            elif sprint == "active":
                where.append("t.sprint_id IN (SELECT id FROM sprints WHERE state = 'active')")
            else:
                where.append("t.sprint_id = ?")
                params.append(sprint)
        if priority:
            where.append("t.priority = ?")
            params.append(priority.lower())
        if label:
            where.append("t.labels LIKE ?")
            params.append(f'%"{label.lower().lstrip("#")}"%')
        if parent:
            par = self.task(parent)
            where.append("t.parent_id = ?")
            params.append(par["id"])
        today = dt.date.today()
        if due == "overdue":
            where.append("t.due < ?")
            params.append(today.isoformat())
        elif due == "today":
            where.append("t.due <= ?")
            params.append(today.isoformat())
        elif due == "week":
            where.append("t.due <= ?")
            params.append((today + dt.timedelta(days=7)).isoformat())
        elif due == "none":
            where.append("t.due IS NULL")
        if not include_done:
            where.append("t.done_at IS NULL")
        for w in query.lower().split()[:8]:
            where.append(
                "(lower(t.title) LIKE ? OR lower(t.description) LIKE ? OR lower(p.key || '-' || t.number) = ?)"
            )
            params += [f"%{w}%", f"%{w}%", w]
        return self.db.find_tasks(where, params, "t.rank, t.created_at", limit)

    # ---- sprints ----

    def create_sprint(self, project_ref: str, name: str = "", goal: str = "", start=None,
                      end=None, by: str = "you") -> dict:  # fmt: skip
        p = self.project(project_ref)
        n = len(self.db.sprints(p["id"], include_closed=True)) + 1
        s = self.db.insert_sprint(p["id"], (name or "").strip()[:80] or f"{p['key']} Sprint {n}",
                                  (goal or "")[:1000], _date(start), _date(end))  # fmt: skip
        self._changed("sprint", "created", s, by)
        return s

    def sprint(self, ref: str, project: dict | None = None) -> dict:
        s = self.db.sprint(ref)
        if s is None and project:
            s = next(
                (
                    x
                    for x in self.db.sprints(project["id"], True)
                    if x["name"].lower() == ref.lower()
                ),
                None,
            )
        if s is None:
            raise TrackerError(f'No sprint "{ref}". Use list_sprints.')
        return s

    def update_sprint(self, ref: str, fields: dict, by: str = "you") -> dict:
        s = self.sprint(ref)
        change: dict = {}
        for k in ("name", "goal"):
            if fields.get(k) is not None:
                change[k] = str(fields[k])[:1000]
        for k in ("start", "end"):
            if k in fields:
                change[k] = _date(fields[k])
        state = fields.get("state")
        if state == "active" and s["state"] != "active":
            active = [x for x in self.db.sprints(s["project_id"]) if x["state"] == "active"]
            if active:
                raise TrackerError(
                    f'Sprint "{active[0]["name"]}" is already running; complete it first.'
                )
            if s["state"] == "closed":
                raise TrackerError("That sprint is closed.")
            change["state"] = "active"
            change.setdefault("start", s["start"] or dt.date.today().isoformat())
            if not s["end"] and "end" not in fields:
                change["end"] = (dt.date.today() + dt.timedelta(days=14)).isoformat()
        elif state == "closed" and s["state"] != "closed":
            # Unfinished tasks go to another sprint, or back to the backlog.
            target = fields.get("move_open_to")
            target_id = self.sprint(target)["id"] if target and target != "backlog" else None
            for t in self.db.find_tasks(
                ["t.sprint_id = ?", "t.done_at IS NULL"], [s["id"]], "t.rank", 10_000
            ):
                self.db.update_task(t["id"], {"sprint_id": target_id}, by,
                                    [("sprint_id", s["name"], self.db.sprint(target_id)["name"] if target_id else None)])  # fmt: skip
            change |= {"state": "closed", "closed_at": time.time()}
        elif state not in (None, s["state"]):
            raise TrackerError("A sprint's state goes planned → active → closed.")
        if change:
            s = self.db.update_sprint(s["id"], change)
        self._changed("sprint", "changed", s, by)
        return s

    # ---- notes ----

    def note(self, ref: str) -> dict:
        ref = (ref or "").strip()
        n = self.db.note(ref)
        if n is None:
            found = self.db.notes(query="")
            exact = [x for x in found if x["title"].lower() == ref.lower()]
            near = exact or [x for x in found if ref.lower() and ref.lower() in x["title"].lower()]
            n = self.db.note(near[0]["id"]) if near else None
        if n is None:
            raise TrackerError(f'No note "{ref}". Use list_notes to find it.')
        return n

    def create_note(self, title: str, body: str = "", project: str | None = None, by: str = "you",
                    client: str | None = None) -> dict:  # fmt: skip
        pid = self.project(project)["id"] if project else None
        n = self.db.insert_note(
            (title or "").strip()[:300] or "Untitled", (body or "")[:200_000], pid, by
        )
        self._changed("note", "created", n, by, client)
        return n

    def update_note(self, ref: str, fields: dict, by: str = "you", client: str | None = None,
                    new_revision: bool = False) -> dict:  # fmt: skip
        n = self.note(ref)
        change: dict = {}
        if fields.get("title") is not None:
            change["title"] = str(fields["title"]).strip()[:300] or n["title"]
        if fields.get("body") is not None:
            change["body"] = str(fields["body"])[:200_000]
        if fields.get("pinned") is not None:
            change["pinned"] = bool(fields["pinned"])
        if "project" in fields:
            change["project_id"] = (
                self.project(fields["project"])["id"] if fields["project"] else None
            )
        n = self.db.update_note(n["id"], change, by, new_revision)
        self._changed("note", "changed", n, by, client)
        return n

    def delete_note(self, ref: str, by: str = "you") -> dict:
        n = self.note(ref)
        self.db.set_deleted("notes", n["id"], True)
        self._changed("note", "deleted", n, by)
        return n


def _brief(t: dict) -> dict:
    return {k: t[k] for k in ("id", "key", "title", "status", "priority", "assignee", "due",
                              "done_at", "type")}  # fmt: skip
