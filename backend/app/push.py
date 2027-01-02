"""Push: everything that changes becomes an event, and events reach whoever subscribed.

Every change the Tracker makes is recorded once in the **event log** (``event_log``) with a
type from ``EVENT_TYPES`` (a change can carry several: moving a task to Done is
``task.status_changed`` and ``task.completed`` and ``task.updated``), who did it, and the
fields that changed. From there:

- **Live stream** (``/api/events``): open pages and other clients get each event as it
  happens, filtered by project, task or type; a client that reconnects with ``Last-Event-ID``
  (or ``?after=``) first gets what it missed.
- **Watches**: someone (``me``, ``amy``, or a name) watches a task or a whole project; matching
  events by *someone else* become **notifications** (an inbox with unread counts, a toast in
  open pages, and an ntfy push). Tasks assigned to you are watched without asking, unless
  turned off in Settings.
- **Webhooks**: other systems register a URL with the event types (and optionally the project
  or task) they want; each matching event is POSTed as JSON, signed with the webhook's secret,
  and retried with backoff until it's accepted. Deliveries are logged and can be resent.

Events, deliveries and notifications are kept for 30 days.
"""

import asyncio
import datetime as dt
import fnmatch
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Callable

import httpx
from amy_common.activity import ripple_fields

log = logging.getLogger(__name__)

EVENT_TYPES: dict[str, str] = {
    "task.created": "A task was created (including the next one of a repeating task)",
    "task.updated": "Anything about a task changed",
    "task.status_changed": "A task moved to another status (column)",
    "task.completed": "A task was finished",
    "task.reopened": "A finished task was opened again",
    "task.assigned": "A task's assignee changed",
    "task.priority_changed": "A task's priority changed",
    "task.due_changed": "A task's due date changed",
    "task.sprint_changed": "A task moved into, out of or between sprints",
    "task.moved": "A task was reordered on the board",
    "task.commented": "Someone commented on a task",
    "task.attached": "Someone attached a file to a task",
    "task.linked": "Tasks were linked (blocks, duplicates, relates to)",
    "task.unlinked": "A link between tasks was removed",
    "task.time_logged": "Time was logged on a task",
    "task.reminder": "A task's reminder went off",
    "task.deleted": "A task was moved to the trash",
    "task.restored": "A task came back from the trash",
    "project.created": "A project was created",
    "project.updated": "A project's name, description, workflow or fields changed",
    "project.archived": "A project was archived",
    "sprint.created": "A sprint was planned",
    "sprint.started": "A sprint started",
    "sprint.completed": "A sprint was completed",
    "sprint.updated": "A sprint was renamed or re-dated",
    "note.created": "A note was written",
    "note.updated": "A note changed",
    "note.deleted": "A note was moved to the trash",
    "ping": "A test delivery (sent from Settings or the API)",
}

KEEP_SECONDS = 30 * 86400
RETRIES = [60, 300, 1800, 7200, 21600]
DISABLE_AFTER = 20
TIMEOUT = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS event_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    type TEXT NOT NULL,
    types TEXT NOT NULL,
    kind TEXT NOT NULL,
    project_id TEXT,
    task_id TEXT,
    by TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS event_log_by_project ON event_log(project_id, id);
CREATE INDEX IF NOT EXISTS event_log_by_task ON event_log(task_id, id);
CREATE TABLE IF NOT EXISTS watches (
    id TEXT PRIMARY KEY,
    watcher TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    events TEXT NOT NULL DEFAULT '["*"]',
    created_at REAL NOT NULL,
    UNIQUE (watcher, target_type, target_id)
);
CREATE INDEX IF NOT EXISTS watches_by_target ON watches(target_type, target_id);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    watcher TEXT NOT NULL,
    event_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    task_key TEXT,
    created_at REAL NOT NULL,
    read_at REAL,
    pushed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS notifications_by_watcher ON notifications(watcher, read_at, id);
CREATE TABLE IF NOT EXISTS webhooks (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    secret TEXT NOT NULL,
    events TEXT NOT NULL DEFAULT '["*"]',
    project_id TEXT,
    task_id TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    failures INTEGER NOT NULL DEFAULT 0,
    disabled_reason TEXT,
    last_status INTEGER,
    last_at REAL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
    id TEXT PRIMARY KEY,
    webhook_id TEXT NOT NULL REFERENCES webhooks(id) ON DELETE CASCADE,
    event_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_at REAL NOT NULL,
    response_status INTEGER,
    error TEXT,
    created_at REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS deliveries_due ON deliveries(status, next_at);
CREATE INDEX IF NOT EXISTS deliveries_by_webhook ON deliveries(webhook_id, created_at);
"""


class PushError(ValueError):
    """A subscription that doesn't fit; the message says how to fix it."""


def matches(patterns: list[str], types: list[str]) -> bool:
    """Whether any of the event's types fits any pattern ("*", "task.*", "task.assigned")."""
    return any(fnmatch.fnmatchcase(t, p) for p in patterns for t in types)


def clean_patterns(events) -> list[str]:
    if events in (None, "", []):
        return ["*"]
    items = events if isinstance(events, list) else str(events).split(",")
    out = []
    for e in items:
        e = str(e).strip()
        if not e:
            continue
        if e != "*" and not any(fnmatch.fnmatchcase(t, e) for t in EVENT_TYPES):
            known = ", ".join(sorted(EVENT_TYPES))
            raise PushError(f'"{e}" matches no event type. Use "*", "task.*" or one of: {known}.')
        if e not in out:
            out.append(e)
    return out[:40]


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """The X-Amy-Signature value: HMAC-SHA256 of "<timestamp>.<body>" with the secret."""
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def _who(by: str) -> str:
    return {"amy": "Amy", "you": "You", "me": "You", "import": "An import", "system": "Tasks"}.get(
        by, by or "Someone"
    )


def task_label(task: dict, sep: str = ": ") -> str:
    """A task as notifications name it: "WEB-12: Fix login", or for a list (whose tasks show no
    key) "Milk · Groceries"."""
    if task.get("project_kind") == "list" and task.get("project_name"):
        return f"{task.get('title', '')} · {task['project_name']}"
    return f"{task.get('key', '')}{sep}{task.get('title', '')}"


def describe(event: dict) -> tuple[str, str]:
    """(title, message) for a notification about an event."""
    who = _who(event.get("by", ""))
    task = event.get("task") or {}
    title = task_label(task) if task else (event.get("project") or {}).get("name", "Tasks")
    types = event.get("types") or [event.get("type")]
    changes = {c["field"]: c for c in event.get("changes", [])}
    if "task.created" in types:
        msg = f"{who} created it"
    elif "task.completed" in types:
        msg = f"{who} finished it"
    elif "task.reopened" in types:
        msg = f"{who} reopened it"
    elif "task.status_changed" in types:
        msg = f"{who} moved it to {task.get('status_name') or changes['status']['new']}"
    elif "task.assigned" in types:
        new = changes["assignee"]["new"]
        msg = (
            f"{who} assigned it to {_who(new) if new in ('me', 'amy') else new}"
            if new
            else f"{who} unassigned it"
        )
    elif "task.commented" in types:
        body = (event.get("comment") or {}).get("body", "")
        msg = f"{who} commented: {body[:200]}"
    elif "task.attached" in types:
        msg = f"{who} attached {(event.get('attachment') or {}).get('name', 'a file')}"
    elif "task.deleted" in types:
        msg = f"{who} deleted it"
    elif "task.reminder" in types:
        msg = "Reminder" + (f" (due {task['due']})" if task.get("due") else "")
    elif "task.linked" in types or "task.unlinked" in types:
        link = event.get("link") or {}
        verb = "linked" if "task.linked" in types else "unlinked"
        msg = f"{who} {verb} it: {link.get('relation', '')} {link.get('other', '')}".strip()
    elif "task.time_logged" in types:
        msg = f"{who} logged {event.get('minutes', 0):g} min"
    elif event.get("kind") == "sprint":
        sprint = event.get("sprint") or {}
        msg = f"{who} {types[0].split('.')[1]} the sprint {sprint.get('name', '')}"
        title = (event.get("project") or {}).get("name", "Sprint")
    elif event.get("kind") == "note":
        note = event.get("note") or {}
        msg = f"{who} {types[0].split('.')[1]} the note {note.get('title', '')}"
        title = (event.get("project") or {}).get("name") or "Notes"
    elif event.get("kind") == "project":
        msg = f"{who} {types[0].split('.')[1]} the project"
    else:
        fields = ", ".join(c.replace("_id", "").replace("_", " ") for c in changes) or "it"
        msg = f"{who} changed {fields}"
    return title[:200], msg[:500]


class Push:
    def __init__(self, db, settings: Callable[[], dict], publish: Callable[[dict], None],
                 stream: Callable[[dict], None] | None = None):  # fmt: skip
        self.db = db
        self.settings = settings
        self.publish = publish
        self.stream = stream or (lambda _e: None)
        self.is_person: Callable[[str], bool] = lambda name: name == "me"
        self.can_notify: Callable[[str, dict], bool] = lambda _watcher, _event: True
        self.me: Callable[[], str] = lambda: "me"
        self.wake: asyncio.Event | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        with db.connect() as conn:
            conn.executescript(SCHEMA)
            have = {r[1] for r in conn.execute("PRAGMA table_info(notifications)")}
            if "done_at" not in have:
                conn.execute("ALTER TABLE notifications ADD COLUMN done_at REAL")
            conn.execute("UPDATE deliveries SET status = 'pending' WHERE status = 'sending'")

    def record(self, event: dict) -> dict:
        """Store an event, queue its webhooks, make its notifications. Returns it with its id."""
        now = time.time()
        event = {
            **event,
            "at": dt.datetime.fromtimestamp(now, dt.UTC).isoformat(),
            **ripple_fields(),
        }
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO event_log (at, type, types, kind, project_id, task_id, by, payload) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (now, event["type"], json.dumps(event["types"]), event["kind"],
                 (event.get("project") or {}).get("id"), (event.get("task") or {}).get("id"),
                 event.get("by") or "", "{}"),
            )  # fmt: skip
            event["id"] = cur.lastrowid
            conn.execute("UPDATE event_log SET payload = ? WHERE id = ?",
                         (json.dumps(event), event["id"]))  # fmt: skip
            queued = self._queue(conn, event, now)
            notes = self._notify(conn, event, now)
        self.stream(event)
        for n in notes:
            note = {"kind": "notification", "type": "created", "id": n["id"], "by": event.get("by"),
                    "watcher": n["watcher"], "title": n["title"], "message": n["message"],
                    "key": n["task_key"], "event": event["id"]}  # fmt: skip
            self.publish(note)
            self.stream(note)
        if queued or notes:
            self._poke()
        return event

    def _queue(self, conn, event: dict, now: float) -> int:
        n = 0
        for hook in conn.execute("SELECT * FROM webhooks WHERE active = 1").fetchall():
            if hook["project_id"] and hook["project_id"] != (event.get("project") or {}).get("id"):
                continue
            if hook["task_id"] and hook["task_id"] != (event.get("task") or {}).get("id"):
                continue
            if not matches(json.loads(hook["events"]), event["types"]):
                continue
            conn.execute(
                "INSERT INTO deliveries (id, webhook_id, event_id, next_at, created_at) VALUES (?, ?, ?, ?, ?)",
                (secrets.token_hex(8), hook["id"], event["id"], now, now),
            )
            n += 1
        return n

    def _notify(self, conn, event: dict, now: float) -> list[dict]:
        if event["type"] == "ping" or event.get("notify") is False:
            return []
        task = event.get("task") or {}
        project = event.get("project") or {}
        targets = []
        if task.get("id"):
            targets.append(("task", task["id"]))
        if project.get("id"):
            targets.append(("project", project["id"]))
        watchers: dict[str, list[str]] = {}
        for ttype, tid in targets:
            for w in conn.execute(
                "SELECT watcher, events FROM watches WHERE target_type = ? AND target_id = ?",
                (ttype, tid),
            ):
                watchers.setdefault(w["watcher"], []).extend(json.loads(w["events"]))
        if (
            self.is_person(task.get("assignee") or "")
            and self.settings().get("watch_assigned", True) is not False
        ):
            watchers.setdefault(task["assignee"], []).append("task.*")
        if "task.assigned" in event["types"]:
            for c in event.get("changes", []):
                if (
                    c["field"] == "assignee"
                    and c.get("new")
                    and self.is_person(c["new"])
                    and self.settings().get("watch_assigned", True) is not False
                ):
                    watchers.setdefault(c["new"], []).append("task.assigned")
        made = []
        by = event.get("by") or ""
        for watcher, patterns in watchers.items():
            if by == watcher or (by == "you" and watcher in ("me", self.me())):
                continue
            if not matches(patterns, event["types"]):
                continue
            if not self.can_notify(watcher, event):
                continue
            title, message = describe(event)
            cur = conn.execute(
                "INSERT INTO notifications (watcher, event_id, title, message, task_key, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (watcher, event["id"], title, message, task.get("key"), now),
            )
            made.append({"id": cur.lastrowid, "watcher": watcher, "title": title, "message": message,
                         "task_key": task.get("key")})  # fmt: skip
        return made

    def _poke(self) -> None:
        if self.loop and self.wake:
            try:
                self.loop.call_soon_threadsafe(self.wake.set)
            except RuntimeError:
                pass

    def events(self, *, after: int | None = None, project_id: str | None = None, task_id: str | None = None,
               types: list[str] | None = None, before: int | None = None, limit: int = 100,
               keep: Callable[[dict], bool] | None = None) -> list[dict]:  # fmt: skip
        """Logged events, oldest first after ``after`` (or newest first before ``before``).
        ``keep`` filters them further (what the reader may see)."""
        where, params = ["id > ?"], [after or 0]
        if before:
            where.append("id < ?")
            params.append(before)
        if project_id:
            where.append("project_id = ?")
            params.append(project_id)
        if task_id:
            where.append("task_id = ?")
            params.append(task_id)
        order = "ASC" if after is not None and not before else "DESC"
        rows = self.db.rows(
            f"SELECT payload FROM event_log WHERE {' AND '.join(where)} ORDER BY id {order} LIMIT ?",
            (*params, limit * 5 if types or keep else limit),
        )
        out = [json.loads(r["payload"]) for r in rows]
        if types:
            out = [e for e in out if matches(types, e["types"])]
        if keep:
            out = [e for e in out if keep(e)]
        return out[:limit]

    def last_id(self) -> int:
        row = self.db.one("SELECT max(id) AS id FROM event_log")
        return int((row or {}).get("id") or 0)

    def watch(self, watcher: str, target_type: str, target_id: str, events=None) -> dict:
        patterns = clean_patterns(events)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO watches (id, watcher, target_type, target_id, events, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(watcher, target_type, target_id) "
                "DO UPDATE SET events = excluded.events",
                (
                    secrets.token_hex(6),
                    watcher,
                    target_type,
                    target_id,
                    json.dumps(patterns),
                    time.time(),
                ),
            )
        row = self.db.one(
            "SELECT * FROM watches WHERE watcher = ? AND target_type = ? AND target_id = ?",
            (watcher, target_type, target_id),
        )
        return {**row, "events": json.loads(row["events"])}

    def unwatch(self, watcher: str, target_type: str, target_id: str) -> bool:
        with self.db.connect() as conn:
            return (
                conn.execute(
                    "DELETE FROM watches WHERE watcher = ? AND target_type = ? AND target_id = ?",
                    (watcher, target_type, target_id),
                ).rowcount
                > 0
            )

    def watches(self, watcher: str | None = None, target_type: str | None = None,
                target_id: str | None = None) -> list[dict]:  # fmt: skip
        where, params = [], []
        for col, val in (
            ("watcher", watcher),
            ("target_type", target_type),
            ("target_id", target_id),
        ):
            if val:
                where.append(f"{col} = ?")
                params.append(val)
        sql = (
            "SELECT * FROM watches"
            + (f" WHERE {' AND '.join(where)}" if where else "")
            + " ORDER BY created_at"
        )
        rows = self.db.rows(sql, params)
        for r in rows:
            r["events"] = json.loads(r["events"])
        return rows

    def notifications(self, watcher: str, unread_only: bool = False, limit: int = 50,
                      include_done: bool = False) -> list[dict]:  # fmt: skip
        """A watcher's notifications, newest first. Done ones (in Home's inbox) are left out."""
        where = "watcher = ?" + (" AND read_at IS NULL" if unread_only else "")
        where += "" if include_done else " AND done_at IS NULL"
        return self.db.rows(
            f"SELECT id, watcher, event_id, title, message, task_key, created_at, read_at, done_at "
            f"FROM notifications WHERE {where} ORDER BY id DESC LIMIT ?",
            (watcher, limit),
        )

    def unread(self, watcher: str) -> int:
        row = self.db.one("SELECT count(*) AS n FROM notifications WHERE watcher = ? AND read_at IS NULL "
                          "AND done_at IS NULL", (watcher,))  # fmt: skip
        return int(row["n"])

    def set_done(self, watcher: str, nid: int, done: bool = True) -> bool:
        """Done (out of the inbox, and read), or back again."""
        now = time.time()
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE notifications SET done_at = ?, read_at = coalesce(read_at, ?) "
                "WHERE watcher = ? AND id = ?",
                (now if done else None, now, watcher, nid),
            )
        return cur.rowcount > 0

    def mark_read(self, watcher: str, ids: list[int] | None = None) -> int:
        with self.db.connect() as conn:
            if ids is None:
                cur = conn.execute("UPDATE notifications SET read_at = ? WHERE watcher = ? AND read_at IS NULL",
                                   (time.time(), watcher))  # fmt: skip
            else:
                marks = ",".join("?" * len(ids)) or "NULL"
                cur = conn.execute(
                    f"UPDATE notifications SET read_at = ? WHERE watcher = ? AND read_at IS NULL AND id IN ({marks})",
                    (time.time(), watcher, *ids),
                )
        return cur.rowcount

    @staticmethod
    def _hook(row: dict | None, reveal: bool = False) -> dict | None:
        if row is None:
            return None
        out = dict(row)
        out["events"] = (
            json.loads(out["events"]) if isinstance(out["events"], str) else out["events"]
        )
        out["active"] = bool(out["active"])
        if not reveal:
            out["secret"] = out["secret"][:10] + "…"
        return out

    def webhooks(self) -> list[dict]:
        return [self._hook(r) for r in self.db.rows("SELECT * FROM webhooks ORDER BY created_at")]

    def webhook(self, hid: str, reveal: bool = False) -> dict | None:
        return self._hook(self.db.one("SELECT * FROM webhooks WHERE id = ?", (hid,)), reveal)

    def create_webhook(self, name: str, url: str, events=None, project_id: str | None = None,
                       task_id: str | None = None) -> dict:  # fmt: skip
        url = self._url(url)
        hid = secrets.token_hex(6)
        secret = "whsec_" + secrets.token_urlsafe(24)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO webhooks (id, name, url, secret, events, project_id, task_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (hid, (name or "").strip()[:80] or url[:80], url, secret,
                 json.dumps(clean_patterns(events)), project_id, task_id, time.time()),
            )  # fmt: skip
        return self.webhook(hid, reveal=True)

    @staticmethod
    def _url(url: str) -> str:
        url = (url or "").strip()
        if not url.lower().startswith(("http://", "https://")) or len(url) > 2000:
            raise PushError("A webhook URL starts with http:// or https://.")
        return url

    def update_webhook(self, hid: str, fields: dict) -> dict:
        hook = self.webhook(hid)
        if hook is None:
            raise KeyError(hid)
        change: dict = {}
        if fields.get("name") is not None:
            change["name"] = str(fields["name"]).strip()[:80] or hook["name"]
        if fields.get("url") is not None:
            change["url"] = self._url(fields["url"])
        if fields.get("events") is not None:
            change["events"] = json.dumps(clean_patterns(fields["events"]))
        for k in ("project_id", "task_id"):
            if k in fields:
                change[k] = fields[k] or None
        if fields.get("active") is not None:
            change["active"] = 1 if fields["active"] else 0
            if fields["active"]:
                change |= {"failures": 0, "disabled_reason": None}
        if fields.get("rotate_secret"):
            change["secret"] = "whsec_" + secrets.token_urlsafe(24)
        if change:
            cols = ", ".join(f"{k} = ?" for k in change)
            with self.db.connect() as conn:
                conn.execute(f"UPDATE webhooks SET {cols} WHERE id = ?", (*change.values(), hid))
        return self.webhook(hid, reveal=bool(fields.get("rotate_secret")))

    def delete_webhook(self, hid: str) -> bool:
        with self.db.connect() as conn:
            return conn.execute("DELETE FROM webhooks WHERE id = ?", (hid,)).rowcount > 0

    def deliveries(self, hid: str, limit: int = 30) -> list[dict]:
        rows = self.db.rows(
            "SELECT d.*, e.type AS event_type FROM deliveries d LEFT JOIN event_log e ON e.id = d.event_id "
            "WHERE d.webhook_id = ? ORDER BY d.created_at DESC LIMIT ?",
            (hid, limit),
        )
        return rows

    def redeliver(self, did: str) -> dict:
        row = self.db.one("SELECT * FROM deliveries WHERE id = ?", (did,))
        if row is None:
            raise KeyError(did)
        now = time.time()
        new = secrets.token_hex(8)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO deliveries (id, webhook_id, event_id, next_at, created_at) VALUES (?, ?, ?, ?, ?)",
                (new, row["webhook_id"], row["event_id"], now, now),
            )
        self._poke()
        return self.db.one("SELECT * FROM deliveries WHERE id = ?", (new,))

    def ping(self, hid: str, by: str = "you") -> dict:
        """Queue a test event for one webhook only."""
        if self.webhook(hid) is None:
            raise KeyError(hid)
        now = time.time()
        event = {"type": "ping", "types": ["ping"], "kind": "ping", "by": by,
                 "at": dt.datetime.fromtimestamp(now, dt.UTC).isoformat(),
                 "message": "A test delivery from Tasks."}  # fmt: skip
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO event_log (at, type, types, kind, by, payload) VALUES (?, 'ping', '[\"ping\"]', 'ping', ?, '{}')",
                (now, by),
            )
            event["id"] = cur.lastrowid
            conn.execute(
                "UPDATE event_log SET payload = ? WHERE id = ?", (json.dumps(event), event["id"])
            )
            did = secrets.token_hex(8)
            conn.execute(
                "INSERT INTO deliveries (id, webhook_id, event_id, next_at, created_at) VALUES (?, ?, ?, ?, ?)",
                (did, hid, event["id"], now, now),
            )
        self._poke()
        return self.db.one("SELECT * FROM deliveries WHERE id = ?", (did,))

    async def deliver_due(self, http: httpx.AsyncClient, now: float | None = None) -> int:
        """Send every delivery that's due. Returns how many were attempted."""
        now = now or time.time()
        due = self.db.rows(
            "SELECT d.*, w.url, w.secret, w.active, e.payload FROM deliveries d "
            "JOIN webhooks w ON w.id = d.webhook_id JOIN event_log e ON e.id = d.event_id "
            "WHERE d.status = 'pending' AND d.next_at <= ? ORDER BY d.next_at LIMIT 50",
            (now,),
        )
        mine = []
        with self.db.connect() as conn:
            for d in due:
                if conn.execute("UPDATE deliveries SET status = 'sending' WHERE id = ? AND status = 'pending'",
                                (d["id"],)).rowcount:  # fmt: skip
                    mine.append(d)
        await asyncio.gather(*(self._send(http, d) for d in mine))
        return len(mine)

    async def _send(self, http: httpx.AsyncClient, d: dict) -> None:
        if not d["active"] and json.loads(d["payload"]).get("type") != "ping":
            self._finish(d, "failed", None, "The webhook is switched off.")
            return
        body = d["payload"].encode()
        stamp = str(int(time.time()))
        event = json.loads(d["payload"])
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Amy-WorkspAIce-Tasks",
            "X-Amy-Event": event.get("type", ""),
            "X-Amy-Delivery": d["id"],
            "X-Amy-Timestamp": stamp,
            "X-Amy-Signature": sign(d["secret"], stamp, body),
        }
        status, error = None, None
        try:
            resp = await http.post(d["url"], content=body, headers=headers, timeout=TIMEOUT)
            status = resp.status_code
            if status >= 300:
                error = f"Answered {status}: {resp.text[:200]}"
        except httpx.HTTPError as exc:
            error = f"Couldn't reach it ({exc.__class__.__name__})"
        if error is None:
            self._finish(d, "ok", status, None)
            return
        attempts = d["attempts"] + 1
        if attempts > len(RETRIES):
            self._finish(d, "failed", status, error)
        else:
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE deliveries SET status = 'pending', attempts = ?, next_at = ?, response_status = ?, "
                    "error = ? WHERE id = ?",
                    (attempts, time.time() + RETRIES[attempts - 1], status, error, d["id"]),
                )
        self._hook_result(d["webhook_id"], status, ok=False)

    def _finish(self, d: dict, status: str, code: int | None, error: str | None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE deliveries SET status = ?, attempts = attempts + 1, response_status = ?, error = ?, "
                "finished_at = ? WHERE id = ?",
                (status, code, error, time.time(), d["id"]),
            )
        if status == "ok":
            self._hook_result(d["webhook_id"], code, ok=True)

    def _hook_result(self, hid: str, code: int | None, ok: bool) -> None:
        with self.db.connect() as conn:
            if ok:
                conn.execute("UPDATE webhooks SET failures = 0, last_status = ?, last_at = ? WHERE id = ?",
                             (code, time.time(), hid))  # fmt: skip
                return
            conn.execute(
                "UPDATE webhooks SET failures = failures + 1, last_status = ?, last_at = ? WHERE id = ?",
                (code, time.time(), hid),
            )
            conn.execute(
                "UPDATE webhooks SET active = 0, disabled_reason = ? WHERE id = ? AND failures >= ? AND active = 1",
                (
                    f"Switched off after {DISABLE_AFTER} failed deliveries in a row.",
                    hid,
                    DISABLE_AFTER,
                ),
            )

    def unpushed(self) -> list[dict]:
        return self.db.rows("SELECT * FROM notifications WHERE pushed = 0 ORDER BY id LIMIT 50")

    def mark_pushed(self, ids: list[int]) -> None:
        if ids:
            with self.db.connect() as conn:
                conn.execute(
                    f"UPDATE notifications SET pushed = 1 WHERE id IN ({','.join('?' * len(ids))})",
                    ids,
                )

    def prune(self, now: float | None = None) -> None:
        cutoff = (now or time.time()) - KEEP_SECONDS
        with self.db.connect() as conn:
            conn.execute("DELETE FROM deliveries WHERE created_at < ?", (cutoff,))
            conn.execute("DELETE FROM notifications WHERE created_at < ?", (cutoff,))
            conn.execute("DELETE FROM event_log WHERE at < ? AND id NOT IN (SELECT event_id FROM deliveries)",
                         (cutoff,))  # fmt: skip

    async def run(self, http: Callable[[], httpx.AsyncClient], push_note: Callable) -> None:
        """Send due deliveries and push new notifications, waking early when there's news."""
        self.loop = asyncio.get_running_loop()
        self.wake = asyncio.Event()
        while True:
            try:
                await self.deliver_due(http())
                notes = self.unpushed()
                for n in notes:
                    await push_note(n)
                self.mark_pushed([n["id"] for n in notes])
            except Exception:  # noqa: BLE001
                log.exception("Push loop failed")
            try:
                await asyncio.wait_for(self.wake.wait(), 15)
            except TimeoutError:
                pass
            self.wake.clear()
