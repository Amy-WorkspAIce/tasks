"""Accounts and sharing.

People sign in through the hub: its Open button hands Tasks a short-lived token, signed with
a secret the hub gave this app (``AMY_HUB_SECRET``), that names the hub account. Tasks checks
it and starts a session of its own. The app's API key still works and acts as the service
(Amy, scripts): it sees everything.

Who sees what:

- A project belongs to its owner. The owner shares it with people (or with everyone signed
  in) as **viewer** (read only) or **editor** (change tasks, notes, sprints). Only the owner
  renames, archives or re-shares it.
- One task can be shared on its own: the person sees that task (and its project's name and
  columns) but not the rest of the project.
- A note belongs to its owner, is shared like a project, and is also open to everyone who can
  see the project it is filed under.
- A **service key** acts as a named bot (e.g. "Claude", "CI") for scripts and agents. It is
  shared as viewer or editor on chosen projects, like a person, so it sees only those and
  everything it changes is credited to its name. Only a project's owner can give a bot access.

Data from before accounts has no owner. The first hub **admin** to sign in claims it, and
"me" (the single user of older versions) becomes that admin's username.
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from contextvars import ContextVar
from dataclasses import dataclass

from app.db import Database

ROLES = ("viewer", "editor", "owner")
RANK = {None: 0, "guest": 1, "viewer": 2, "editor": 3, "owner": 4}
EVERYONE = "*"
ITEM_TYPES = ("project", "task", "note")
SESSION_DAYS = 30
TOKEN_LEEWAY = 30  # seconds of clock difference allowed between the hub and this app
USERNAME = re.compile(r"^[A-Za-z0-9_.-]{2,32}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY COLLATE NOCASE,
    hub_id TEXT,
    role TEXT NOT NULL DEFAULT 'member',   -- the hub role: admin or member
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS used_tokens (
    jti TEXT PRIMARY KEY,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS shares (
    item_type TEXT NOT NULL,               -- project, task or note
    item_id TEXT NOT NULL,
    username TEXT NOT NULL COLLATE NOCASE, -- or * for everyone signed in
    role TEXT NOT NULL,                    -- viewer or editor
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY (item_type, item_id, username)
);
CREATE INDEX IF NOT EXISTS shares_by_user ON shares(username, item_type);
CREATE TABLE IF NOT EXISTS service_keys (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE, -- the bot's username
    key_hash TEXT NOT NULL,
    hint TEXT NOT NULL,                    -- the key's last characters, to tell keys apart
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_used_at REAL
);
"""


class AccessError(ValueError):
    """Raised for a missing sign-in (401), something you can't see (404) or can't change (403)."""

    def __init__(self, message: str, status: int = 403):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Actor:
    username: str
    role: str = (
        "member"  # admin or member (from the hub), service (the API key), bot (a service key)
    )

    @property
    def service(self) -> bool:
        return self.role == "service"

    @property
    def admin(self) -> bool:
        return self.role in ("admin", "service")


SERVICE = Actor("you", "service")
_actor: ContextVar[Actor] = ContextVar("tasks_actor", default=SERVICE)


def current() -> Actor:
    """Who the current request acts for (the service outside requests: loops, tools)."""
    return _actor.get()


def use(actor: Actor):
    return _actor.set(actor)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_token(secret: str, claims: dict) -> str:
    """The hub's side, here for tests: ``<payload>.<signature>``, both base64url."""
    payload = _b64(json.dumps(claims, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    return f"{payload}.{_b64(sig)}"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Visible:
    """What a person can see: whole projects, single tasks shared with them, and notes."""

    projects: set[str]
    tasks: set[str]
    notes: set[str]
    guest_projects: set[str]  # projects they only see through a shared task


class Access:
    def __init__(self, db: Database, hub_secret: str | None, app_id: str = "tasks"):
        self.db = db
        self.secret = hub_secret or None
        self.app_id = app_id
        with db.connect() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ identity

    @property
    def accounts(self) -> bool:
        """Whether sign-in through the hub is set up (the hub passed a secret)."""
        return self.secret is not None

    def owner(self) -> str | None:
        """The account that claimed the data from before accounts (the main user)."""
        return self.db.settings().get("owner")

    def me(self, actor: Actor | None = None) -> str:
        """The username "me" means: the signed-in person, or for the service the owner."""
        actor = actor or current()
        if actor.service:
            return self.owner() or "me"
        return actor.username

    def is_me(self, name: str | None, actor: Actor | None = None) -> bool:
        if not name:
            return False
        me = self.me(actor)
        return name.lower() in {me.lower(), "me"} if me == "me" else name.lower() == me.lower()

    def is_person(self, name: str | None) -> bool:
        """A name that is a person with notifications: an account, or "me" before accounts."""
        if not name:
            return False
        if name == "me":
            return True
        return self.db.one("SELECT 1 AS x FROM users WHERE username = ?", (name,)) is not None

    def verify(self, token: str) -> dict:
        """Check a hub sign-in token: signature, audience, expiry and single use."""
        if not self.secret:
            raise AccessError(
                "Sign-in through the hub isn't set up: update Tasks from the hub.", 400
            )
        try:
            payload, sig = (token or "").strip().split(".")
            want = hmac.new(self.secret.encode(), payload.encode(), hashlib.sha256).digest()
            if not hmac.compare_digest(want, _unb64(sig)):
                raise ValueError("bad signature")
            claims = json.loads(_unb64(payload))
        except (ValueError, TypeError) as exc:
            raise AccessError(
                "That sign-in link isn't valid. Open Tasks from the hub again.", 401
            ) from exc
        now = time.time()
        if claims.get("aud") != self.app_id:
            raise AccessError("That sign-in link is for another app.", 401)
        if not isinstance(claims.get("exp"), int | float) or claims["exp"] + TOKEN_LEEWAY < now:
            raise AccessError("That sign-in link has expired. Open Tasks from the hub again.", 401)
        if not USERNAME.match(str(claims.get("name") or "")):
            raise AccessError("That sign-in link has no valid account name.", 401)
        jti = str(claims.get("jti") or "")
        if not jti:
            raise AccessError("That sign-in link isn't valid.", 401)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM used_tokens WHERE expires_at < ?", (now,))
            if conn.execute("SELECT 1 FROM used_tokens WHERE jti = ?", (jti,)).fetchone():
                raise AccessError(
                    "That sign-in link was already used. Open Tasks from the hub again.", 401
                )
            conn.execute("INSERT INTO used_tokens VALUES (?, ?)",
                         (jti, claims["exp"] + TOKEN_LEEWAY + 60))  # fmt: skip
        return claims

    def sign_in(self, token: str) -> tuple[str, Actor, bool]:
        """Exchange a hub token for a session. Returns (session token, actor, claimed)."""
        claims = self.verify(token)
        name = claims["name"]
        role = "admin" if claims.get("role") == "admin" else "member"
        now = time.time()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO users (username, hub_id, role, first_seen, last_seen) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(username) DO UPDATE SET hub_id = excluded.hub_id, role = excluded.role, "
                "last_seen = excluded.last_seen",
                (name, str(claims.get("sub") or ""), role, now, now),
            )
            conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            session = "tks_" + secrets.token_urlsafe(32)
            conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
                         (_hash(session), name, role, now, now + SESSION_DAYS * 86400))  # fmt: skip
        claimed = False
        if role == "admin" and self.owner() is None:
            self.claim(name)
            claimed = True
        return session, Actor(name, role), claimed

    def session(self, token: str) -> Actor | None:
        row = self.db.one(
            "SELECT username, role FROM sessions WHERE token_hash = ? AND expires_at > ?",
            (_hash(token), time.time()),
        )
        return Actor(row["username"], row["role"]) if row else None

    def sign_out(self, token: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))

    # ------------------------------------------------------------------ service keys

    def service_key(self, token: str) -> Actor | None:
        """The bot a service key acts as, or None."""
        row = self.db.one(
            "SELECT id, name, last_used_at FROM service_keys WHERE key_hash = ?", (_hash(token),)
        )
        if row is None:
            return None
        now = time.time()
        if not row["last_used_at"] or now - row["last_used_at"] > 60:
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE service_keys SET last_used_at = ? WHERE id = ?", (now, row["id"])
                )
        return Actor(row["name"], "bot")

    def service_keys(self) -> list[dict]:
        keys = self.db.rows(
            "SELECT id, name, hint, created_by, created_at, last_used_at, "
            "created_by = 'hub' AS from_hub FROM service_keys "
            "ORDER BY name COLLATE NOCASE"
        )
        for k in keys:
            k["from_hub"] = bool(k["from_hub"])
            k["projects"] = self.db.rows(
                "SELECT p.key, p.name, s.role FROM shares s JOIN projects p ON p.id = s.item_id "
                "WHERE s.item_type = 'project' AND s.username = ? ORDER BY p.key",
                (k["name"],),
            )
        return keys

    def _key_row(self, key_id: str) -> dict:
        row = self.db.one("SELECT * FROM service_keys WHERE id = ?", (key_id,))
        if row is None:
            raise AccessError("No such service key.", 404)
        return row

    def create_service_key(
        self, name: str, projects: list[dict], role: str, actor: Actor | None = None
    ) -> tuple[str, dict]:
        """A new bot with access to these projects. Returns (the key, shown once; its info)."""
        actor = actor or current()
        name = (name or "").strip().lstrip("@")
        if not USERNAME.match(name) or name.lower() in ("me", "everyone", "all", "amy"):
            raise AccessError("Name the bot with 2-32 letters, digits, . _ - (not me or amy).", 400)
        taken = self.db.one("SELECT role FROM users WHERE username = ?", (name,))
        if taken or self.db.one("SELECT 1 AS x FROM service_keys WHERE name = ?", (name,)):
            raise AccessError(f"{name} is already a person or a bot here; pick another name.", 400)
        if not projects:
            raise AccessError("Pick at least one project the key may use.", 400)
        if role not in ("viewer", "editor"):
            raise AccessError("The role is viewer or editor.", 400)
        for p in projects:  # check before creating anything
            if self.project_role(p, actor) != "owner":
                raise AccessError(f"Only the owner of {p['key']} can give a bot access to it.")
        key, now = "tsk_" + secrets.token_urlsafe(32), time.time()
        key_id = secrets.token_hex(8)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO service_keys VALUES (?, ?, ?, ?, ?, ?, NULL)",
                (key_id, name, _hash(key), key[-4:], self.me(actor), now),
            )
            conn.execute(
                "INSERT INTO users (username, hub_id, role, first_seen, last_seen) "
                "VALUES (?, '', 'bot', ?, ?)",
                (name, now, now),
            )
        self.set_service_scope(key_id, projects, role, actor)
        return key, next(k for k in self.service_keys() if k["id"] == key_id)

    def set_service_scope(
        self, key_id: str, projects: list[dict], role: str, actor: Actor | None = None
    ) -> dict:
        """Which projects a bot may use, as viewer or editor (replaces what it had)."""
        actor = actor or current()
        row = self._key_row(key_id)
        if role not in ("viewer", "editor"):
            raise AccessError("The role is viewer or editor.", 400)
        if not projects:
            raise AccessError("Pick at least one project (or revoke the key).", 400)
        wanted = {p["id"] for p in projects}
        for p in projects:
            if self.project_role(p, actor) != "owner":
                raise AccessError(f"Only the owner of {p['key']} can give a bot access to it.")
        current_ids = [
            r["item_id"]
            for r in self.db.rows(
                "SELECT item_id FROM shares WHERE item_type = 'project' AND username = ?",
                (row["name"],),
            )
        ]
        for pid in current_ids:
            if pid not in wanted:
                p = self.db.project(pid)
                if p is None or self.project_role(p, actor) == "owner":
                    self.forget_share("project", pid, row["name"])
        for p in projects:
            self.share("project", p, row["name"], role, actor)
        return next(k for k in self.service_keys() if k["id"] == key_id)

    # Service accounts the hub manages: same table, id "hub-<account id>", created_by "hub".

    def put_hub_account(self, hub_id: str, name: str, key_hash: str, grants: dict) -> list[str]:
        """Add or update a service account pushed by the hub. ``grants`` may hold
        ``{"projects": [keys], "role": "viewer"|"editor"}``: it then replaces the projects the
        bot can use (without it, what was set here stays). Returns notes for the hub."""
        name = (name or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", hub_id or ""):
            raise AccessError("Bad account id.", 400)
        if not re.fullmatch(r"[0-9a-f]{64}", key_hash or ""):
            raise AccessError("key_hash is the key's SHA-256 in hex.", 400)
        if not USERNAME.match(name) or name.lower() in ("me", "everyone", "all", "amy"):
            raise AccessError("Name the bot with 2-32 letters, digits, . _ - (not me or amy).", 400)
        key_id, now = f"hub-{hub_id}", time.time()
        existing = self.db.one("SELECT * FROM service_keys WHERE id = ?", (key_id,))
        if existing and existing["name"].lower() != name.lower():
            raise AccessError("Service accounts can't be renamed; make a new one.", 409)
        if existing is None:
            taken = self.db.one("SELECT role FROM users WHERE username = ?", (name,))
            if taken or self.db.one("SELECT 1 AS x FROM service_keys WHERE name = ?", (name,)):
                raise AccessError(f"{name} is already a person or a bot in Tasks.", 409)
        with self.db.connect() as conn:
            if existing:
                conn.execute("UPDATE service_keys SET key_hash = ? WHERE id = ?",
                             (key_hash, key_id))  # fmt: skip
            else:
                conn.execute(
                    "INSERT INTO service_keys VALUES (?, ?, ?, 'hub', 'hub', ?, NULL)",
                    (key_id, name, key_hash, now),
                )
                conn.execute(
                    "INSERT INTO users (username, hub_id, role, first_seen, last_seen) "
                    "VALUES (?, '', 'bot', ?, ?)",
                    (name, now, now),
                )
        notes: list[str] = []
        if "projects" in grants:
            role = grants.get("role") or "viewer"
            if role not in ("viewer", "editor"):
                raise AccessError("The role is viewer or editor.", 400)
            wanted = []
            for ref in grants.get("projects") or []:
                p = self.db.project(str(ref))
                if p is None:
                    notes.append(f"No project {ref} in Tasks")
                else:
                    wanted.append(p)
            ids = {p["id"] for p in wanted}
            for r in self.db.rows(
                "SELECT item_id FROM shares WHERE item_type = 'project' AND username = ?", (name,)
            ):
                if r["item_id"] not in ids:
                    self.forget_share("project", r["item_id"], name)
            for p in wanted:
                self.share("project", p, name, role, SERVICE)
        return notes

    def remove_hub_account(self, hub_id: str) -> None:
        if self.db.one("SELECT 1 AS x FROM service_keys WHERE id = ?", (f"hub-{hub_id}",)):
            self.revoke_service_key(f"hub-{hub_id}", from_hub=True)

    def rotate_service_key(self, key_id: str) -> str:
        """A new key for the same bot; the old one stops working at once."""
        if self._key_row(key_id)["created_by"] == "hub":
            raise AccessError("This account is managed in the hub: rotate its key there.", 400)
        key = "tsk_" + secrets.token_urlsafe(32)
        with self.db.connect() as conn:
            conn.execute("UPDATE service_keys SET key_hash = ?, hint = ? WHERE id = ?",
                         (_hash(key), key[-4:], key_id))  # fmt: skip
        return key

    def revoke_service_key(self, key_id: str, from_hub: bool = False) -> None:
        """Delete the key and everything shared with its bot. What it did stays in history."""
        row = self._key_row(key_id)
        if row["created_by"] == "hub" and not from_hub:
            raise AccessError("This account is managed in the hub: revoke it there.", 400)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM service_keys WHERE id = ?", (key_id,))
            conn.execute("DELETE FROM shares WHERE username = ?", (row["name"],))
            conn.execute("DELETE FROM users WHERE username = ? AND role = 'bot'", (row["name"],))

    def forget_share(self, item_type: str, item_id: str, username: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM shares WHERE item_type = ? AND item_id = ? AND username = ?",
                         (item_type, item_id, username))  # fmt: skip

    def users(self) -> list[dict]:
        return self.db.rows(
            "SELECT username, role, last_seen FROM users ORDER BY username COLLATE NOCASE"
        )

    def claim(self, username: str) -> None:
        """Give the data from before accounts to this person, and turn "me" into them."""
        with self.db.connect() as conn:
            conn.execute("UPDATE projects SET owner = ? WHERE owner IS NULL", (username,))
            conn.execute("UPDATE notes SET owner = ? WHERE owner IS NULL", (username,))
            conn.execute(
                "UPDATE projects SET personal = 1 WHERE key = 'ME' AND owner = ?", (username,)
            )
            conn.execute("UPDATE tasks SET assignee = ? WHERE assignee = 'me'", (username,))
            for table in ("watches", "notifications"):
                conn.execute(f"UPDATE OR IGNORE {table} SET watcher = ? WHERE watcher = 'me'",  # noqa: S608
                             (username,))  # fmt: skip
        self.db.set_setting("owner", username)

    def personal_key(self, username: str) -> str:
        """A free project key for someone's own list, from their name (ALEX, ALEX2...)."""
        base = re.sub(r"[^A-Z0-9]", "", username.upper())
        if not base or not base[0].isalpha():
            base = "U" + base
        base = base[:8] if len(base) >= 2 else base + "X"
        key, n = base, 1
        while self.db.project(key):
            n += 1
            key = f"{base[: 10 - len(str(n))]}{n}"
        return key

    def personal_project(self, username: str) -> dict | None:
        return self.db.one(
            "SELECT * FROM projects WHERE owner = ? AND personal = 1 AND archived_at IS NULL "
            "ORDER BY created_at LIMIT 1",
            (username,),
        )

    # ------------------------------------------------------------------ roles

    def _shared_role(self, item_type: str, item_id: str, username: str) -> str | None:
        rows = self.db.rows(
            "SELECT role FROM shares WHERE item_type = ? AND item_id = ? AND username IN (?, ?)",
            (item_type, item_id, username, EVERYONE),
        )
        return max((r["role"] for r in rows), key=RANK.get, default=None)

    def project_role(self, p: dict, actor: Actor | None = None) -> str | None:
        """owner, editor, viewer, guest (sees it only through a shared task) or None."""
        actor = actor or current()
        if actor.service or (p.get("owner") and p["owner"].lower() == actor.username.lower()):
            return "owner"
        role = self._shared_role("project", p["id"], actor.username)
        if role:
            return role
        guest = self.db.one(
            "SELECT 1 AS x FROM shares s JOIN tasks t ON t.id = s.item_id WHERE s.item_type = 'task' "
            "AND s.username IN (?, ?) AND t.project_id = ? LIMIT 1",
            (actor.username, EVERYONE, p["id"]),
        )
        return "guest" if guest else None

    def task_role(self, t: dict, actor: Actor | None = None) -> str | None:
        actor = actor or current()
        p = self.db.project(t["project_id"])
        role = self.project_role(p, actor) if p else None
        if role == "guest":
            role = None
        shared = None if actor.service else self._shared_role("task", t["id"], actor.username)
        return max((role, shared), key=RANK.get)

    def note_role(self, n: dict, actor: Actor | None = None) -> str | None:
        actor = actor or current()
        if actor.service or (n.get("owner") and n["owner"].lower() == actor.username.lower()):
            return "owner"
        role = self._shared_role("note", n["id"], actor.username)
        if n.get("project_id"):
            p = self.db.project(n["project_id"])
            via = self.project_role(p, actor) if p else None
            if via == "owner":
                via = "editor"  # the project's owner can edit its notes, not re-share them
            if via != "guest":
                role = max((role, via), key=RANK.get)
        return role

    def role(self, item_type: str, item: dict, actor: Actor | None = None) -> str | None:
        return {"project": self.project_role, "task": self.task_role, "note": self.note_role}[
            item_type
        ](item, actor)

    def need(
        self, item_type: str, item: dict, need: str = "viewer", actor: Actor | None = None
    ) -> str:
        """The actor's role on the item, or AccessError: 404 if they can't see it at all."""
        role = self.role(item_type, item, actor)
        if role is None or (role == "guest" and need != "guest"):
            label = item.get("key") or item.get("title") or item_type
            raise AccessError(f'No {item_type} "{label}" (or it isn\'t shared with you).', 404)
        if RANK[role] < RANK[need]:
            what = {"viewer": "see", "editor": "change", "owner": "manage"}[need]
            raise AccessError(
                f"You can only {'view' if role in ('viewer', 'guest') else 'edit'} this {item_type}; "
                f"ask its owner if you need to {what} it."
            )
        return role

    def visible(self, actor: Actor | None = None) -> Visible | None:
        """Everything the actor can see, or None for everything (the service)."""
        actor = actor or current()
        if actor.service:
            return None
        u = actor.username
        projects = {
            r["id"]
            for r in self.db.rows(
                "SELECT id FROM projects WHERE lower(owner) = lower(?) UNION SELECT item_id FROM shares "
                "WHERE item_type = 'project' AND username IN (?, ?)",
                (u, u, EVERYONE),
            )
        }
        tasks = {
            r["item_id"]
            for r in self.db.rows(
                "SELECT item_id FROM shares WHERE item_type = 'task' AND username IN (?, ?)",
                (u, EVERYONE),
            )
        }
        guest = (
            {
                r["project_id"]
                for r in self.db.rows(
                    f"SELECT DISTINCT project_id FROM tasks WHERE id IN ({','.join('?' * len(tasks))})",  # noqa: S608
                    tuple(tasks),
                )
            }
            - projects
            if tasks
            else set()
        )
        notes = {
            r["id"]
            for r in self.db.rows(
                "SELECT id FROM notes WHERE lower(owner) = lower(?) UNION SELECT item_id FROM shares "
                "WHERE item_type = 'note' AND username IN (?, ?)",
                (u, u, EVERYONE),
            )
        }
        return Visible(projects, tasks, notes, guest)

    def can_see_event(self, event: dict, actor: Actor) -> bool:
        """Whether someone may see an event (activity, stream, live changes)."""
        if actor.service:
            return True
        if event.get("kind") == "notification":
            return self.is_me(event.get("watcher"), actor)
        task, note, project = event.get("task") or {}, event.get("note") or {}, event.get("project")
        project_id = project.get("id") if isinstance(project, dict) else project
        kind, item_id = event.get("kind"), event.get("id")
        if not task and kind in ("task", "timer", "reminder") and item_id:
            task = {"id": item_id}
        if not note and kind == "note" and item_id:
            note = {"id": item_id}
        if task.get("id"):
            t = self.db.task(task["id"], deleted=True)
            return bool(t and self.task_role(t, actor))
        if note.get("id"):
            n = self.db.note(note["id"], deleted=True)
            return bool(n and self.note_role(n, actor))
        if project_id:
            p = self.db.project(project_id)
            return bool(p and self.project_role(p, actor) not in (None, "guest"))
        return actor.admin  # events about the app itself (pings)

    def can_notify(self, watcher: str, event: dict) -> bool:
        """Whether a watcher may still be told about an event (they may have lost access)."""
        row = self.db.one("SELECT username, role FROM users WHERE username = ?", (watcher,))
        if row is None:
            return True  # "me" before accounts, Amy, or a name that isn't an account
        return self.can_see_event(event, Actor(row["username"], row["role"]))

    # ------------------------------------------------------------------ sharing

    def can_share(self, item_type: str, item: dict, actor: Actor | None = None) -> bool:
        """Owners share: the project's owner for it and its tasks; a note's owner for the note."""
        actor = actor or current()
        if item_type == "task":
            p = self.db.project(item["project_id"])
            return bool(p) and self.project_role(p, actor) == "owner"
        return self.role(item_type, item, actor) == "owner"

    def shares(self, item_type: str, item_id: str) -> list[dict]:
        return self.db.rows(
            "SELECT username, role, created_at, created_by FROM shares WHERE item_type = ? AND item_id = ? "
            "ORDER BY username = '*' DESC, username COLLATE NOCASE",
            (item_type, item_id),
        )

    def share(self, item_type: str, item: dict, username: str, role: str | None,
              actor: Actor | None = None) -> list[dict]:  # fmt: skip
        """Share an item with someone (or everyone, "*") as viewer or editor; role None stops it."""
        actor = actor or current()
        if item_type not in ITEM_TYPES:
            raise AccessError(f"You can share a {', a '.join(ITEM_TYPES)}.", 400)
        if not self.can_share(item_type, item, actor):
            self.need(item_type, item, "viewer", actor)  # 404 if they can't even see it
            raise AccessError(f"Only the owner can share this {item_type}.")
        username = (username or "").strip().lstrip("@")
        if username.lower() in ("everyone", "all"):
            username = EVERYONE
        if username != EVERYONE and not USERNAME.match(username):
            raise AccessError(
                "Share with a hub username (2-32 letters, digits, . _ -) or everyone.", 400
            )
        owner = (
            item.get("owner")
            if item_type != "task"
            else (self.db.project(item["project_id"]) or {}).get("owner")
        )
        if owner and username.lower() == owner.lower():
            raise AccessError(f"{username} owns it already.", 400)
        if role is not None and role not in ("viewer", "editor"):
            raise AccessError("The role is viewer or editor.", 400)
        with self.db.connect() as conn:
            if role is None:
                conn.execute("DELETE FROM shares WHERE item_type = ? AND item_id = ? AND username = ?",
                             (item_type, item["id"], username))  # fmt: skip
            else:
                conn.execute(
                    "INSERT INTO shares VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(item_type, item_id, username) "
                    "DO UPDATE SET role = excluded.role",
                    (item_type, item["id"], username, role, time.time(), self.me(actor)),
                )
        return self.shares(item_type, item["id"])

    def transfer(
        self, item_type: str, item: dict, username: str, actor: Actor | None = None
    ) -> None:
        """Give a project or note to someone else; the old owner keeps editor access."""
        actor = actor or current()
        if item_type == "task":
            raise AccessError("Tasks belong to their project; transfer the project.", 400)
        if self.role(item_type, item, actor) != "owner":
            raise AccessError(f"Only the owner can give this {item_type} away.")
        if not self.db.one("SELECT 1 AS x FROM users WHERE username = ?", (username,)):
            raise AccessError(f"{username} hasn't signed in to Tasks yet.", 400)
        old = item.get("owner")
        table = "projects" if item_type == "project" else "notes"
        with self.db.connect() as conn:
            conn.execute(f"UPDATE {table} SET owner = ? WHERE id = ?", (username, item["id"]))  # noqa: S608
            if item_type == "project":
                conn.execute("UPDATE projects SET personal = 0 WHERE id = ?", (item["id"],))
            conn.execute("DELETE FROM shares WHERE item_type = ? AND item_id = ? AND username = ?",
                         (item_type, item["id"], username))  # fmt: skip
        if old and old.lower() != username.lower():
            self.share(
                item_type, {**item, "owner": username}, old, "editor", Actor(username, "member")
            )

    def shared_with_me(self, actor: Actor | None = None) -> dict:
        """Projects, tasks and notes others shared with the actor (not their own)."""
        actor = actor or current()
        u = actor.username
        rows = self.db.rows(
            "SELECT item_type, item_id, role, created_by, created_at FROM shares "
            "WHERE username IN (?, ?) ORDER BY created_at DESC",
            (u, EVERYONE),
        )
        out: dict[str, list] = {"projects": [], "tasks": [], "notes": []}
        seen: set[tuple[str, str]] = set()
        for r in rows:
            if (r["item_type"], r["item_id"]) in seen:
                continue
            seen.add((r["item_type"], r["item_id"]))
            meta = {"role": r["role"], "shared_by": r["created_by"], "shared_at": r["created_at"]}
            if r["item_type"] == "project":
                p = self.db.project(r["item_id"])
                if p and (p.get("owner") or "").lower() != u.lower() and p["archived_at"] is None:
                    out["projects"].append({**_brief_project(p), **meta})
            elif r["item_type"] == "task":
                t = self.db.task(r["item_id"])
                if t:
                    out["tasks"].append({**{k: t.get(k) for k in (
                        "id", "key", "title", "status", "priority", "assignee", "due", "done_at",
                        "project_id")}, **meta})  # fmt: skip
            else:
                n = self.db.note(r["item_id"])
                if n and (n.get("owner") or "").lower() != u.lower():
                    out["notes"].append({"id": n["id"], "title": n["title"], "owner": n["owner"],
                                         "updated_at": n["updated_at"], **meta})  # fmt: skip
        return out

    def forget_item(self, item_type: str, item_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "DELETE FROM shares WHERE item_type = ? AND item_id = ?", (item_type, item_id)
            )


def _brief_project(p: dict) -> dict:
    return {k: p.get(k) for k in ("id", "key", "name", "owner")}
