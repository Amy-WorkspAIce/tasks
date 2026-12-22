"""Task templates and intake forms (AMY-43, AMY-71): one feature.

A template belongs to a project and holds a new task's starting values (type, priority,
labels, assignee, status, epic, checklist, description) and, optionally, questions. Editors
make tasks from it ("New from template"). Turning its **form** on gives it a link: people
answer the questions without seeing the board, and each answer becomes a task. Who can
answer: ``members`` (anyone signed in through the hub) or ``public`` (anyone with the link).

Answers go where each question says: the title, the description (as "**Question**: answer",
the default), the due date, the priority, a label, or a custom field. The submitter gets the
task's key and a private status link (``/f/<token>/s/<secret>``) to follow it.
"""

import datetime as dt
import json
import re
import secrets
import time
from collections import deque

from app.access import SERVICE, _actor, current, use
from app.db import Database, new_id
from app.service import PRIORITIES, Tracker, TrackerError

SCHEMA = """
CREATE TABLE IF NOT EXISTS templates (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    intro TEXT NOT NULL DEFAULT '',
    defaults TEXT NOT NULL DEFAULT '{}',
    questions TEXT NOT NULL DEFAULT '[]',
    form TEXT NOT NULL DEFAULT 'off',
    form_token TEXT NOT NULL UNIQUE,
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS templates_by_project ON templates(project_id);
CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    template_id TEXT NOT NULL REFERENCES templates(id) ON DELETE CASCADE,
    task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    secret TEXT NOT NULL UNIQUE,
    submitter TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""

FORM_MODES = ("off", "members", "public")
KINDS = ("short", "long", "choice", "date", "priority")
DEFAULT_KEYS = ("title", "description", "type", "priority", "labels", "assignee", "status",
                "parent_id", "checklist", "estimate")  # fmt: skip
MAX_QUESTIONS = 30
MAX_ANSWER = 10_000
RATE = (10, 600)


def _id(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "q"


class Templates:
    def __init__(self, db: Database, tracker: Tracker):
        self.db = db
        self.t = tracker
        self._hits: dict[str, deque] = {}
        with db.connect() as conn:
            conn.executescript(SCHEMA)

    def _row(self, r: dict | None) -> dict | None:
        if r is None:
            return None
        out = dict(r)
        out["defaults"] = json.loads(out["defaults"])
        out["questions"] = json.loads(out["questions"])
        return out

    def for_project(self, project_ref: str) -> list[dict]:
        p = self.t.project(project_ref)
        rows = self.db.rows(
            "SELECT * FROM templates WHERE project_id = ? ORDER BY name COLLATE NOCASE", (p["id"],)
        )
        return [self._row(r) for r in rows]

    def get(self, tid: str, role: str = "viewer") -> dict:
        tpl = self._row(self.db.one("SELECT * FROM templates WHERE id = ?", (tid,)))
        if tpl is None:
            raise TrackerError("No such template.")
        self.t.project(tpl["project_id"], role)
        return tpl

    def _clean(self, project: dict, body: dict, current_tpl: dict | None = None) -> dict:
        out: dict = {}
        if "name" in body or current_tpl is None:
            name = re.sub(r"\s+", " ", str(body.get("name") or "")).strip()[:80]
            if not name:
                raise TrackerError("A template needs a name.")
            out["name"] = name
        if "intro" in body:
            out["intro"] = str(body.get("intro") or "")[:5000]
        if "defaults" in body:
            d = body.get("defaults") or {}
            if not isinstance(d, dict):
                raise TrackerError("defaults is an object of task fields.")
            d = {k: v for k, v in d.items() if k in DEFAULT_KEYS and v not in (None, "", [])}
            title = d.pop("title", None)
            cleaned = self.t._clean(project, d) if d else {}
            if title is not None:
                cleaned["title"] = str(title).strip()[:300]
            out["defaults"] = cleaned
        if "questions" in body:
            out["questions"] = self._questions(project, body.get("questions") or [])
        if "form" in body:
            form = str(body.get("form") or "off")
            if form not in FORM_MODES:
                raise TrackerError(f"form is one of: {', '.join(FORM_MODES)}.")
            out["form"] = form
        return out

    def _questions(self, project: dict, qs) -> list[dict]:
        if not isinstance(qs, list):
            raise TrackerError("questions is a list.")
        fields = {f["id"]: f for f in project.get("fields") or []}
        out, seen = [], set()
        for q in qs[:MAX_QUESTIONS]:
            label = str((q or {}).get("label") or "").strip()[:200]
            if not label:
                continue
            kind = q.get("kind") or "short"
            if kind not in KINDS:
                raise TrackerError(f"A question's kind is one of: {', '.join(KINDS)}.")
            to = str(q.get("to") or "description")
            if to not in ("title", "description", "due", "priority", "label") and not (
                to.startswith("field:") and to[6:] in fields
            ):
                raise TrackerError(f'"{label}" goes to an unknown place ({to}).')
            qid = str(q.get("id") or _id(label))[:40]
            while qid in seen:
                qid += "-2"
            seen.add(qid)
            options = [str(o).strip()[:100] for o in (q.get("options") or []) if str(o).strip()]
            if kind == "choice" and not options:
                raise TrackerError(f'"{label}" is a choice: give it some options.')
            out.append({
                "id": qid, "label": label, "kind": kind, "to": to,
                "required": bool(q.get("required")) or to == "title",
                "help": str(q.get("help") or "")[:300],
                **({"options": options[:50]} if kind == "choice" else {}),
            })  # fmt: skip
        if sum(q["to"] == "title" for q in out) > 1:
            raise TrackerError("Only one question can be the task's title.")
        return out

    def create(self, project_ref: str, body: dict, by: str) -> dict:
        p = self.t.project(project_ref, "editor")
        clean = self._clean(p, body)
        now = time.time()
        tid = new_id()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO templates VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (tid, p["id"], clean["name"], clean.get("intro", ""),
                 json.dumps(clean.get("defaults", {})), json.dumps(clean.get("questions", [])),
                 clean.get("form", "off"), secrets.token_urlsafe(16), by, now, now),
            )  # fmt: skip
        return self.get(tid)

    def update(self, tid: str, body: dict) -> dict:
        tpl = self.get(tid, "editor")
        p = self.db.project(tpl["project_id"])
        clean = self._clean(p, body, tpl)
        if body.get("new_link"):
            clean["form_token"] = secrets.token_urlsafe(16)
        if not clean:
            return tpl
        clean["updated_at"] = time.time()
        for k in ("defaults", "questions"):
            if k in clean:
                clean[k] = json.dumps(clean[k])
        cols = ", ".join(f"{k} = ?" for k in clean)
        with self.db.connect() as conn:
            conn.execute(f"UPDATE templates SET {cols} WHERE id = ?", (*clean.values(), tid))  # noqa: S608
        return self.get(tid)

    def delete(self, tid: str) -> None:
        self.get(tid, "editor")
        with self.db.connect() as conn:
            conn.execute("DELETE FROM templates WHERE id = ?", (tid,))

    def _fields(self, tpl: dict, answers: dict, *, strict: bool) -> dict:
        """A new task's fields: the template's defaults plus the answers."""
        fields = {k: v for k, v in tpl["defaults"].items()}
        labels = list(fields.get("labels") or [])
        custom: dict = {}
        lines = []
        title = None
        for q in tpl["questions"]:
            raw = answers.get(q["id"])
            value = "" if raw is None else str(raw).strip()[:MAX_ANSWER]
            if not value:
                if q["required"] and strict:
                    raise TrackerError(f'Please answer "{q["label"]}".')
                continue
            if q["kind"] == "choice" and value not in q["options"]:
                raise TrackerError(f'"{value}" isn\'t one of the choices for "{q["label"]}".')
            if q["kind"] == "priority" and value.lower() not in PRIORITIES:
                raise TrackerError(f'"{q["label"]}" is one of: {", ".join(PRIORITIES)}.')
            if q["kind"] == "date":
                try:
                    value = dt.date.fromisoformat(value[:10]).isoformat()
                except ValueError:
                    raise TrackerError(f'"{q["label"]}" needs a date (YYYY-MM-DD).') from None
            to = q["to"]
            if to == "title":
                title = value.replace("\n", " ")[:300]
            elif to == "due":
                fields["due"] = value
            elif to == "priority":
                fields["priority"] = value.lower()
            elif to == "label":
                labels.append(value[:40])
            elif to.startswith("field:"):
                custom[to[6:]] = value
            else:
                body = value if "\n" not in value else "\n" + value
                lines.append(f"**{q['label']}**: {body}")
        base = str(fields.get("description") or "").strip()
        answers_md = "\n\n".join(lines)
        fields["description"] = "\n\n".join(x for x in (base, answers_md) if x)
        fields["title"] = title or tpl["defaults"].get("title") or tpl["name"]
        if labels:
            fields["labels"] = labels
        if custom:
            fields["custom"] = custom
        return fields

    def make_task(self, tid: str, body: dict, by: str, client: str | None = None) -> dict:
        """New from template (editors): defaults, optional answers, then any overrides."""
        tpl = self.get(tid, "editor")
        fields = self._fields(tpl, body.get("answers") or {}, strict=False)
        fields.update({k: v for k, v in (body.get("fields") or {}).items() if v is not None})
        p = self.db.project(tpl["project_id"])
        return self.t.create_task(p["key"], fields, by, client)

    def by_token(self, token: str, signed_in: bool) -> dict:
        tpl = self._row(self.db.one("SELECT * FROM templates WHERE form_token = ?", (token,)))
        if tpl is None or tpl["form"] == "off" or (tpl["form"] == "members" and not signed_in):
            raise TrackerError("This form isn't available.")
        return tpl

    def form(self, token: str, signed_in: bool) -> dict:
        tpl = self.by_token(token, signed_in)
        p = self.db.project(tpl["project_id"])
        return {"name": tpl["name"], "intro": tpl["intro"], "questions": tpl["questions"],
                "project": p["name"], "mode": tpl["form"]}  # fmt: skip

    def _limit(self, client: str) -> None:
        hits = self._hits.setdefault(client, deque())
        now = time.time()
        while hits and hits[0] < now - RATE[1]:
            hits.popleft()
        if len(hits) >= RATE[0]:
            raise TrackerError("Too many submissions from here; try again in a few minutes.")
        hits.append(now)

    def submit(self, token: str, answers: dict, submitter: str | None, client: str,
               name: str = "") -> dict:  # fmt: skip
        """Answer a form. ``submitter`` is the hub username, or None for a public form."""
        tpl = self.by_token(token, submitter is not None)
        if submitter is None:
            self._limit(client)
        fields = self._fields(tpl, answers or {}, strict=True)
        who = submitter or (f"{name.strip()[:60]} (form)" if name.strip() else "form")
        fields["description"] = (
            f"{fields['description']}\n\n_Submitted through the form “{tpl['name']}” by {who}._"
        ).strip()
        p = self.db.project(tpl["project_id"])
        token_ctx = use(SERVICE)
        try:
            task = self.t.create_task(p["key"], fields, who, "form")
        finally:
            _actor.reset(token_ctx)
        secret = secrets.token_urlsafe(16)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO submissions VALUES (?, ?, ?, ?, ?, ?)",
                (new_id(), tpl["id"], task["id"], secret, who, time.time()),
            )
        return {"key": task["key"], "title": task["title"],
                "status_url": f"/f/{token}/s/{secret}"}  # fmt: skip

    def status(self, token: str, secret: str) -> dict:
        row = self.db.one(
            "SELECT s.task_id, t.form_token FROM submissions s JOIN templates t "
            "ON t.id = s.template_id WHERE s.secret = ?",
            (secret,),
        )
        if row is None or not secrets.compare_digest(row["form_token"], token):
            raise TrackerError("No such submission.")
        task = self.db.task(row["task_id"], deleted=True) if row["task_id"] else None
        if task is None or task.get("deleted_at"):
            return {"gone": True}
        p = self.db.project(task["project_id"])
        st = next((s for s in p["statuses"] if s["id"] == task["status"]), None)
        return {
            "key": task["key"], "title": task["title"],
            "status": st["name"] if st else task["status"],
            "done": bool(task.get("done_at")), "updated_at": task["updated_at"],
            "project": p["name"],
        }  # fmt: skip

    def _role(self, project: dict) -> str | None:
        access = self.t.access
        return "owner" if access is None else access.project_role(project, current())

    def forms(self) -> list[dict]:
        """Every form someone can find (AMY-179): forms they can answer (members and public),
        and every form, off ones too, in projects they can see. Request counts only for those
        who can see the project, since the requests are its tasks."""
        rows = self.db.rows(
            "SELECT t.*, p.key AS project_key, p.name AS project_name, p.id AS pid, "
            "(SELECT COUNT(*) FROM submissions s WHERE s.template_id = t.id) AS requests, "
            "(SELECT MAX(created_at) FROM submissions s WHERE s.template_id = t.id) AS last_at "
            "FROM templates t JOIN projects p ON p.id = t.project_id "
            "WHERE p.archived_at IS NULL ORDER BY t.name COLLATE NOCASE"
        )
        out = []
        for r in rows:
            p = self.db.project(r["pid"])
            role = self._role(p)
            sees = role in ("owner", "editor", "viewer")
            if not sees and r["form"] == "off":
                continue
            parent = (
                self.db.task(json.loads(r["defaults"]).get("parent_id") or "") if sees else None
            )
            out.append({
                "id": r["id"], "name": r["name"], "intro": r["intro"], "mode": r["form"],
                "project": r["project_key"], "project_name": r["project_name"],
                "link": f"/f/{r['form_token']}" if r["form"] != "off" else None,
                "can_edit": role in ("owner", "editor"),
                "requests": r["requests"] if sees else None,
                "last_request_at": r["last_at"] if sees else None,
                "files_under": parent["key"] if parent else None,
            })  # fmt: skip
        return out

    def requests(self, tid: str, limit: int = 200) -> dict:
        """What a form has received, newest first: the tasks it made (AMY-179)."""
        tpl = self.get(tid, "viewer")
        p = self.db.project(tpl["project_id"])
        rows = self.db.rows(
            "SELECT s.submitter, s.created_at, s.task_id FROM submissions s "
            "WHERE s.template_id = ? ORDER BY s.created_at DESC LIMIT ?",
            (tid, limit),
        )
        names = {s["id"]: s["name"] for s in p["statuses"]}
        out = []
        for r in rows:
            task = self.db.task(r["task_id"], deleted=True) if r["task_id"] else None
            gone = task is None or bool(task.get("deleted_at"))
            out.append({
                "key": None if gone else task["key"], "title": None if gone else task["title"],
                "status": None if gone else names.get(task["status"], task["status"]),
                "done": bool(task and task.get("done_at")), "gone": gone,
                "by": r["submitter"], "at": r["created_at"],
            })  # fmt: skip
        return {"form": {"id": tpl["id"], "name": tpl["name"], "project": p["key"]},
                "requests": out}  # fmt: skip

    def origins(self, task_ids: list[str] | None = None) -> dict[str, dict]:
        """Which tasks a form made: task id -> {form, form_id, by, at}."""
        sql = ("SELECT s.task_id, s.submitter, s.created_at, t.name, t.id FROM submissions s "
               "JOIN templates t ON t.id = s.template_id WHERE s.task_id IS NOT NULL")  # fmt: skip
        params: list = []
        if task_ids is not None:
            if not task_ids:
                return {}
            sql += f" AND s.task_id IN ({','.join('?' * len(task_ids))})"
            params = list(task_ids)
        rows = self.db.rows(sql, tuple(params))
        return {r["task_id"]: {"form": r["name"], "form_id": r["id"], "by": r["submitter"],
                               "at": r["created_at"]} for r in rows}  # fmt: skip

    @staticmethod
    def who() -> str:
        """Who is answering a form from inside the suite (a hub account, a bot or the key)."""
        return current().username
