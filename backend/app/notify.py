"""Reminders and the daily digest.

A loop checks once a minute (``tick``): reminders whose time has come are sent to open pages
as a server-sent event (the page shows a toast and, if allowed, a browser notification) and,
kept in the person's inbox (Home's one inbox for the suite, AMY-261) and sent to their phone:
by the hub with their one setting for the suite when Tasks runs under it, else through their
own ntfy topic set here (AMY-55). Each person also picks their own daily digest and weekly
review reminder. The main user's settings are the install's older ones, so nothing changes
for them.
Times are the container's local time, so set TZ.
"""

import asyncio
import base64
import datetime as dt
import logging
import re
from collections.abc import Callable

import httpx
from amy_common.fetch import Allow, FetchError, safe_fetch
from amy_common.notify import Courier, Notices

from app.access import Actor, _actor, use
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


PREFS = "notify:{user}"
PREF_KEYS = ("ntfy_url", "ntfy_token", "digest_enabled", "digest_time")


class Notifier:
    def __init__(self, tracker: Tracker, http: Callable[[], httpx.AsyncClient],
                 allow: Allow | None = None):  # fmt: skip
        self.tracker = tracker
        self.http = http
        self.allow = allow or Allow()
        self.courier: Courier | None = None
        self.notices: Notices | None = None

    @property
    def managed(self) -> bool:
        """Whether the hub sends notifications with each person's one setting (AMY-261)."""
        return self.courier is not None and self.courier.managed

    def username(self, user: str) -> str | None:
        """The hub account a person here is, or None before accounts (the single user)."""
        name = self.main() if self._is_main(user) else user
        return None if name.lower() in ("me", "you") else name

    def can_push(self, user: str) -> bool:
        return (self.managed and self.username(user) is not None) or bool(
            self.prefs(user).get("ntfy_url")
        )

    def main(self) -> str:
        """The person the install's older (single-user) settings belong to."""
        access = self.tracker.access
        return (access.owner() if access else None) or "me"

    def _is_main(self, user: str) -> bool:
        return user.lower() in (self.main().lower(), "me", "you")

    def prefs(self, user: str) -> dict:
        """One person's notification settings: their ntfy topic, token and digest (AMY-55)."""
        if self._is_main(user):
            s = self.tracker.settings()
            return {k: s.get(k) for k in PREF_KEYS}
        raw = self.tracker.db.settings().get(PREFS.format(user=user.lower()))
        return {k: (raw or {}).get(k) for k in PREF_KEYS} if isinstance(raw, dict) else {}

    def save_prefs(self, user: str, body: dict) -> dict:
        from app.service import TrackerError

        clean = {k: v for k, v in body.items() if k in PREF_KEYS}
        url = clean.get("ntfy_url")
        if url and not str(url).lower().startswith(("http://", "https://")):
            raise TrackerError("The ntfy address starts with http:// or https://.")
        if clean.get("digest_time") and not re.fullmatch(r"\d{2}:\d{2}", str(clean["digest_time"])):
            raise TrackerError("The digest time is HH:MM.")
        if self._is_main(user):
            self.tracker.set_settings(clean)
        else:
            have = self.prefs(user)
            have.update({k: (v if v != "" else None) for k, v in clean.items()})
            self.tracker.db.set_setting(PREFS.format(user=user.lower()), have)
        return self.view(user)

    def view(self, user: str) -> dict:
        p = self.prefs(user)
        return {"ntfy_url": p.get("ntfy_url"), "ntfy_token_set": bool(p.get("ntfy_token")),
                "digest_enabled": bool(p.get("digest_enabled")),
                "digest_time": p.get("digest_time") or "08:00",
                "suite_notifications": self.managed}  # fmt: skip

    def people(self) -> list[str]:
        """Everyone with notification settings: the main user and anyone who set their own."""
        out = [self.main()]
        for k, v in self.tracker.db.settings().items():
            if (
                k.startswith("notify:")
                and isinstance(v, dict)
                and (v.get("ntfy_url") or (self.managed and v.get("digest_enabled")))
            ):
                name = k.split(":", 1)[1]
                if not any(name == x.lower() for x in out):
                    out.append(name)
        return out

    async def push(self, title: str, message: str, *, tags: str = "", click: str = "",
                   priority: str = "default", to: str | None = None, kind: str = "tasks",
                   link: str = "", own: bool = False) -> bool:  # fmt: skip
        """Send to someone's phone (the main user's by default). Under the hub, the hub sends
        it with the person's one setting (their own topic here comes along the first time, so
        it moves over); else to the ntfy topic they set here. ``own`` tries only that.
        Returns whether it was sent."""
        user = to or self.main()
        s = self.prefs(user)
        name = self.username(user)
        if not own and self.managed and name is not None:
            legacy = {"ntfy_url": s["ntfy_url"], "ntfy_token": s.get("ntfy_token") or ""} \
                if s.get("ntfy_url") else None  # fmt: skip
            notice = {"kind": kind, "title": title, "body": message, "link": link,
                      "importance": "high" if priority == "high" else "normal"}  # fmt: skip
            answer = await self.courier.deliver(name, notice, legacy)
            if answer is not None and answer.get("handled"):
                return bool(answer.get("sent"))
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
            resp = await safe_fetch(url, http=self.http(), allow=self.allow, method="POST",
                                    content=message.encode(), headers=headers, timeout=15,
                                    who="Tasks", max_bytes=64 << 10)  # fmt: skip
        except FetchError as exc:
            raise NotifyError(f"Couldn't reach ntfy at {url}: {exc}") from exc
        if not resp.ok:
            raise NotifyError(f"ntfy answered {resp.status}: {resp.text[:200]}")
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
            who = t.get("remind_for") or self.recipient(t)
            if who is None:
                sent["reminders"].append(t["key"])
                continue
            due = f" (due {t['due']})" if t["due"] else ""
            text = t.get("remind_note") or f"Reminder{due}"
            if self.notices is not None:
                stamp = now.strftime("%Y-%m-%dT%H:%M")
                self.notices.record(who, "reminder", task_label(t), text,
                                    link=f"/browse/{t['key']}", importance="high",
                                    group=t["key"], source=f"rem:{t['id']}:{stamp}")  # fmt: skip
            try:
                await self.push(task_label(t), text, tags="bell", click=self._link(t["key"]),
                                priority="high", to=who, kind="reminder",
                                link=f"/browse/{t['key']}")  # fmt: skip
            except NotifyError as exc:
                log.warning("Reminder push failed: %s", exc)
            sent["reminders"].append(t["key"])
        s = self.tracker.settings()
        for user in self.people():
            p = self.prefs(user)
            if not self.can_push(user):
                continue
            await self._digest_for(user, p, now, sent)
            await self._review_for(user, s, now, sent)
        return sent

    def _flag(self, user: str, what: str) -> str:
        return what if self._is_main(user) else f"{what}:{user.lower()}"

    async def _digest_for(self, user: str, p: dict, now: dt.datetime, sent: dict) -> None:
        if not p.get("digest_enabled"):
            return
        at = p.get("digest_time") or "08:00"
        today = now.date().isoformat()
        flag = self._flag(user, "digest_sent")
        if now.strftime("%H:%M") < at or self.tracker.db.settings().get(flag) == today:
            return
        self.tracker.db.set_setting(flag, today)
        token = None if self._is_main(user) else use(Actor(user, "member"))
        try:
            text = self.digest(now.date(), user)
        finally:
            if token is not None:
                _actor.reset(token)
        if not text:
            return
        try:
            await self.push("Today's tasks", text, tags="date", to=user, kind="digest", link="/")
            sent.setdefault("digests", {})[user] = text
            if self._is_main(user):
                sent["digest"] = text
        except NotifyError as exc:
            log.warning("Digest push failed: %s", exc)

    async def _review_for(self, user: str, s: dict, now: dt.datetime, sent: dict) -> None:
        review = getattr(self.tracker, "review", None)
        if review is None:
            return
        from app.review import week_of

        token = use(Actor(self.main() if self._is_main(user) else user, "member"))
        try:
            if not review.prefs()["remind"] or not review.is_due(now):
                return
            week = week_of(now.date())
            flag = self._flag(user, "review_sent")
            if self.tracker.db.settings().get(flag) == week:
                return
            self.tracker.db.set_setting(flag, week)
            base = (s.get("app_url") or "").rstrip("/")
            line = review.summary_line() or "Inbox, overdue, the week ahead, Someday."
        finally:
            _actor.reset(token)
        try:
            await self.push("Time for your weekly review", line, tags="spiral_notepad",
                            click=f"{base}/review" if base else "", to=user, kind="review",
                            link="/review")  # fmt: skip
            sent.setdefault("reviews", {})[user] = week
            if self._is_main(user):
                sent["review"] = week
        except NotifyError as exc:
            log.warning("Review reminder push failed: %s", exc)

    def recipient(self, t: dict) -> str | None:
        """Whose phone a task's reminder goes to: its assignee if that's a person, or for an
        unassigned task the project's owner (the main user before accounts). None for Amy or
        a name that isn't a person here."""
        access = self.tracker.access
        a = t.get("assignee") or ""
        if a:
            if a == "me":
                return self.main()
            return a if access is None or access.is_person(a) else None
        p = self.tracker.db.project(t["project_id"])
        return (p or {}).get("owner") or self.main()

    def _mine(self, t: dict, user: str | None = None) -> bool:
        """For this person (the main user by default): assigned to them, or unassigned in a
        project of theirs."""
        who = self.recipient(t)
        return who is not None and who.lower() == (user or self.main()).lower()

    def digest(self, today: dt.date, user: str | None = None) -> str:
        """Overdue and due-today tasks for this person, as short lines."""
        mine = [t for t in self.tracker.list_tasks(due="today", include_done=False, limit=200)
                if self._mine(t, user)]  # fmt: skip
        planner = getattr(self.tracker, "planner", None)
        blocks = planner.blocks(today.isoformat()) if planner is not None else []
        stuck = self.stuck(user)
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

    def stuck(self, user: str | None = None) -> list[tuple[dict, str]]:
        """The user's tasks blocked for STALE_BLOCK_DAYS or more, longest first, each with what
        it's waiting on (the open blocking tasks and who has them, or the reason written)."""
        out = []
        for t in self.tracker.list_tasks(blocked=True, include_done=False, limit=500):
            days = blocked_days(t)
            if days is None or days < STALE_BLOCK_DAYS or not self._mine(t, user):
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
