"""Reminders and the daily digest.

A loop checks once a minute (``tick``): reminders whose time has come are sent to open pages
as a server-sent event (the page shows a toast and, if allowed, a browser notification) and,
if an ntfy topic is set in Settings, pushed to the user's phone through ntfy (free, and can be
self-hosted). Once a day at the chosen time, the digest lists what's overdue or due today.
Times are the container's local time, so set TZ.
"""

import asyncio
import base64
import datetime as dt
import logging
from collections.abc import Callable

import httpx

from app.push import task_label
from app.service import Tracker
from app.timeline import STALE_BLOCK_DAYS, blocked_days, blockers

log = logging.getLogger(__name__)


class NotifyError(Exception):
    pass


def header_text(text: str) -> str:
    """Headers are ASCII: anything else (Café, "Milk · Groceries") goes RFC 2047-encoded,
    which ntfy decodes."""
    if text.isascii():
        return text
    return "=?UTF-8?B?" + base64.b64encode(text.encode()).decode() + "?="


class Notifier:
    def __init__(self, tracker: Tracker, http: Callable[[], httpx.AsyncClient]):
        self.tracker = tracker
        self.http = http

    async def push(self, title: str, message: str, *, tags: str = "", click: str = "",
                   priority: str = "default") -> bool:  # fmt: skip
        """Send to ntfy if a topic is set. Returns whether it was sent."""
        s = self.tracker.settings()
        url = s.get("ntfy_url")
        if not url:
            return False
        headers = {
            "Title": header_text(title),
            "Priority": priority,
        }
        if tags:
            headers["Tags"] = tags
        if click:
            headers["Click"] = click
        if s.get("ntfy_token"):
            headers["Authorization"] = f"Bearer {s['ntfy_token']}"
        try:
            resp = await self.http().post(
                url, content=message.encode(), headers=headers, timeout=15
            )
        except httpx.HTTPError as exc:
            raise NotifyError(f"Couldn't reach ntfy at {url}: {exc.__class__.__name__}") from exc
        if resp.status_code >= 400:
            raise NotifyError(f"ntfy answered {resp.status_code}: {resp.text[:200]}")
        return True

    def _link(self, key: str) -> str:
        base = (self.tracker.settings().get("app_url") or "").rstrip("/")
        return f"{base}/?task={key}" if base else ""

    async def tick(self, now: dt.datetime | None = None) -> dict:
        """Send what's due. Returns what was sent (for tests and logs)."""
        now = now or dt.datetime.now()
        sent: dict = {"reminders": [], "digest": None}
        rules = getattr(self.tracker, "automations", None)
        if rules is not None:
            sent["automations"] = rules.check_overdue(now.date())
        for t in self.tracker.due_reminders(now):
            self.tracker.events.publish({
                "kind": "reminder", "type": "due", "id": t["id"], "key": t["key"],
                "title": t["title"], "due": t["due"], "by": "you",
            })  # fmt: skip
            if self.tracker.push is not None:
                event = self.tracker._event(
                    "task", "changed", t, "system", [], ["task.reminder"], {}
                )
                self.tracker.push.record({**event, "notify": False})
            if not self._mine(t):
                sent["reminders"].append(t["key"])
                continue
            due = f" (due {t['due']})" if t["due"] else ""
            try:
                await self.push(task_label(t), f"Reminder{due}", tags="bell",
                                click=self._link(t["key"]), priority="high")  # fmt: skip
            except NotifyError as exc:
                log.warning("Reminder push failed: %s", exc)
            sent["reminders"].append(t["key"])
        s = self.tracker.settings()
        if s.get("digest_enabled") and s.get("ntfy_url"):
            at = s.get("digest_time") or "08:00"
            today = now.date().isoformat()
            if now.strftime("%H:%M") >= at and s.get("digest_sent") != today:
                self.tracker.db.set_setting("digest_sent", today)
                text = self.digest(now.date())
                if text:
                    try:
                        await self.push("Today's tasks", text, tags="date")
                        sent["digest"] = text
                    except NotifyError as exc:
                        log.warning("Digest push failed: %s", exc)
        review = getattr(self.tracker, "review", None)
        if review is not None and s.get("ntfy_url") and review.prefs()["remind"]:
            from app.review import week_of

            week = week_of(now.date())
            if review.is_due(now) and s.get("review_sent") != week:
                self.tracker.db.set_setting("review_sent", week)
                base = (s.get("app_url") or "").rstrip("/")
                line = review.summary_line() or "Inbox, overdue, the week ahead, Someday."
                try:
                    await self.push("Time for your weekly review", line, tags="spiral_notepad",
                                    click=f"{base}/review" if base else "")  # fmt: skip
                    sent["review"] = week
                except NotifyError as exc:
                    log.warning("Review reminder push failed: %s", exc)
        return sent

    def _mine(self, t: dict) -> bool:
        """The main user's (whose phone ntfy reaches): assigned to them, or unassigned in a
        project of theirs."""
        access = self.tracker.access
        owner = access.owner() if access else None
        if t["assignee"] in ("me", owner) and t["assignee"]:
            return True
        if t["assignee"]:
            return False
        if not access or owner is None:
            return True
        p = self.tracker.db.project(t["project_id"])
        return bool(p) and p.get("owner") in (None, owner)

    def digest(self, today: dt.date) -> str:
        """Overdue and due-today tasks for the user (or nobody), as short lines."""
        mine = [t for t in self.tracker.list_tasks(due="today", include_done=False, limit=200)
                if self._mine(t)]  # fmt: skip
        planner = getattr(self.tracker, "planner", None)
        blocks = planner.blocks(today.isoformat()) if planner is not None else []
        stuck = self.stuck()
        if not mine and not blocks and not stuck:
            return ""
        late = [t for t in mine if t["due"] < today.isoformat()]
        now = [t for t in mine if t["due"] == today.isoformat()]
        lines = []
        if late:
            lines.append(f"Overdue ({len(late)}):")
            lines += [f"• {task_label(t, ' ')} (due {t['due']})" for t in late[:15]]
        if now:
            lines.append(f"Due today ({len(now)}):")
            lines += [f"• {task_label(t, ' ')}" for t in now[:15]]
        if stuck:
            lines.append(f"Blocked {STALE_BLOCK_DAYS}+ days ({len(stuck)}):")
            lines += [f"• {task_label(t, ' ')} ({why})" for t, why in stuck[:15]]
        if blocks:
            lines.append(f"Planned ({len(blocks)}):")
            lines += [f"• {b['start']} {b['title']}" for b in blocks[:15]]
        return "\n".join(lines)

    def stuck(self) -> list[tuple[dict, str]]:
        """The user's tasks blocked for STALE_BLOCK_DAYS or more, longest first, each with what
        it's waiting on (the open blocking tasks and who has them, or the reason written)."""
        out = []
        for t in self.tracker.list_tasks(blocked=True, include_done=False, limit=500):
            days = blocked_days(t)
            if days is None or days < STALE_BLOCK_DAYS or not self._mine(t):
                continue
            waits = [f"{b['key']}" + (f" @{b['assignee']}" if b["assignee"] else "")
                     for b in blockers(self.tracker, t["id"])]  # fmt: skip
            why = ", ".join(x for x in (t.get("blocked_reason"), *waits) if x)
            out.append((t, f"{days} days" + (f", waiting on {why}" if why else "")))
        return sorted(out, key=lambda x: x[0].get("blocked_since") or 0)

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Checking reminders failed")
            await asyncio.sleep(60 - dt.datetime.now().second + 1)
