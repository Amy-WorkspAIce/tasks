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

import re
from dataclasses import dataclass

from amy_common.identity import (  # noqa: F401
    EVERYONE,
    RANK,
    ROLES,
    SERVICE,
    USERNAME,
    AccessError,
    Actor,
    Identity,
    _actor,
    current,
    sign_token,
    use,
)
from amy_common.scopes import OLD_GRANT

from app.db import Database

ITEM_TYPES = ("project", "task", "note")


@dataclass
class Visible:
    """What a person can see: whole projects, single tasks shared with them, and notes."""

    projects: set[str]
    tasks: set[str]
    notes: set[str]
    guest_projects: set[str]


class Access:
    """Tasks' rules on top of the shared accounts (amy_common.identity, ADR-0016): who owns
    projects and notes, and how roles pass from a project to its tasks and notes."""

    def __init__(self, db: Database, hub_secret: str | None, app_id: str = "tasks",
                 scopes=None):  # fmt: skip
        self.db = db
        self.id = Identity(db.connect, hub_secret, app_id, "Tasks", "tks_", "tsk_")
        self.scopes = scopes
        if self.id.owner() is None and (old := db.settings().get("owner")):
            self.id.set_meta("owner", old)
        self._scope_older_keys()

    @property
    def secret(self) -> str | None:
        return self.id.secret

    @property
    def accounts(self) -> bool:
        """Whether sign-in through the hub is set up (the hub passed a secret)."""
        return self.id.accounts

    def owner(self) -> str | None:
        """The account that claimed the data from before accounts (the main user)."""
        return self.id.owner()

    def me(self, actor: Actor | None = None) -> str:
        """The username "me" means: the signed-in person, or for the service the owner."""
        return self.id.me(actor)

    def is_me(self, name: str | None, actor: Actor | None = None) -> bool:
        if not name:
            return False
        me = self.me(actor)
        return name.lower() in {me.lower(), "me"} if me == "me" else name.lower() == me.lower()

    def is_person(self, name: str | None) -> bool:
        """A name that is a person with notifications: an account, or "me" before accounts."""
        return name == "me" or self.id.is_user(name)

    def verify(self, token: str) -> dict:
        return self.id.verify(token)

    def sign_in(self, token: str) -> tuple[str, Actor, bool]:
        """Exchange a hub token for a session. Returns (session token, actor, claimed)."""
        session, actor, claimed = self.id.sign_in(token)
        if claimed:
            self.claim(actor.username)
        return session, actor, claimed

    def session(self, token: str) -> Actor | None:
        return self.id.session(token)

    def sign_out(self, token: str) -> None:
        self.id.sign_out(token)

    def actor_for(self, token: str, api_key: str) -> Actor | None:
        return self.id.actor_for(token, api_key)

    def service_key(self, token: str) -> Actor | None:
        """The bot a service key acts as, or None."""
        return self.id.service_key(token)

    def default_scopes(self, role: str) -> list[str] | None:
        """A bot's scopes from its role, least privilege (AMY-129): viewer reads; editor reads
        and writes, never projects:admin (an admin ticks that on purpose)."""
        if self.scopes is None:
            return None
        return self.scopes.for_role(role)

    def _scope_older_keys(self) -> None:
        """Keys from before scopes (0.16) get them from their role, once."""
        if self.scopes is None:
            return
        for k in self.id.service_keys():
            if k["scopes"] is None:
                roles = {r["role"] for r in self.db.rows(
                    "SELECT role FROM shares WHERE username = ?", (k["name"],))}  # fmt: skip
                self.id.set_scopes(k["id"], self.default_scopes(
                    "editor" if "editor" in roles else "viewer"))  # fmt: skip

    def service_keys(self) -> list[dict]:
        keys = self.id.service_keys()
        for k in keys:
            k["projects"] = self.db.rows(
                "SELECT p.key, p.name, s.role FROM shares s JOIN projects p ON p.id = s.item_id "
                "WHERE s.item_type = 'project' AND s.username = ? ORDER BY p.key",
                (k["name"],),
            )
        return keys

    def _key_row(self, key_id: str) -> dict:
        return self.id.service_key_row(key_id)

    def _check_scopes(self, scopes: list[str] | None) -> list[str] | None:
        if scopes is None or self.scopes is None:
            return scopes
        _have, unknown = self.scopes.known(scopes)
        if unknown:
            raise AccessError(f"Tasks has no scope {', '.join(unknown)}.", 400)
        return scopes

    def create_service_key(self, name: str, projects: list[dict], role: str,
                           actor: Actor | None = None,
                           scopes: list[str] | None = None) -> tuple[str, dict]:  # fmt: skip
        """A new bot with access to these projects. Returns (the key, shown once; its info)."""
        actor = actor or current()
        if not projects:
            raise AccessError("Pick at least one project the key may use.", 400)
        if role not in ("viewer", "editor"):
            raise AccessError("The role is viewer or editor.", 400)
        for p in projects:
            if self.project_role(p, actor) != "owner":
                raise AccessError(f"Only the owner of {p['key']} can give a bot access to it.")
        scopes = self._check_scopes(scopes)
        key, row = self.id.create_service_key(name, self.me(actor))
        self.id.set_scopes(row["id"], scopes if scopes is not None else self.default_scopes(role))
        self.set_service_scope(row["id"], projects, role, actor)
        return key, next(k for k in self.service_keys() if k["id"] == row["id"])

    def set_service_scope(self, key_id: str, projects: list[dict], role: str,
                          actor: Actor | None = None,
                          scopes: list[str] | None = None) -> dict:  # fmt: skip
        """Which projects a bot may use, as viewer or editor (replaces what it had), and
        (if given) its scopes."""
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
        if scopes is not None:
            self.id.set_scopes(key_id, self._check_scopes(scopes))
        for pid in self.id.bot_items("project", row["name"]):
            if pid not in wanted:
                p = self.db.project(pid)
                if p is None or self.project_role(p, actor) == "owner":
                    self.forget_share("project", pid, row["name"])
        for p in projects:
            self.share("project", p, row["name"], role, actor)
        return next(k for k in self.service_keys() if k["id"] == key_id)

    def put_hub_account(
        self, hub_id: str, name: str, key_hash: str, grants: dict, sponsor: str | None = None
    ) -> list[str]:
        """Add or update a service account pushed by the hub. ``grants`` may hold
        ``{"projects": [keys], "role": "viewer"|"editor"}``: it then replaces the projects the
        bot can use (without it, what was set here stays), and ``{"scopes": [...]}``: what it
        may do (without it, nothing: an Admin Dashboard from before scopes, AMY-129). A named project that doesn't exist yet is
        one the bot may create. ``sponsor`` is the hub person it works for (AMY-183). Returns
        notes for the hub."""
        row = self.id.put_hub_account(hub_id, name, key_hash)
        name = row["name"]
        notes: list[str] = []
        role = grants.get("role") or "viewer"
        if role not in ("viewer", "editor"):
            raise AccessError("The role is viewer or editor.", 400)
        if "scopes" in grants and self.scopes is not None:
            have, unknown = self.scopes.known(grants.get("scopes") or [])
            notes += [f"Tasks has no scope {s}" for s in unknown]
            self.id.set_scopes(row["id"], have)
        else:
            self.id.set_scopes(row["id"], [OLD_GRANT])
            notes.append("Tasks: the grant has no scopes, so it may do nothing; update the "
                         "Admin Dashboard")  # fmt: skip
        named = grants.get("projects") if "projects" in grants else None
        self.id.set_bot_grant(name, named, role, sponsor)
        self.share_what_bots_own(name)
        if "projects" in grants:
            wanted = []
            scopes = grants.get("scopes") if "scopes" in grants else []
            for ref in grants.get("projects") or []:
                p = self.db.project(str(ref))
                if p is None:
                    write = None if "projects:admin" in (scopes or []) else "tasks:write"
                    notes.append(self.id.missing_note(name, str(ref).upper(), "project",
                                                      role if write else "editor", scopes, write))  # fmt: skip
                else:
                    wanted.append(p)
            ids = {p["id"] for p in wanted}
            for pid in self.id.bot_items("project", name):
                if pid not in ids:
                    self.forget_share("project", pid, name)
            for p in wanted:
                self.share("project", p, name, role, SERVICE)
        return notes

    def share_what_bots_own(self, only: str | None = None) -> int:
        """Projects and notes a bot owns from before AMY-183 are shared with the person it
        works for as editor, so they show for that person on every device (AMY-119)."""
        with self.db.connect() as conn:
            bots = [r[0] for r in conn.execute("SELECT username FROM users WHERE role = 'bot'")]
            owned = [
                (kind, r[0], r[1])
                for kind, table in (("project", "projects"), ("note", "notes"))
                for r in conn.execute(f"SELECT id, owner FROM {table} WHERE owner IS NOT NULL")  # noqa: S608
            ]
        shared = 0
        for kind, item_id, owner in owned:
            bot = next((b for b in bots if self.id.same(b, owner)), None)
            if bot is None or (only and not self.id.same(bot, only)):
                continue
            sponsor = self.id.sponsor_of(bot)
            if not sponsor or self.id.same(sponsor, bot):
                continue
            if self.id.shared_role(kind, item_id, sponsor) is None:
                self.id.set_share(kind, item_id, sponsor, "editor", bot, owner=owner)
                shared += 1
        return shared

    def every_project(self) -> list[dict]:
        """For admins: every project and list with its owner and who it's shared with."""
        rows = self.db.projects() + self.db.projects(archived=True)
        seen: set[str] = set()
        out = []
        for p in rows:
            if p["id"] in seen:
                continue
            seen.add(p["id"])
            out.append({
                "key": p["key"], "name": p["name"], "kind": p.get("kind") or "project",
                "owner": p.get("owner"), "personal": bool(p.get("personal")),
                "archived": bool(p.get("archived_at")),
                "shares": [{"username": s["username"], "role": s["role"]}
                           for s in self.shares("project", p["id"])],
            })  # fmt: skip
        return sorted(out, key=lambda p: (p["archived"], p["key"]))

    def remove_hub_account(self, hub_id: str) -> None:
        self.id.remove_hub_account(hub_id)

    def rotate_service_key(self, key_id: str) -> str:
        """A new key for the same bot; the old one stops working at once."""
        return self.id.rotate_service_key(key_id)

    def revoke_service_key(self, key_id: str, from_hub: bool = False) -> None:
        """Delete the key and everything shared with its bot. What it did stays in history."""
        self.id.revoke_service_key(key_id, from_hub)

    def forget_share(self, item_type: str, item_id: str, username: str) -> None:
        self.id.set_share(item_type, item_id, username, None, "")

    def users(self) -> list[dict]:
        return self.id.users()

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
        self.id.set_meta("owner", username)
        self.db.set_setting("owner", username)
        self.name_old_history()

    ACTOR_COLUMNS = ("created_by", "updated_by", "author", "by")
    PERSON_COLUMNS = ("assignee", "watcher")

    def name_old_history(self) -> int:
        """Once the main user is known, rewrite "you" and "me" from before accounts to their
        name everywhere a change, comment or assignment records a person (AMY-130)."""
        owner = self.owner()
        if not owner or self.db.settings().get("history_named") == owner:
            return 0
        changed = 0
        with self.db.connect() as conn:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )]  # fmt: skip
            for table in tables:
                cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}  # noqa: S608
                for col in cols & set(self.ACTOR_COLUMNS):
                    changed += conn.execute(
                        f"UPDATE OR IGNORE {table} SET {col} = ? WHERE {col} IN ('you', 'me')",  # noqa: S608
                        (owner,),
                    ).rowcount
                for col in cols & set(self.PERSON_COLUMNS):
                    changed += conn.execute(
                        f"UPDATE OR IGNORE {table} SET {col} = ? WHERE {col} = 'me'",  # noqa: S608
                        (owner,),
                    ).rowcount
        self.db.set_setting("history_named", owner)
        return changed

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

    def _shared_role(self, item_type: str, item_id: str, username: str) -> str | None:
        return self.id.shared_role(item_type, item_id, username)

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
                via = "editor"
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
        return actor.admin

    def can_notify(self, watcher: str, event: dict) -> bool:
        """Whether a watcher may still be told about an event (they may have lost access)."""
        row = self.db.one("SELECT username, role FROM users WHERE username = ?", (watcher,))
        if row is None:
            return True
        return self.can_see_event(event, Actor(row["username"], row["role"]))

    def can_share(self, item_type: str, item: dict, actor: Actor | None = None) -> bool:
        """Owners share: the project's owner for it and its tasks; a note's owner for the note."""
        actor = actor or current()
        if item_type == "task":
            p = self.db.project(item["project_id"])
            return bool(p) and self.project_role(p, actor) == "owner"
        return self.role(item_type, item, actor) == "owner"

    def shares(self, item_type: str, item_id: str) -> list[dict]:
        return self.id.shares(item_type, item_id)

    def made(self, item_type: str, item: dict) -> str | None:
        """After a project or note is made: bots whose grant names a new project's key get it
        at their role (AMY-182), and what a bot made is shared with the person it works for
        (AMY-183). Returns who that was."""
        if item_type == "project":
            for name, role in self.id.bots_granted(item["key"]):
                if not self.id.same(name, item.get("owner")):
                    self.id.set_share("project", item["id"], name, role, "hub", item.get("owner"))
        return self.id.share_bot_made(item_type, item["id"], current(), owner=item.get("owner"))

    def share(self, item_type: str, item: dict, username: str, role: str | None,
              actor: Actor | None = None) -> list[dict]:  # fmt: skip
        """Share an item with someone (or everyone, "*") as viewer or editor; role None stops it."""
        actor = actor or current()
        if item_type not in ITEM_TYPES:
            raise AccessError(f"You can share a {', a '.join(ITEM_TYPES)}.", 400)
        if not self.can_share(item_type, item, actor):
            self.need(item_type, item, "viewer", actor)
            raise AccessError(f"Only the owner can share this {item_type}.")
        owner = (
            item.get("owner")
            if item_type != "task"
            else (self.db.project(item["project_id"]) or {}).get("owner")
        )
        return self.id.set_share(item_type, item["id"], username, role, self.me(actor), owner)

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
        rows = self.id.shared_with(u)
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
        self.id.forget_item(item_type, item_id)


def _brief_project(p: dict) -> dict:
    return {k: p.get(k) for k in ("id", "key", "name", "owner")}
