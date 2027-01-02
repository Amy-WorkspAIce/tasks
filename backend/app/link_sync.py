"""Tasks' side of links shown both ways (AMY-264, ADR-0023).

**Links Tasks holds.** A task's links, and the web addresses in its description, a comment or a
note, are reported to the hub (``amy_common.links``) whenever the task or note changes, so a
Docs page, a workbook, a deck or a Calendar event shows "Linked from: AMY-12 Fix sign-in ·
Tasks". Each report says who may see the task (the project's owner and the people it's shared
with), so a private task's title never shows to others. Everything is sent again at start.

**Links to tasks.** Other apps' items that link to a task show under it (``linked_from``), and
when a task changes the apps linking to it are told (the hub's ``changed``).

**Sharing.** The hub asks Tasks, as the person sharing, which tasks someone can't open yet and
shares them (``describe`` and ``share``), and Tasks' own share dialog asks which items a shared
project's or task's links point to in other apps (``shared_ids``).
"""

import asyncio
import contextlib
import json
import logging

from amy_common.identity import AccessError, Actor
from amy_common.links import LinkClient, LinkHooks, urls_in

from app.service import ALL

log = logging.getLogger(__name__)

FLUSH_SECONDS = 2.0
NOTE = "note-"


def _list(v) -> list:
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.startswith("["):
        with contextlib.suppress(ValueError):
            return json.loads(v)
    return []


class LinkSync:
    def __init__(self, tracker, access, client: LinkClient):
        self.tracker = tracker
        self.db = tracker.db
        self.access = access
        self.client = client
        self.pending: set[str] = set()
        self.wake = asyncio.Event()
        self.titles = None
        self.notices = None
        self.courier = None

    def _people(self, *pairs: tuple[str, str | None]) -> list[str] | None:
        if not self.access.accounts:
            return None
        people: set[str] = set()
        for item_type, item_id in pairs:
            if item_id:
                people |= {s["username"] for s in self.access.shares(item_type, item_id)}
        return sorted(people)

    def task_item(self, t: dict) -> dict:
        p = self.db.project(t["project_id"]) or {}
        visible = self._people(("project", p.get("id")), ("task", t["id"]))
        if visible is not None and p.get("owner"):
            visible.append(p["owner"])
        comments = self.db.rows(
            "SELECT body FROM comments WHERE task_id = ? ORDER BY created_at", (t["id"],)
        )
        targets = [
            {"url": link.get("url"), "label": link.get("title") or ""}
            for link in _list(t.get("links"))
            if isinstance(link, dict) and link.get("url")
        ]
        targets += urls_in(t.get("description"), *[c.get("body") for c in comments])
        return {
            "id": t["key"],
            "title": f"{t['key']} {t['title']}",
            "kind": "task",
            "open": f"/browse/{t['key']}",
            "visible_to": visible,
            "targets": targets,
        }

    def note_item(self, n: dict) -> dict:
        visible = self._people(("note", n["id"]), ("project", n.get("project_id")))
        if visible is not None:
            if n.get("owner"):
                visible.append(n["owner"])
            if n.get("project_id"):
                p = self.db.project(n["project_id"]) or {}
                if p.get("owner"):
                    visible.append(p["owner"])
        return {
            "id": NOTE + n["id"],
            "title": n.get("title") or "Note",
            "kind": "note",
            "open": f"/notes/{n['id']}",
            "visible_to": visible,
            "targets": urls_in(n.get("body")),
        }

    def all_items(self) -> list[dict]:
        tasks = self.db.rows(f"{self.db.TASK_SELECT} WHERE t.deleted_at IS NULL")
        notes = self.db.rows("SELECT * FROM notes WHERE deleted_at IS NULL")
        items = [self.task_item(t) for t in tasks] + [self.note_item(n) for n in notes]
        return [i for i in items if i["targets"]]

    def touch(self, event: dict) -> None:
        """A change from the tracker's live events: send what it touched, in a moment."""
        kind, item_id = event.get("kind"), event.get("id")
        if not item_id:
            return
        if kind == "task":
            self.pending.add(f"task:{item_id}")
        elif kind == "note":
            self.pending.add(f"note:{item_id}")
        elif kind == "project":
            for t in self.db.rows("SELECT id FROM tasks WHERE project_id = ?", (item_id,)):
                self.pending.add(f"task:{t['id']}")
        else:
            return
        self.wake.set()

    async def _send(self, ref: str) -> None:
        kind, _, item_id = ref.partition(":")
        if kind == "task":
            t = self.db.task(item_id, deleted=True)
            if t is None:
                return
            aliases = [
                a["alias"]
                for a in self.db.rows(
                    "SELECT alias FROM task_aliases WHERE task_id = ?", (t["id"],)
                )
            ]
            for old in aliases:
                await self.client.forget(old)
            if t.get("deleted_at"):
                await self.client.forget(t["key"])
            else:
                item = self.task_item(t)
                await self.client.report(item.pop("id"), **item)
            await self.client.changed(t["key"])
        elif kind == "note":
            n = self.db.note(item_id, deleted=True)
            if n is None:
                return
            if n.get("deleted_at"):
                await self.client.forget(NOTE + n["id"])
            else:
                item = self.note_item(n)
                await self.client.report(item.pop("id"), **item)

    async def run(self) -> None:
        """Send everything once, then each change as it happens."""
        if not self.client.managed:
            return
        queue = self.tracker.events.subscribe(ALL)
        try:
            await self.client.report_all(self.all_items())
            while True:
                getter = asyncio.ensure_future(queue.get())
                waker = asyncio.ensure_future(self.wake.wait())
                done, _ = await asyncio.wait({getter, waker}, return_when=asyncio.FIRST_COMPLETED)
                for f in (getter, waker):
                    if f not in done:
                        f.cancel()
                if getter in done:
                    self.touch(getter.result())
                    continue
                self.wake.clear()
                await asyncio.sleep(FLUSH_SECONDS)
                while not queue.empty():
                    self.touch(queue.get_nowait())
                refs, self.pending = self.pending, set()
                for ref in refs:
                    try:
                        await self._send(ref)
                    except Exception:
                        log.exception("Couldn't send links for %s", ref)
        finally:
            self.tracker.events.unsubscribe(ALL, queue)

    def hooks(self) -> LinkHooks:
        return LinkHooks(
            can_see=self._can_see,
            on_changed=self._on_changed,
            describe=self._describe,
            share=self._share,
            shared_ids=self._shared_ids,
            on_ask=self._ask,
        )

    async def _ask(self, ref: str, person: str) -> str | None:
        """Someone who can't open a task asks its project's owner to share it (AMY-272)."""
        t = self._task(ref)
        p = self.db.project(t["project_id"]) if t else None
        owner = (p or {}).get("owner")
        if not t or not owner or owner.lower() == person.lower():
            return None
        if self.notices is not None:
            notice = self.notices.record(
                owner,
                "access",
                f"{person} asks to open {t['key']}",
                f"{t['key']} {t['title']}: share it from its Share button if they should see it.",
                link=f"/browse/{t['key']}",
                source=f"access:{t['id']}:{person.lower()}",
            )
            if notice is not None and self.courier is not None:
                await self.courier.deliver(owner, notice)
        return owner

    def _task(self, ref: str) -> dict | None:
        return self.db.task(ref)

    def _can_see(self, ref: str) -> bool:
        if ref.startswith(NOTE):
            n = self.db.note(ref.removeprefix(NOTE))
            return bool(n and self.access.note_role(n))
        t = self._task(ref)
        return bool(t and self.access.task_role(t))

    def _on_changed(self, target_app: str, target_id: str, item_ids: list[str], by: str) -> None:
        if self.titles is not None:
            self.titles.forget(target_app, target_id)

    def _describe(self, ids: list[str], person: str) -> list[dict]:
        them = Actor(person, "member")
        out = []
        for ref in ids:
            t = self._task(ref)
            if t is None or not self.access.task_role(t):
                continue
            out.append(
                {
                    "id": ref,
                    "title": f"{t['key']} {t['title']}",
                    "kind": "task",
                    "can_share": self.access.can_share("task", t),
                    "person_sees": bool(self.access.task_role(t, them)),
                }
            )
        return out

    def _share(self, ids: list[str], person: str, role: str) -> int:
        them = Actor(person, "member")
        n = 0
        for ref in ids:
            t = self._task(ref)
            if t is None or not self.access.can_share("task", t) or self.access.task_role(t, them):
                continue
            try:
                self.access.share("task", t, person, role)
                n += 1
            except AccessError:
                continue
        return n

    def _shared_ids(self, ids: list[str]) -> list[str]:
        out: list[str] = []
        for ref in ids:
            if ref.startswith("project:"):
                p = self.db.project(ref.removeprefix("project:"))
                if p and self.access.project_role(p) == "owner":
                    rows = self.db.rows(
                        f"{self.db.TASK_SELECT} WHERE t.project_id = ? AND t.deleted_at IS NULL",
                        (p["id"],),
                    )
                    out += [r["key"] for r in rows]
                    notes = self.db.rows(
                        "SELECT id FROM notes WHERE project_id = ? AND deleted_at IS NULL",
                        (p["id"],),
                    )
                    out += [NOTE + r["id"] for r in notes]
            elif ref.startswith(NOTE):
                n = self.db.note(ref.removeprefix(NOTE))
                if n and self.access.can_share("note", n):
                    out.append(ref)
            else:
                t = self._task(ref)
                if t and self.access.can_share("task", t):
                    out.append(t["key"])
        return out[:500]
