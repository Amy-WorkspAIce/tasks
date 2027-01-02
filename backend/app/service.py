"""Everything the web API and Amy's tools do to projects, tasks, sprints and notes: the rules
(validation, numbering, workflow, ranks, the activity log) plus change events."""

import asyncio
import datetime as dt
import json
import re
import time
from collections import defaultdict
from urllib.parse import urlsplit

from app import recur
from app.db import Database
from app.github import GitHubError, clean_sources

ALL = "*"

TYPES = ("task", "bug", "story", "epic", "milestone")
PRIORITIES = ("urgent", "high", "medium", "low", "none")
CATEGORIES = ("todo", "doing", "done")
DEFAULT_STATUSES = [
    {"id": "todo", "name": "To do", "category": "todo"},
    {"id": "doing", "name": "In progress", "category": "doing"},
    {"id": "review", "name": "In review", "category": "doing"},
    {"id": "done", "name": "Done", "category": "done"},
]
KEY = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
KINDS = ("list", "project")
INBOX = "Where new to-dos land. Move them to a list or project when you're ready."
EDITABLE = ("title", "description", "type", "status", "priority", "assignee", "labels", "due",
            "estimate", "sprint_id", "parent_id", "checklist", "repeat", "remind_at", "custom",
            "links", "blocked_reason", "start", "someday", "reminders", "habit",
            "section_id")  # fmt: skip
FIELD_TYPES = ("text", "number", "date", "select", "checkbox")
MANAGE_SCOPE = "projects:admin"
RELATIONS = {
    "blocks": ("blocks", 1), "blocked_by": ("blocks", -1), "duplicates": ("duplicates", 1),
    "duplicated_by": ("duplicates", -1), "relates": ("relates", 1),
}  # fmt: skip
RELATION_NAMES = {("blocks", 1): "blocks", ("blocks", -1): "blocked by",
                  ("duplicates", 1): "duplicates", ("duplicates", -1): "duplicated by",
                  ("relates", 1): "relates to", ("relates", -1): "relates to"}  # fmt: skip


class TrackerError(ValueError):
    """Something that doesn't fit; the message says how to fix it."""

    attachments = None


class Events:
    """Change notices for open pages (server-sent events)."""

    def __init__(self):
        self.queues: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def publish(self, event: dict) -> None:
        self.publish_to(ALL, event)

    def publish_to(self, channel: str, event: dict) -> None:
        for q in list(self.queues.get(channel, ())):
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


def _remind(v) -> str | None:
    if v in (None, ""):
        return None
    text = str(v).strip().replace(" ", "T")
    try:
        return dt.datetime.fromisoformat(text[:16]).strftime("%Y-%m-%dT%H:%M")
    except ValueError as exc:
        raise TrackerError(f'"{v}" isn\'t a date and time; use YYYY-MM-DDTHH:MM.') from exc


MAX_REMINDERS = 10
DAY_TIME = dt.time(9, 0)


def _reminders(v) -> list[dict]:
    """Extra reminders (AMY-105): at a time ({"at": "YYYY-MM-DDTHH:MM"}), or a number of
    minutes before the due or start date ({"before": 60, "of": "due"}; 0 is "at start")."""
    if v in (None, ""):
        return []
    if not isinstance(v, list):
        raise TrackerError("reminders is a list.")
    out: list[dict] = []
    for item in v[:MAX_REMINDERS]:
        if not isinstance(item, dict):
            raise TrackerError('Each reminder is {"at": ...} or {"before": minutes, "of": "due"}.')
        if item.get("at"):
            r = {"at": _remind(item["at"])}
        else:
            of = str(item.get("of") or "due")
            if of not in ("due", "start"):
                raise TrackerError('A reminder is before the "due" or "start" date.')
            try:
                before = int(item.get("before") or 0)
            except (TypeError, ValueError) as exc:
                raise TrackerError("before is a number of minutes.") from exc
            if not 0 <= before <= 60 * 24 * 60:
                raise TrackerError("A reminder is at most 60 days before.")
            r = {"before": before, "of": of}
        if r not in out:
            out.append(r)
    return out


def reminder_times(t: dict, day_time: dt.time = DAY_TIME) -> list[tuple[str, dict]]:
    """When a task's reminders go off (YYYY-MM-DDTHH:MM, the rule). Dates without a time
    count from day_time (9:00), so "1 day before due" is the day before at 9:00."""
    out = []
    for r in t.get("reminders") or []:
        if r.get("at"):
            out.append((r["at"], r))
            continue
        anchor = t.get(r.get("of") or "due")
        if not anchor:
            continue
        at = dt.datetime.combine(dt.date.fromisoformat(anchor[:10]), day_time)
        out.append(((at - dt.timedelta(minutes=r["before"])).strftime("%Y-%m-%dT%H:%M"), r))
    return sorted(out, key=lambda x: x[0])


def reminder_text(r: dict) -> str:
    if r.get("at"):
        return f"at {r['at'].replace('T', ' ')}"
    m, of = r["before"], r["of"]
    if m == 0:
        return f"on the {of} date"
    for size, word in ((10080, "week"), (1440, "day"), (60, "hour"), (1, "minute")):
        if m % size == 0:
            n = m // size
            return f"{n} {word}{'s' if n != 1 else ''} before {of}"
    return f"{m} minutes before {of}"


def link_kind(url: str) -> str:
    """docs, sheets, slides or link, from the shape of a suite app's address."""
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        return "link"
    host, path = (u.hostname or "").lower(), u.path
    if path.startswith("/w/") or "sheets" in host or port == 8510:
        return "sheets"
    if "slides" in host or port == 8520:
        return "slides"
    if path.startswith("/d/") and ("docs" in host or port == 8500 or "slides" not in host):
        return "docs"
    return "link"


DEFAULT_LINK_TITLES = {"docs": "Document", "sheets": "Spreadsheet", "slides": "Presentation"}


def _links(v) -> list[dict]:
    if v in (None, ""):
        return []
    if not isinstance(v, list):
        raise TrackerError('links is a list: [{"url": "https://...", "title": "Spec"}].')
    out = []
    for item in v[:50]:
        if isinstance(item, str):
            item = {"url": item}
        url = str((item or {}).get("url") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            raise TrackerError(f'"{url}" isn\'t a web address (http:// or https://).')
        kind = (
            item.get("kind")
            if item.get("kind") in ("docs", "sheets", "slides", "link")
            else link_kind(url)
        )
        title = (
            str(item.get("title") or "").strip()[:200] or DEFAULT_LINK_TITLES.get(kind) or url[:200]
        )
        out.append({"url": url[:2000], "title": title, "kind": kind})
    return out


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "field"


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
        self.push = None
        self.access = None
        self._note_events: dict[tuple[str, str], float] = {}

    def me(self) -> str:
        """Who "me" is for the current request (the owner for Amy and scripts)."""
        return self.access.me() if self.access else "me"

    def _need(self, kind: str, item: dict, role: str = "editor") -> None:
        if self.access is not None:
            self.access.need(kind, item, role)

    def visible(self):
        """What the current person may see (app.access.Visible), or None for everything."""
        return self.access.visible() if self.access else None

    def _changed(
        self,
        kind: str,
        action: str,
        item: dict,
        by: str,
        client: str | None = None,
        *,
        changes: list[tuple] | None = None,
        types: list[str] | None = None,
        extra: dict | None = None,
    ) -> None:
        """Tell open pages, and record a typed event for subscribers (app.push)."""
        event = None
        if self.push is not None:
            event = self._event(kind, action, item, by, changes or [], types, extra or {})
            if event is not None:
                event = self.push.record(event)
        rules = getattr(self, "automations", None)
        if rules is not None and kind == "task" and action in ("created", "changed"):
            rules.on_change(action, item, changes or [], extra or {}, by, client, types)
        self.events.publish({
            "kind": kind, "type": action, "id": item.get("id"),
            "project": item.get("project_id") or (item.get("id") if kind == "project" else None),
            "by": by, "client": client,
            **({"event_id": event["id"], "types": event["types"]} if event else {}),
        })  # fmt: skip

    def _event(self, kind, action, item, by, changes, types, extra) -> dict | None:
        """The event for a change: its types (most specific first), the item, what changed."""
        fields = [c[0] for c in changes]
        if types is None:
            verb = {"created": "created", "deleted": "deleted", "restored": "restored"}.get(action)
            if kind == "task" and verb is None:
                types = []
                if "status" in fields:
                    types += [t for t in ("task.completed", "task.reopened") if extra.get(t)]
                    types.append("task.status_changed")
                for f, t in (("assignee", "task.assigned"), ("priority", "task.priority_changed"),
                             ("due", "task.due_changed"), ("sprint_id", "task.sprint_changed")):  # fmt: skip
                    if f in fields:
                        types.append(t)
                types.append("task.updated")
            elif kind == "project" and verb is None:
                types = ["project.archived" if extra.get("archived") else "project.updated"]
            elif kind == "sprint" and verb is None:
                types = [extra.get("sprint_type", "sprint.updated")]
            else:
                types = [f"{kind}.{verb or 'updated'}"]
        if kind == "note" and types == ["note.updated"]:
            key, now = (item.get("id", ""), by), time.time()
            if now - self._note_events.get(key, 0) < 60:
                return None
            self._note_events[key] = now
        if kind == "task" and "task.updated" not in types and types[0] not in (
            "task.created", "task.deleted", "task.restored", "task.reminder"):  # fmt: skip
            types = [*types, "task.updated"]
        event: dict = {"type": types[0], "types": types, "kind": kind, "by": by,
                       "changes": [{"field": f, "old": None if o == "" else o, "new": None if n == "" else n} for f, o, n in changes]}  # fmt: skip
        project_id = item.get("project_id") if kind != "project" else item.get("id")
        if kind == "task":
            t = self.db.task(item.get("id", ""), deleted=True) or item
            project_id = t.get("project_id")
            event["task"] = self._task_payload(t)
        elif kind == "sprint":
            event["sprint"] = {
                k: item.get(k) for k in ("id", "name", "goal", "start", "end", "state")
            }
        elif kind == "note":
            event["note"] = {k: item.get(k) for k in ("id", "title", "project_id", "pinned")}
        if project_id:
            p = self.db.project(project_id)
            if p:
                event["project"] = {"id": p["id"], "key": p["key"], "name": p["name"]}
        event.update({k: v for k, v in extra.items() if k not in ("task.completed", "task.reopened",
                                                                  "archived", "sprint_type")})  # fmt: skip
        return event

    def _task_payload(self, t: dict) -> dict:
        p = self.db.project(t["project_id"]) if t.get("project_id") else None
        status = next(
            (s for s in (p or {}).get("statuses", []) if s["id"] == t.get("status")), None
        )
        base = (self.settings().get("app_url") or "").rstrip("/")
        return {
            "id": t.get("id"), "key": t.get("key"), "title": t.get("title"),
            "project_name": (p or {}).get("name"), "project_kind": (p or {}).get("kind"),
            "status": t.get("status"), "status_name": status["name"] if status else t.get("status"),
            "status_category": status["category"] if status else None,
            "type": t.get("type"), "priority": t.get("priority"), "assignee": t.get("assignee"),
            "due": t.get("due"), "labels": t.get("labels"), "estimate": t.get("estimate"),
            "sprint_id": t.get("sprint_id"), "parent_id": t.get("parent_id"),
            "done": bool(t.get("done_at")), "deleted": bool(t.get("deleted_at")),
            "url": f"{base}/?task={t.get('key')}" if base and t.get("key") else None,
        }  # fmt: skip

    def ensure_default(self) -> None:
        if not self.db.projects() and not self.db.projects(archived=True):
            self.create_project("ME", "Inbox", INBOX, by="you", personal=True, kind="list")

    def ensure_personal(self, username: str) -> dict:
        """Someone's own to-do list, made the first time they sign in."""
        p = self.access.personal_project(username)
        if p is None:
            key = self.access.personal_key(username)
            p = self.create_project(key, "Inbox", INBOX, by=username, owner=username,
                                    personal=True, kind="list")  # fmt: skip
        return p

    def default_project(self) -> str:
        """Where a quick add without a project goes: your own list."""
        if self.access is not None:
            p = self.access.personal_project(self.me())
            if p:
                return p["key"]
        ps = self.projects()
        return "ME" if any(x["key"] == "ME" for x in ps) else (ps[0]["key"] if ps else "ME")

    def projects(self, archived: bool = False) -> list[dict]:
        """The projects the current person can see."""
        vis = self.visible()
        return [p for p in self.db.projects(archived) if vis is None or p["id"] in vis.projects]

    def project(self, ref: str, need: str = "guest") -> dict:
        p = self.db.project((ref or "").strip())
        if p is not None and self.access is not None:
            from app.access import AccessError

            try:
                self.access.need("project", p, need)
            except AccessError as exc:
                if exc.status != 404:
                    raise
                p = None
        if p is None:
            keys = ", ".join(f'{x["key"]} ("{x["name"]}")' for x in self.projects())
            raise TrackerError(f'No project "{ref}". Projects: {keys or "none yet"}.')
        return p

    def create_project(self, key: str, name: str, description: str = "", statuses=None,
                       by: str = "you", owner: str | None = None,
                       personal: bool = False, kind: str = "project") -> dict:  # fmt: skip
        if kind not in KINDS:
            raise TrackerError('kind is "list" or "project".')
        key = (key or "").strip().upper() or self._free_key(name)
        if not KEY.match(key):
            raise TrackerError(
                "A project key is 2-10 letters or digits, starting with a letter (like WEB)."
            )
        if self.db.project(key):
            raise TrackerError(f"There is already a project with the key {key}.")
        if self.access is not None:
            from app.access import current

            actor = current()
            self.access.id.bot_may_create(actor, key, "project", admin=MANAGE_SCOPE)
            if owner is None and actor.bot and MANAGE_SCOPE not in (actor.scopes or ()):
                owner = self.access.id.sponsor_of(actor.username)
        name = (name or "").strip()[:120] or key
        if owner is None and self.access is not None:
            owner = self.access.owner() if self.me() == "me" else self.me()
        p = self.db.insert_project(key, name, (description or "")[:5000],
                                   self._statuses(statuses) if statuses else DEFAULT_STATUSES,
                                   owner=owner, personal=personal, kind=kind)  # fmt: skip
        shared = self.access.made("project", p) if self.access is not None else None
        self._changed("project", "created", p, by)
        return p | ({"shared_with": shared} if shared else {})

    def _free_key(self, name: str) -> str:
        """A key made from a name ("Groceries" → GROC, then GROC2 …), for lists made without one."""
        letters = re.sub(r"[^A-Z0-9]", "", (name or "").upper()).lstrip("0123456789")
        stem = (letters[:4] or "LIST").ljust(2, "X")
        key, n = stem, 1
        while self.db.project(key):
            n += 1
            key = f"{stem}{n}"
        return key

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
        owners = {"name", "description", "archived", "kind"} & {
            k for k, v in fields.items() if v is not None
        }
        p = self.project(ref, "owner" if owners else "editor")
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
                if t["status"] not in ids:
                    self.db.update_task(t["id"], {"status": statuses[0]["id"]}, by,
                                        [("status", t["status"], statuses[0]["id"])])  # fmt: skip
        if fields.get("fields") is not None:
            change["fields"] = self._field_defs(fields["fields"])
        if fields.get("github") is not None:
            try:
                change["github"] = clean_sources(fields["github"])
            except GitHubError as exc:
                raise TrackerError(str(exc)) from None
        if fields.get("kind") is not None:
            if fields["kind"] not in KINDS:
                raise TrackerError('kind is "list" or "project".')
            change["kind"] = fields["kind"]
        if fields.get("archived") is not None:
            change["archived_at"] = time.time() if fields["archived"] else None
        if fields.get("board") is not None:
            self._need_board_default(p)
            change["board"] = self._board(fields["board"], change.get("statuses", p["statuses"]))
        p = self.db.update_project(p["id"], change)
        self._changed("project", "changed", p, by,
                      changes=[(k, None, None) for k in change if k != "updated_at"],
                      extra={"archived": bool(fields.get("archived"))})  # fmt: skip
        return p

    def _board(self, settings, statuses) -> dict:
        from app.board import BoardError, clean

        try:
            return clean(settings, statuses)
        except BoardError as exc:
            raise TrackerError(str(exc)) from None

    def _can_set_board_default(self, p: dict) -> bool:
        if self.access is None:
            return True
        from app.access import current

        return current().admin or self.access.project_role(p) == "owner"

    def _need_board_default(self, p: dict) -> None:
        if not self._can_set_board_default(p):
            from app.access import AccessError

            raise AccessError("Only the project's owner or a hub admin sets its board default; "
                              "save it for yourself instead.")  # fmt: skip

    def board_settings(self, ref: str) -> dict:
        """The board's view for the current person: the project's default, their own
        settings (None: they use the default) and the result."""
        from app.board import effective

        p = self.project(ref)
        default, mine = p.get("board") or {}, self.db.board_settings(p["id"], self.me())
        return {"project": p["key"], "default": default, "mine": mine,
                "effective": effective(default, mine, p["statuses"]),
                "can_set_default": self._can_set_board_default(p)}  # fmt: skip

    def set_board_settings(self, ref: str, settings: dict | None, which: str = "mine",
                           by: str = "you") -> dict:  # fmt: skip
        """Save board settings for yourself (``mine``; None goes back to the default) or as
        the project's default (``default``: its owner or a hub admin)."""
        p = self.project(ref)
        if which == "default":
            self.update_project(p["key"], {"board": settings or {}}, by)
        elif which == "mine":
            cleaned = None if settings is None else self._board(settings, p["statuses"])
            self.db.set_board_settings(p["id"], self.me(), cleaned)
        else:
            raise TrackerError('Save board settings as "mine" or "default".')
        return self.board_settings(p["key"])

    def _field_defs(self, defs) -> list[dict]:
        if not isinstance(defs, list):
            raise TrackerError('Custom fields are a list: [{"name": "Customer", "type": "text"}].')
        out, seen = [], set()
        for d in defs[:30]:
            if isinstance(d, str):
                d = {"name": d}
            name = str(d.get("name") or "").strip()[:40]
            if not name:
                continue
            ftype = d.get("type") or "text"
            if ftype not in FIELD_TYPES:
                raise TrackerError(f"A field type is one of: {', '.join(FIELD_TYPES)}.")
            fid = str(d.get("id") or _slug(name))[:40]
            while fid in seen:
                fid += "-2"
            seen.add(fid)
            out_d = {"id": fid, "name": name, "type": ftype, "card": bool(d.get("card"))}
            if ftype == "select":
                opts = [str(o).strip()[:60] for o in (d.get("options") or []) if str(o).strip()]
                if not opts:
                    raise TrackerError(f'The select field "{name}" needs options.')
                out_d["options"] = list(dict.fromkeys(opts))[:50]
            out.append(out_d)
        return out

    def _custom(self, p: dict, values, current: dict | None) -> dict:
        """Custom field values by field id (given by id or name), checked against the
        project's definitions. None or "" clears a value."""
        if not isinstance(values, dict):
            raise TrackerError('custom_fields is an object: {"Customer": "Acme"}.')
        defs = p.get("fields") or []
        if values and not defs:
            raise TrackerError(
                f"{p['key']} has no custom fields; add them in the project's settings."
            )
        out = dict(current or {})
        for key, v in values.items():
            d = next(
                (
                    f
                    for f in defs
                    if key in (f["id"], f["name"]) or str(key).lower() == f["name"].lower()
                ),
                None,
            )
            if d is None:
                names = ", ".join(f'"{f["name"]}"' for f in defs)
                raise TrackerError(f'No field "{key}" in {p["key"]}. Its fields: {names}.')
            if v in (None, ""):
                out.pop(d["id"], None)
                continue
            if d["type"] == "number":
                try:
                    v = float(v)
                except (TypeError, ValueError) as exc:
                    raise TrackerError(f'"{d["name"]}" is a number.') from exc
                v = int(v) if v.is_integer() else v
            elif d["type"] == "date":
                v = _date(v)
            elif d["type"] == "checkbox":
                v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
            elif d["type"] == "select":
                match = next((o for o in d["options"] if o.lower() == str(v).strip().lower()), None)
                if match is None:
                    raise TrackerError(f'"{d["name"]}" is one of: {", ".join(d["options"])}.')
                v = match
            else:
                v = str(v)[:500]
            out[d["id"]] = v
        return out

    def task(self, ref: str, need: str = "viewer") -> dict:
        t = self.db.task(ref)
        if t is not None and self.access is not None:
            from app.access import AccessError

            try:
                self.access.need("task", t, need)
            except AccessError as exc:
                if exc.status != 404:
                    raise
                t = None
        if t is None:
            raise TrackerError(
                f'No task "{ref}". Use list_tasks to find it (keys look like WEB-12).'
            )
        return t

    def detail(self, t: dict) -> dict:
        """A task with its comments, activity, subtasks and parent."""
        subs = self._visible_tasks(
            self.db.find_tasks(["t.parent_id = ?"], [t["id"]], "t.rank", 200)
        )
        parent = self.db.task(t["parent_id"]) if t["parent_id"] else None
        if parent and not self._visible_tasks([parent]):
            parent = None
        sprint = self.db.sprint(t["sprint_id"]) if t["sprint_id"] else None
        return {
            **t,
            "repeat_text": recur.describe(t.get("repeat")),
            "relations": self.relations(t),
            "aliases": self.db.aliases(t["id"]),
            "time_entries": self.db.time_entries(t["id"]),
            "comments": self.db.comments(t["id"]),
            "attachments": self.attachments.list(t["id"]) if self.attachments else [],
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
            elif k == "blocked_reason":
                v = re.sub(r"\s+", " ", str(v or "")).strip()[:300] or None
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
                v = str(v or "").strip().lstrip("@")[:60]
                v = v.lower() if v.lower() in ("me", "amy") else v
                if v == "me":
                    v = self.me()
            elif k == "labels":
                v = _labels(v)
            elif k in ("due", "start"):
                v = _date(v)
            elif k in ("someday", "habit"):
                v = bool(v) and str(v).lower() not in ("0", "false", "no", "off")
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
            elif k == "repeat":
                try:
                    v = recur.normalize(v)
                except recur.RepeatError as exc:
                    raise TrackerError(str(exc)) from exc
            elif k == "remind_at":
                v = _remind(v)
            elif k == "reminders":
                v = _reminders(v)
            elif k == "custom":
                v = self._custom(p, v or {}, (current or {}).get("custom"))
            elif k == "links":
                v = _links(v)
            elif k == "section_id":
                v = self.organize.find_section(p, v, create=True, by=self.me())
            out[k] = v
        if out.get("habit") and not out.get("repeat", (current or {}).get("repeat")):
            raise TrackerError("A habit repeats: say how often first (repeat: daily…).")
        start = out.get("start", (current or {}).get("start"))
        due = out.get("due", (current or {}).get("due"))
        if start and due and start > due and ("start" in out or "due" in out):
            raise TrackerError(f"The start date ({start}) is after the due date ({due}).")
        if "someday" not in fields and (out.get("start") or out.get("due")):
            if (current or {}).get("someday"):
                out["someday"] = False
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

    def _visible_tasks(self, tasks: list[dict]) -> list[dict]:
        vis = self.visible()
        if vis is None:
            return tasks
        return [t for t in tasks if t["project_id"] in vis.projects or t["id"] in vis.tasks]

    def create_task(self, project_ref: str, fields: dict, by: str = "you",
                    client: str | None = None) -> dict:  # fmt: skip
        p = self.project(project_ref, "editor")
        clean = self._clean(p, {"type": "task", "priority": "none", **fields})
        if "title" not in clean:
            raise TrackerError("A task needs a title.")
        clean.setdefault("status", p["statuses"][0]["id"])
        if clean.get("parent_id") and "section_id" not in clean:
            clean["section_id"] = (self.db.task(clean["parent_id"]) or {}).get("section_id")
        if clean.get("repeat") and not clean.get("due"):
            clean["due"] = recur.first_due(clean["repeat"], dt.date.today()).isoformat()
        if self.category(p, clean["status"]) == "done":
            clean["done_at"] = time.time()
        t = self.db.insert_task(p["id"], clean, by)
        self._changed("task", "created", t, by, client)
        return self.db.task(t["id"]) or t

    def update_task(
        self, ref: str, fields: dict, by: str = "you", client: str | None = None
    ) -> dict:
        t = self.task(ref, "editor")
        if fields.get("project"):
            target = self.project(str(fields["project"]), "editor")
            if target["id"] != t["project_id"]:
                t = self.move_to_project(t["id"], target["id"], by, client,
                                         section=fields.get("section_id"))  # fmt: skip
                fields = {k: v for k, v in fields.items() if k != "section_id"}
        p = self.db.project(t["project_id"])
        clean = self._clean(p, fields, current=t)
        if clean.get("parent_id") and "section_id" not in clean:
            clean["section_id"] = (self.db.task(clean["parent_id"]) or {}).get("section_id")
        change = {k: v for k, v in clean.items() if t.get(k) != v}
        if not change:
            return t
        log = []
        for k, v in change.items():
            old, new = t.get(k), v
            if k == "description":
                old, new = None, None
            elif k == "sprint_id":
                old = (self.db.sprint(old) or {}).get("name") if old else None
                new = (self.db.sprint(new) or {}).get("name") if new else None
            elif k == "parent_id":
                old = (self.db.task(old) or {}).get("key") if old else None
                new = (self.db.task(new) or {}).get("key") if new else None
            elif k == "section_id":
                k = "section"
                old = self._section_name(old)
                new = self._section_name(new)
            log.append((k, _show(old), _show(new)))
        if "remind_at" in change:
            change["reminded"] = 0
        if change.get("repeat") and not (change.get("due") or t["due"]):
            change["due"] = recur.first_due(change["repeat"], dt.date.today()).isoformat()
        finished = reopened = False
        if "status" in change:
            was = self.category(p, t["status"]) == "done"
            now = self.category(p, change["status"]) == "done"
            if now and not was:
                change["done_at"] = time.time()
                finished = True
            elif was and not now:
                change["done_at"] = None
                reopened = True
            if "rank" not in change:
                change["rank"] = self.db.neighbours_rank(p["id"], change["status"], None, t["id"])
        if "parent_id" in change and "rank" not in change:
            change["rank"] = self.db.sibling_rank(
                p["id"], change["parent_id"], None, t["id"], last=True
            )
        t = self.db.update_task(t["id"], change, by, log)
        if "section_id" in change:
            self._section_down(t["id"], change["section_id"])
        if finished and t.get("repeat") and not t.get("next_id"):
            nxt = self._next_occurrence(p, t, by)
            t = self.db.update_task(
                t["id"], {"next_id": nxt["id"]}, by, [("repeat", None, nxt["key"])]
            )
        self._changed("task", "changed", t, by, client, changes=log,
                      extra={"task.completed": finished, "task.reopened": reopened})  # fmt: skip
        return self.db.task(t["id"]) or t

    def _next_occurrence(self, p: dict, t: dict, by: str) -> dict:
        """Finishing a repeating task schedules the next one: same details, a fresh
        checklist, the next due date (and the reminder moved along with it)."""
        today = dt.date.today()
        due = dt.date.fromisoformat(t["due"]) if t["due"] else None
        next_due = recur.next_due(t["repeat"], due, today, today)
        fields = {k: t[k] for k in ("title", "description", "type", "priority", "assignee",
                                     "labels", "estimate", "parent_id", "repeat", "custom",
                                     "links", "habit")}  # fmt: skip
        fields["checklist"] = [{**c, "done": False} for c in t["checklist"]]
        fields["due"] = next_due.isoformat()
        sprint = self.db.sprint(t["sprint_id"]) if t["sprint_id"] else None
        if sprint and sprint["state"] != "closed":
            fields["sprint_id"] = sprint["id"]
        if t.get("remind_at"):
            at = dt.datetime.fromisoformat(t["remind_at"])
            shift = (next_due - due) if due else (next_due - at.date())
            fields["remind_at"] = (at + shift).strftime("%Y-%m-%dT%H:%M")
        if t.get("reminders"):
            moved = []
            for r in t["reminders"]:
                if r.get("at"):
                    at = dt.datetime.fromisoformat(r["at"])
                    shift = (next_due - due) if due else (next_due - at.date())
                    r = {"at": (at + shift).strftime("%Y-%m-%dT%H:%M")}
                moved.append(r)
            fields["reminders"] = moved
        if t.get("start") and due:
            fields["start"] = (dt.date.fromisoformat(t["start"]) + (next_due - due)).isoformat()
        nxt = self.create_task(p["id"], fields, by)
        series = t.get("series_id") or t["id"]
        return self.db.update_task(nxt["id"], {"series_id": series}, by, [])

    def move_task(self, ref: str, status: str, after: str | None, by: str = "you",
                  client: str | None = None) -> dict:  # fmt: skip
        """Put a task in a status column, right after another task (at the top if None)."""
        t = self.task(ref, "editor")
        p = self.db.project(t["project_id"])
        sid = self.status_id(p, status)
        after_id = self.db.task(after)["id"] if after and self.db.task(after) else None
        rank = self.db.neighbours_rank(p["id"], sid, after_id, t["id"])
        if sid != t["status"]:
            t = self.update_task(t["id"], {"status": sid}, by, client)
        t = self.db.update_task(t["id"], {"rank": rank}, by, [])
        self._changed("task", "changed", t, by, client, types=["task.moved"])
        return t

    def reorder_task(self, ref: str, after: str | None, last: bool = False, by: str = "you",
                     client: str | None = None, parent: str | None = ...,
                     before: str | None = None, section: str | None = ...) -> dict:  # fmt: skip
        """Put a task in the list order among the tasks that share its parent: right after
        ``after``, right before ``before``, last if ``last``, otherwise first. Passing ``parent``
        (a task key, or None for the top level) moves it under that parent in the same change.
        Passing ``section`` (a name or id, or None for none) moves it into that section too.
        Its status stays; the board keeps the same order inside each column."""
        t = self.task(ref, "editor")
        p = self.db.project(t["project_id"])
        log: list[tuple] = []
        change: dict = {}
        parent_id = t["parent_id"]
        if parent is not ...:
            parent_id = self._clean(p, {"parent_id": parent}, current=t)["parent_id"]
            if parent_id != t["parent_id"]:
                change["parent_id"] = parent_id
                old = (self.db.task(t["parent_id"]) or {}).get("key") if t["parent_id"] else None
                new = (self.db.task(parent_id) or {}).get("key") if parent_id else None
                log.append(("parent_id", _show(old), _show(new)))
        after_id = None
        anchor = None if last else (after or before)
        if anchor:
            other = self.db.task(anchor)
            if not other:
                raise TrackerError(f"There's no task {anchor}.")
            if other["id"] == t["id"]:
                raise TrackerError("A task can't be placed next to itself.")
            if other["project_id"] != t["project_id"] or other["parent_id"] != parent_id:
                raise TrackerError(f"{other['key']} isn't next to {t['key']} in the list.")
            after_id = other["id"]
            if not after:
                after_id = self.db.sibling_before(t["project_id"], parent_id, other["id"], t["id"])
        rank = self.db.sibling_rank(t["project_id"], parent_id, after_id, t["id"], last)
        change["rank"] = rank
        if section is ...:
            if "parent_id" in change and parent_id:
                section_id = (self.db.task(parent_id) or {}).get("section_id")
                if section_id != t.get("section_id"):
                    change["section_id"] = section_id
        else:
            section_id = self._clean(p, {"section_id": section}, current=t)["section_id"]
            if section_id != t.get("section_id"):
                change["section_id"] = section_id
                log.append(("section", _show(self._section_name(t.get("section_id"))),
                            _show(self._section_name(section_id))))  # fmt: skip
        t = self.db.update_task(t["id"], change, by, log)
        if "section_id" in change:
            self._section_down(t["id"], change["section_id"])
        self._changed("task", "changed", t, by, client, types=["task.moved"], changes=log or None)
        return t

    def _section_name(self, sid: str | None) -> str | None:
        if not sid:
            return None
        row = self.db.one("SELECT name FROM sections WHERE id = ?", (sid,))
        return row["name"] if row else None

    def _section_down(self, tid: str, section_id: str | None) -> None:
        """Subtasks sit in their parent's section."""
        with self.db.connect() as db:
            db.execute(
                "WITH RECURSIVE down(id) AS (SELECT id FROM tasks WHERE parent_id = ? UNION "
                "SELECT t.id FROM tasks t JOIN down d ON t.parent_id = d.id) "
                "UPDATE tasks SET section_id = ? WHERE id IN (SELECT id FROM down)",
                (tid, section_id),
            )

    def move_to_project(self, ref: str, project: str, by: str = "you", client: str | None = None,
                        section: str | None = None, _top: bool = True) -> dict:  # fmt: skip
        """Move a task, with its subtasks, to another list or project (AMY-100).

        It keeps its comments, history, attachments, links, time and watchers; it gets the next
        key there (WEB-12 becomes ME-40) and the old key still finds it, so links in notes and
        chat keep working. Its status becomes the first one of the same kind there (to do,
        doing, done). Its sprint, its parent (if the parent stays behind) and custom fields the
        other project doesn't have are left behind."""
        t = self.task(ref, "editor")
        target = self.project(project, "editor")
        if target["id"] == t["project_id"]:
            return t
        if target.get("archived_at"):
            raise TrackerError(f"{target['name']} is archived.")
        src = self.db.project(t["project_id"])
        kind = self.category(src, t["status"])
        status = next((x["id"] for x in target["statuses"] if x["category"] == kind),
                      target["statuses"][0]["id"])  # fmt: skip
        keep = {f["name"] for f in target.get("fields") or []}
        custom = {k: v for k, v in (t.get("custom") or {}).items() if k in keep}
        if _top:
            parent_id = None
            section_id = (self.organize.find_section(target, section, create=True, by=by)
                          if section else None)  # fmt: skip
        else:
            parent_id = t["parent_id"]
            section_id = (self.db.task(parent_id) or {}).get("section_id") if parent_id else None
        old_key, now = t["key"], time.time()
        with self.db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            number = db.execute("SELECT next_number FROM projects WHERE id = ?",
                                (target["id"],)).fetchone()[0]  # fmt: skip
            db.execute("UPDATE projects SET next_number = next_number + 1 WHERE id = ?",
                       (target["id"],))  # fmt: skip
            top = db.execute("SELECT max(rank) FROM tasks WHERE project_id = ?",
                             (target["id"],)).fetchone()[0]  # fmt: skip
            db.execute(
                "UPDATE tasks SET project_id = ?, number = ?, status = ?, sprint_id = NULL, "
                "parent_id = ?, section_id = ?, custom = ?, rank = ?, updated_at = ?, "
                "updated_by = ? WHERE id = ?",
                (target["id"], number, status, parent_id, section_id, json.dumps(custom),
                 (top or 0) + 1, now, by, t["id"]),
            )  # fmt: skip
            db.execute("INSERT OR REPLACE INTO task_aliases VALUES (?, ?, 'moved', ?)",
                       (old_key, t["id"], now))  # fmt: skip
            db.execute("INSERT INTO activity (task_id, author, field, old, new, at) "
                       "VALUES (?, ?, 'project', ?, ?, ?)",
                       (t["id"], by, old_key, f"{target['key']}-{number}", now))  # fmt: skip
        for child in self.db.find_tasks(["t.parent_id = ?"], [t["id"]], "t.rank", 500):
            self.move_to_project(child["id"], target["id"], by, client, _top=False)
        moved = self.db.task(t["id"])
        self._changed("task", "changed", moved, by, client,
                      changes=[("project", old_key, moved["key"])],
                      extra={"moved_from": old_key})  # fmt: skip
        return moved

    BULK = ("update", "move", "complete", "reopen", "delete", "restore")

    def bulk(self, refs: list[str], action: str, fields: dict | None = None, by: str = "you",
             client: str | None = None) -> dict:  # fmt: skip
        """One change to many tasks (AMY-100): update fields (``project`` moves them), complete,
        reopen, delete or restore. Each task is checked on its own; what failed is listed.
        ``before`` holds each changed task's old values, enough to undo it."""
        from app.access import AccessError

        if action not in self.BULK:
            raise TrackerError(f"action is one of: {', '.join(self.BULK)}.")
        fields = dict(fields or {})
        if action == "move":
            if not fields.get("project"):
                raise TrackerError("Say which list or project to move them to.")
            action = "update"
        if action == "update" and not fields:
            raise TrackerError("Say what to change.")
        done, failed, before = [], [], {}
        for ref in list(dict.fromkeys(str(r) for r in refs))[:500]:
            try:
                if action == "restore":
                    t = self.db.task(ref, deleted=True)
                    if t is None or not self.restore_task(t["id"], by):
                        raise TrackerError(f'No task "{ref}" in the trash.')
                    t = self.db.task(t["id"])
                else:
                    old = self.task(ref, "editor")
                    if action == "update":
                        t = self.update_task(old["id"], fields, by, client)
                        was = {k: old.get(k) for k in fields if k in EDITABLE}
                        if "project" in fields:
                            was["project"] = old["project_key"]
                        if "section_id" in fields or "project" in fields:
                            was["section_id"] = old.get("section_id")
                    elif action in ("complete", "reopen"):
                        t = self.complete(old["id"], action == "complete", by, client)
                        was = {"status": old["status"]}
                    else:
                        t = self.delete_task(old["id"], by)
                        was = {"deleted": False}
                    before[t["key"]] = was
                done.append({"key": t["key"], "id": t["id"], "title": t["title"]})
            except (TrackerError, AccessError) as exc:
                failed.append({"key": ref, "error": str(exc)})
        return {"done": done, "failed": failed, "before": before}

    def complete(
        self, ref: str, done: bool = True, by: str = "you", client: str | None = None
    ) -> dict:
        t = self.task(ref, "editor")
        p = self.db.project(t["project_id"])
        want = "done" if done else "todo"
        target = (
            next(s["id"] for s in p["statuses"] if s["category"] == want)
            if any(s["category"] == want for s in p["statuses"])
            else p["statuses"][0]["id"]
        )
        return self.update_task(t["id"], {"status": target}, by, client)

    def comment(self, ref: str, body: str, by: str = "you", client: str | None = None) -> dict:
        t = self.task(ref, "editor")
        body = (body or "").strip()[:20_000]
        if not body:
            raise TrackerError("A comment needs some text.")
        c = self.db.add_comment(t["id"], by, body)
        self._changed("task", "changed", t, by, client, types=["task.commented"],
                      extra={"comment": {"id": c["id"], "author": by, "body": body}})  # fmt: skip
        return c

    def delete_task(self, ref: str, by: str = "you") -> dict:
        t = self.task(ref, "editor")
        self.db.set_deleted("tasks", t["id"], True)
        self._changed("task", "deleted", t, by)
        return t

    def restore_task(self, tid: str, by: str = "you") -> bool:
        t = self.db.task(tid, deleted=True)
        if t is None or t["deleted_at"] is None:
            return False
        self._need("task", t)
        ok = self.db.set_deleted("tasks", tid, False)
        if ok:
            self._changed("task", "restored", {"id": tid}, by)
        return ok

    def list_tasks(self, *, project: str | None = None, status: str | None = None,
                   assignee: str | None = None, sprint: str | None = None, query: str = "",
                   due: str | None = None, label: str | None = None, include_done: bool = True,
                   parent: str | None = None, priority: str | None = None,
                   custom: dict | None = None, blocked: bool | None = None,
                   available: bool | None = None, limit: int = 2000) -> list[dict]:  # fmt: skip
        where: list[str] = []
        params: list = []
        p = None
        if project:
            p = self.project(project)
            where.append("t.project_id = ?")
            params.append(p["id"])
        vis = self.visible()
        if vis is not None:
            pids, tids = list(vis.projects), list(vis.tasks)
            where.append(f"(t.project_id IN ({','.join('?' * len(pids)) or 'NULL'}) "
                         f"OR t.id IN ({','.join('?' * len(tids)) or 'NULL'}))")  # fmt: skip
            params += pids + tids
        if status:
            if p is None:
                raise TrackerError("Filtering by status needs a project.")
            where.append("t.status = ?")
            params.append(self.status_id(p, status))
        if assignee:
            a = assignee.strip().lstrip("@")
            if a.lower() == "me":
                a = self.me()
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
        if blocked is not None:
            where.append("blocked" if blocked else "NOT blocked")
        if available is not None:
            ready = "((t.start IS NULL OR t.start <= ?) AND t.someday = 0)"
            where.append(ready if available else f"NOT {ready}")
            params.append(today.isoformat())
        found = self.db.find_tasks(
            where, params, "t.rank, t.created_at", limit if not custom else 100_000
        )
        if custom:
            if p is None:
                raise TrackerError("Filtering by a custom field needs a project.")
            want = self._custom(p, {k: v for k, v in custom.items() if v not in (None, "")}, {})
            found = [t for t in found if all(
                str(t["custom"].get(k)).lower() == str(v).lower() for k, v in want.items())][:limit]  # fmt: skip
        return found

    def titles(self, refs: list[str]) -> list[dict]:
        """Titles of tasks by key, for showing references (``GROC-3`` in a note) by name. Keys
        that don't exist or that this person can't see are left out."""
        out = []
        for ref in dict.fromkeys(r.strip() for r in refs[:100] if r.strip()):
            t = self.db.task(ref)
            if t and self._visible_tasks([t]):
                out.append({"ref": ref, "key": t["key"], "title": t["title"],
                            "kind": t["project_kind"], "done": bool(t["done_at"])})  # fmt: skip
        return out

    def relations(self, t: dict) -> list[dict]:
        out = []
        for r in self.db.relations(t["id"]):
            mine = r["task_id"] == t["id"]
            other = self.db.task(r["other_id"] if mine else r["task_id"])
            if other is None or not self._visible_tasks([other]):
                continue
            out.append({"id": r["id"], "relation": RELATION_NAMES[(r["kind"], 1 if mine else -1)],
                        "task": _brief(other)})  # fmt: skip
        return out

    def link(self, ref: str, relation: str, other_ref: str, by: str = "you",
             client: str | None = None) -> dict:  # fmt: skip
        rel = str(relation or "").lower().replace(" ", "_").replace("relates_to", "relates")
        if rel not in RELATIONS:
            raise TrackerError(
                "relation is one of: blocks, blocked_by, duplicates, duplicated_by, relates."
            )
        t, other = self.task(ref, "editor"), self.task(other_ref)
        if t["id"] == other["id"]:
            raise TrackerError("A task can't be linked to itself.")
        kind, direction = RELATIONS[rel]
        a, b = (t, other) if direction == 1 else (other, t)
        self.db.add_relation(a["id"], kind, b["id"], by)
        self.db.update_task(
            t["id"], {}, by, [("relation", None, f"{rel.replace('_', ' ')} {other['key']}")]
        )
        link = {"relation": rel, "task": t["key"], "other": other["key"]}
        self._changed("task", "changed", t, by, client, types=["task.linked"], extra={"link": link})
        self._changed("task", "changed", other, by, client, types=["task.linked"],
                      extra={"link": {**link, "task": other["key"], "other": t["key"], "relation": f"{rel} (from {t['key']})"}})  # fmt: skip
        return t

    def unlink(self, ref: str, other_ref: str, by: str = "you", client: str | None = None) -> int:
        t, other = self.task(ref, "editor"), self.task(other_ref)
        gone = 0
        for r in self.db.relations(t["id"]):
            if other["id"] in (r["task_id"], r["other_id"]):
                gone += self.db.delete_relation(t["id"], r["id"])
        if gone:
            self.db.update_task(t["id"], {}, by, [("relation", other["key"], None)])
            link = {"task": t["key"], "other": other["key"]}
            self._changed(
                "task", "changed", t, by, client, types=["task.unlinked"], extra={"link": link}
            )
            self._changed("task", "changed", other, by, client, types=["task.unlinked"],
                          extra={"link": {"task": other["key"], "other": t["key"]}})  # fmt: skip
        return gone

    def _timer_owner(self, by: str) -> str:
        """Whose timer: the person themselves, or for Amy and scripts the person they act for."""
        return self.me() if by in ("amy", "you") else by

    def start_timer(self, ref: str, by: str = "you") -> dict:
        t = self.task(ref, "editor")
        who = self._timer_owner(by)
        running = self.db.running_timer(who)
        if running:
            self.db.stop_time(running["id"], time.time())
        e = self.db.add_time(
            t["id"], start=time.time(), day=dt.date.today().isoformat(), note="", author=who
        )
        self.events.publish({"kind": "timer", "type": "started", "id": t["id"], "by": by})
        return {**e, "key": t["key"], "title": t["title"], "stopped": running}

    def running_timer(self, by: str = "you") -> dict | None:
        return self.db.running_timer(self._timer_owner(by))

    def stop_timer(self, by: str = "you") -> dict | None:
        running = self.db.running_timer(self._timer_owner(by))
        if not running:
            return None
        e = self.db.stop_time(running["id"], time.time())
        self.events.publish(
            {"kind": "timer", "type": "stopped", "id": running["task_id"], "by": by}
        )
        return {**e, "key": running["key"], "title": running["title"]}

    def log_time(self, ref: str, minutes, note: str = "", day=None, by: str = "you") -> dict:
        t = self.task(ref, "editor")
        try:
            m = float(minutes)
        except (TypeError, ValueError) as exc:
            raise TrackerError("minutes is a number.") from exc
        if not 0 < m <= 24 * 60:
            raise TrackerError("Log between 1 minute and 24 hours at a time.")
        e = self.db.add_time(t["id"], minutes=round(m, 2), day=_date(day) or dt.date.today().isoformat(),
                             note=str(note or "")[:500], author=by)  # fmt: skip
        self._changed("task", "changed", t, by, types=["task.time_logged"],
                      extra={"minutes": round(m, 2), "note": str(note or "")[:500]})  # fmt: skip
        return e

    def time_totals(self, project: dict | None = None, sprint: dict | None = None) -> float:
        if sprint:
            return self.db.time_total("t.sprint_id = ?", (sprint["id"],))
        if project:
            return self.db.time_total("t.project_id = ?", (project["id"],))
        return self.db.time_total("1", ())

    def due_reminders(self, now: dt.datetime) -> list[dict]:
        """Reminders whose time has come, marked as sent."""
        found = self.db.find_tasks(
            ["t.remind_at IS NOT NULL", "t.remind_at <= ?", "t.reminded = 0", "t.done_at IS NULL"],
            [now.strftime("%Y-%m-%dT%H:%M")], "t.remind_at", 100,
        )  # fmt: skip
        for t in found:
            self.db.update_task(t["id"], {"reminded": 1}, "you", [])
        stamp = now.strftime("%Y-%m-%dT%H:%M")
        since = (now - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        more = self.db.find_tasks(["t.reminders != '[]'", "t.done_at IS NULL"], [], "t.rank", 2000)
        with self.db.connect() as conn:
            for t in more:
                for at, r in reminder_times(t):
                    if not since < at <= stamp:
                        continue
                    if conn.execute("INSERT OR IGNORE INTO reminders_sent VALUES (?, ?)",
                                    (t["id"], at)).rowcount:  # fmt: skip
                        note = reminder_text(r)
                        found.append({**t, "remind_note": f"Reminder: {note}" if "before" in r
                                      else "Reminder"})  # fmt: skip
        return found

    def snooze(self, ref: str, minutes: int | None = None, until: str | None = None,
               now: dt.datetime | None = None, by: str = "you") -> dict:  # fmt: skip
        now = now or dt.datetime.now()
        if until == "tomorrow":
            at = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(9, 0))
        else:
            at = now + dt.timedelta(minutes=int(minutes or 10))
        return self.update_task(ref, {"remind_at": at.strftime("%Y-%m-%dT%H:%M")}, by)

    def sprint_report(
        self, ref: str, project: dict | None = None, today: dt.date | None = None
    ) -> dict:
        """Burndown and outcome of a sprint, rebuilt from the activity log: when each task
        joined or left the sprint, and when it was done."""
        s = self.sprint(ref, project)
        today = today or dt.date.today()
        with self.db.connect() as db:
            ids = {r[0] for r in db.execute("SELECT id FROM tasks WHERE sprint_id = ?", (s["id"],))}
            ids |= {r[0] for r in db.execute(
                "SELECT DISTINCT task_id FROM activity WHERE field = 'sprint_id' AND (old = ? OR new = ?)",
                (s["name"], s["name"]))}  # fmt: skip
        start = dt.date.fromisoformat(s["start"]) if s["start"] else today
        end = dt.date.fromisoformat(s["end"]) if s["end"] else max(today, start)
        closed = dt.date.fromtimestamp(s["closed_at"]) if s.get("closed_at") else None
        tasks = []
        for tid in ids:
            t = self.db.task(tid, deleted=True)
            if t is None or t["project_id"] != s["project_id"] or t["deleted_at"]:
                continue
            joined, left = dt.date.fromtimestamp(t["created_at"]), None
            for a in reversed(self.db.activity(tid)):
                if a["field"] != "sprint_id":
                    continue
                day = dt.date.fromtimestamp(a["at"])
                if a["new"] == s["name"]:
                    joined, left = day, None
                elif a["old"] == s["name"]:
                    left = day
            if t["sprint_id"] != s["id"] and left is None:
                continue
            done_on = dt.date.fromtimestamp(t["done_at"]) if t["done_at"] else None
            tasks.append({"task": t, "joined": joined, "left": left, "done": done_on})
        use_points = any(x["task"]["estimate"] for x in tasks)
        size = (lambda t: t["estimate"] or 0) if use_points else (lambda t: 1)  # noqa: E731
        last = min(end, closed or today, today)
        days = []
        committed = sum(size(x["task"]) for x in tasks if x["joined"] <= start)
        span = max(1, (end - start).days)
        d = start
        while d <= end:
            remaining = None
            if d <= last:
                remaining = sum(
                    size(x["task"]) for x in tasks
                    if x["joined"] <= d and (x["left"] is None or x["left"] > d)
                    and (x["done"] is None or x["done"] > d)
                )  # fmt: skip
            ideal = round(committed * (1 - (d - start).days / span), 2)
            days.append({"date": d.isoformat(), "remaining": remaining, "ideal": max(ideal, 0)})
            d += dt.timedelta(days=1)
        briefs = lambda xs: [_brief(x["task"]) | {"estimate": x["task"]["estimate"]} for x in xs]  # noqa: E731
        return {
            "sprint": s,
            "unit": "points" if use_points else "tasks",
            "days": days,
            "committed": committed,
            "done": briefs(
                [x for x in tasks if x["done"] and (x["left"] is None or x["done"] <= x["left"])]
            ),
            "not_done": briefs(
                [x for x in tasks if not x["done"] or (x["left"] and x["done"] > x["left"])]
            ),
            "added": briefs([x for x in tasks if x["joined"] > start]),
            "minutes": self.time_totals(sprint=s),
        }

    SETTING_KEYS = (
        "ntfy_url",
        "ntfy_token",
        "digest_enabled",
        "digest_time",
        "app_url",
        "ai_model",
        "watch_assigned",
    )

    def settings(self) -> dict:
        return self.db.settings()

    def set_settings(self, values: dict) -> dict:
        for k, v in values.items():
            if k not in self.SETTING_KEYS:
                continue
            if k == "ntfy_url" and v and not str(v).lower().startswith(("http://", "https://")):
                raise TrackerError("The ntfy address starts with http:// or https://.")
            if k == "digest_time" and v and not re.fullmatch(r"\d{2}:\d{2}", str(v)):
                raise TrackerError("The digest time is HH:MM.")
            self.db.set_setting(k, v if v not in ("",) else None)
        return self.settings()

    def create_sprint(self, project_ref: str, name: str = "", goal: str = "", start=None,
                      end=None, by: str = "you") -> dict:  # fmt: skip
        p = self.project(project_ref, "editor")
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
        if s is not None:
            self.project(s["project_id"], "viewer")
        if s is None:
            raise TrackerError(f'No sprint "{ref}". Use list_sprints.')
        return s

    def update_sprint(self, ref: str, fields: dict, by: str = "you") -> dict:
        s = self.sprint(ref)
        self.project(s["project_id"], "editor")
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
        kind = {"active": "sprint.started", "closed": "sprint.completed"}.get(
            change.get("state"), "sprint.updated"
        )
        self._changed("sprint", "changed", s, by, extra={"sprint_type": kind},
                      changes=[(k, None, None) for k in change if k not in ("state", "closed_at")])  # fmt: skip
        return s

    def note(self, ref: str) -> dict:
        ref = (ref or "").strip()
        n = self.db.note(ref)
        if n is not None and self.access is not None and self.access.note_role(n) is None:
            n = None
        if n is None:
            found = self.db.notes(query="", visible=self.visible())
            exact = [x for x in found if x["title"].lower() == ref.lower()]
            near = exact or [x for x in found if ref.lower() and ref.lower() in x["title"].lower()]
            n = self.db.note(near[0]["id"]) if near else None
        if n is None:
            raise TrackerError(f'No note "{ref}". Use list_notes to find it.')
        return n

    def create_note(self, title: str, body: str = "", project: str | None = None, by: str = "you",
                    client: str | None = None) -> dict:  # fmt: skip
        pid = self.project(project, "editor")["id"] if project else None
        owner = self.me() if self.access is not None else None
        n = self.db.insert_note(
            (title or "").strip()[:300] or "Untitled",
            (body or "")[:200_000],
            pid,
            by,
            owner=None if owner == "me" else owner,
        )
        shared = self.access.made("note", n) if self.access is not None and not pid else None
        self._changed("note", "created", n, by, client)
        return n | ({"shared_with": shared} if shared else {})

    def update_note(self, ref: str, fields: dict, by: str = "you", client: str | None = None,
                    new_revision: bool = False) -> dict:  # fmt: skip
        n = self.note(ref)
        self._need("note", n)
        change: dict = {}
        if fields.get("title") is not None:
            change["title"] = str(fields["title"]).strip()[:300] or n["title"]
        if fields.get("body") is not None:
            change["body"] = str(fields["body"])[:200_000]
        if fields.get("pinned") is not None:
            change["pinned"] = bool(fields["pinned"])
        if "project" in fields:
            change["project_id"] = (
                self.project(fields["project"], "editor")["id"] if fields["project"] else None
            )
        n = self.db.update_note(n["id"], change, by, new_revision)
        self._changed("note", "changed", n, by, client, changes=[(k, None, None) for k in change])
        return n

    def delete_note(self, ref: str, by: str = "you") -> dict:
        n = self.note(ref)
        self._need("note", n)
        self.db.set_deleted("notes", n["id"], True)
        self._changed("note", "deleted", n, by)
        return n


def _brief(t: dict) -> dict:
    return {k: t.get(k) for k in ("id", "key", "title", "status", "priority", "assignee", "due",
                                  "done_at", "type", "blocked")}  # fmt: skip
