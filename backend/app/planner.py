"""Plan the day in time blocks, and calendar feeds (AMY-104).

**Time blocks** are per person: a task (or a plain title) placed on a day from a start time for
some minutes. Putting a task on a day also plans it for that day in Today. A block for a task
lasts its estimate when the person counts estimates in hours, otherwise 30 minutes.

**Events** come from *sources* behind one small interface (``EventSource``). When the Calendar
app is installed it is the source (AMY-214): each person's own calendars, the ones shared with
them, their subscriptions and the invitations they accepted, read as that person with Calendar's
key and ``X-Amy-As``. Calendar shows Tasks too; those items are left out here, since the planner
has them already. Events marked free (not busy) are shown but leave the time open.

Before Calendar, people subscribed to ICS calendars here. With Calendar linked, those move
there (AMY-216): **Move to Calendar** subscribes to each in Calendar as that person and marks
the old one moved, so it's no longer read here; the old one stays until the person deletes it,
and **Move back** undoes a move. New subscriptions are made in Calendar.

Fetching an ICS URL is guarded: http(s) only, ``webcal://`` read as https, at most 2 MB and
10 seconds, at most 3 redirects, and every host must resolve to public addresses unless
an admin allows it (``AMY_CALENDAR_ALLOW_HOSTS``), so a URL can't be used to reach into the
server's network. Calendars are cached and refreshed when older than 15 minutes.

**The feed** is the other direction: a private, revocable ICS URL with the person's dated tasks
(all-day, on their due day) and their time blocks, for a phone or desktop calendar.

**Suggest a plan** fills the free time of a day (working hours, minus events and existing
blocks) with Today's tasks in order: overdue first, then Today in the person's own order. It
is only a suggestion until the person accepts it.
"""

import asyncio
import datetime as dt
import ipaddress
import secrets
import socket
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Protocol
from urllib.parse import urljoin, urlsplit

import httpx
import icalendar
import recurring_ical_events

from app.access import current
from app.db import Database, new_id
from app.service import Tracker, TrackerError
from app.smart import _status_cat

SCHEMA = """
CREATE TABLE IF NOT EXISTS time_blocks (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL COLLATE NOCASE,
    day TEXT NOT NULL,
    start INTEGER NOT NULL,
    minutes INTEGER NOT NULL,
    task_id TEXT REFERENCES tasks(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS time_blocks_by_day ON time_blocks(username, day);
CREATE TABLE IF NOT EXISTS calendar_sources (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL COLLATE NOCASE,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT '',
    body TEXT,
    fetched_at REAL,
    error TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS calendar_feeds (
    username TEXT PRIMARY KEY COLLATE NOCASE,
    token TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
"""

MAX_BYTES = 2 << 20
FETCH_SECONDS = 10
MAX_REDIRECTS = 3
FRESH_SECONDS = 15 * 60
MAX_SOURCES = 10
CALENDAR_SECONDS = 8
CALENDAR_FRESH = 20
STEP = 15
DEFAULT_MINUTES = 30
CALENDAR_SHOW = ("assigned", "watching", "projects")
PREFS = "planner:{user}"
DEFAULT_PREFS = {"work_start": 9 * 60, "work_end": 17 * 60, "estimate_hours": False}
COLORS = ("", "magenta", "cyan", "violet", "amber", "green", "red")


class CalendarError(TrackerError):
    pass


@dataclass
class Event:
    """One calendar event in local time, from any source."""

    uid: str
    title: str
    start: str
    end: str
    all_day: bool
    location: str
    source: str
    source_name: str
    color: str
    busy: bool = True


class EventSource(Protocol):
    """Where events come from: ICS subscriptions today, a Calendar app later."""

    async def events(self, username: str, first: dt.date, last: dt.date) -> list[Event]: ...


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _minutes(value) -> int:
    """A time of day as minutes since midnight, from 570 or "09:30"."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        m = int(value)
    else:
        text = str(value or "").strip()
        try:
            h, _, mm = text.partition(":")
            m = int(h) * 60 + int(mm or 0)
        except ValueError as exc:
            raise TrackerError(f"A time is HH:MM, not {text!r}.") from exc
    if not 0 <= m < 24 * 60:
        raise TrackerError("A time is between 00:00 and 23:59.")
    return m


def _day(value) -> str:
    text = str(value or "").strip() or dt.date.today().isoformat()
    if text == "today":
        return dt.date.today().isoformat()
    if text == "tomorrow":
        return (dt.date.today() + dt.timedelta(days=1)).isoformat()
    try:
        return dt.date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise TrackerError(f"A day is YYYY-MM-DD, today or tomorrow, not {text!r}.") from exc


def _allowed(host: str, allow: set[str]) -> bool:
    host = host.lower().rstrip(".")
    return any(host == a or host.endswith("." + a) for a in allow)


async def _public_only(host: str, port: int) -> None:
    """Refuse a host that resolves to anything but public internet addresses."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise CalendarError(f"Couldn't find {host}.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise CalendarError(
                f"{host} is inside your network, so Tasks won't fetch it. An admin can allow "
                "it with AMY_CALENDAR_ALLOW_HOSTS."
            )


async def safe_fetch(http: httpx.AsyncClient, url: str, allow: set[str]) -> str:
    """An ICS calendar's text, fetched with the guards described above."""
    url = url.strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://") :]
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise CalendarError("A calendar URL starts with https://, http:// or webcal://.")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if not _allowed(parts.hostname, allow):
            await _public_only(parts.hostname, port)
        try:
            async with http.stream("GET", url, follow_redirects=False, timeout=FETCH_SECONDS,
                                   headers={"Accept": "text/calendar"}) as resp:  # fmt: skip
                if resp.status_code in (301, 302, 303, 307, 308) and "location" in resp.headers:
                    url = urljoin(url, resp.headers["location"])
                    continue
                if resp.status_code >= 400:
                    raise CalendarError(f"The calendar answered {resp.status_code}.")
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise CalendarError("The calendar is bigger than 2 MB.")
                return body.decode("utf-8", errors="replace")
        except httpx.HTTPError as exc:
            raise CalendarError(f"Couldn't fetch the calendar: {exc.__class__.__name__}.") from exc
    raise CalendarError("The calendar URL redirects too many times.")


def _local(value) -> dt.datetime:
    if isinstance(value, dt.datetime):
        return value.astimezone().replace(tzinfo=None) if value.tzinfo else value
    return dt.datetime.combine(value, dt.time())


def parse_events(text: str, first: dt.date, last: dt.date, source: dict) -> list[Event]:
    """The events of an ICS calendar between two days (inclusive), repeats expanded."""
    try:
        cal = icalendar.Calendar.from_ical(text)
        found = recurring_ical_events.of(cal).between(first, last + dt.timedelta(days=1))
    except Exception as exc:  # noqa: BLE001
        raise CalendarError("That isn't a calendar Tasks can read (ICS).") from exc
    out = []
    for ev in found:
        start = ev.get("DTSTART")
        if start is None:
            continue
        s = start.dt
        all_day = not isinstance(s, dt.datetime)
        end_prop = ev.get("DTEND")
        if end_prop is not None:
            e = end_prop.dt
        elif ev.get("DURATION") is not None:
            e = s + ev.get("DURATION").dt
        else:
            e = s + (dt.timedelta(days=1) if all_day else dt.timedelta(0))
        out.append(Event(
            uid=str(ev.get("UID") or ""), title=str(ev.get("SUMMARY") or "Busy")[:300],
            start=_local(s).isoformat(timespec="minutes"),
            end=_local(e).isoformat(timespec="minutes"), all_day=all_day,
            location=str(ev.get("LOCATION") or "")[:300], source=source["id"],
            source_name=source["name"], color=source.get("color") or "",
            busy=str(ev.get("TRANSP") or "").upper() != "TRANSPARENT",
        ))  # fmt: skip
    out.sort(key=lambda x: (not x.all_day, x.start))
    return out


class Store:
    """The few writes this module needs, on the app's database."""

    def __init__(self, db: Database):
        self.db = db

    def run(self, sql: str, params: tuple | list = ()) -> None:
        with self.db.connect() as conn:
            conn.execute(sql, params)

    def insert(self, table: str, row: dict) -> None:
        cols = ", ".join(row)
        marks = ", ".join("?" * len(row))
        self.run(f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(row.values()))  # noqa: S608

    def update(self, table: str, rid: str, fields: dict) -> None:
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self.run(f"UPDATE {table} SET {sets} WHERE id = ?", [*fields.values(), rid])  # noqa: S608

    def rows(self, sql: str, params: tuple | list = ()) -> list[dict]:
        return self.db.rows(sql, params)

    def one(self, sql: str, params: tuple | list = ()) -> dict | None:
        return self.db.one(sql, params)

    def task(self, ref: str) -> dict | None:
        return self.db.task(ref)

    def connect(self):
        return self.db.connect()


class IcsSources:
    """Each person's subscribed ICS calendars, as an EventSource."""

    def __init__(self, db: Database, http: Callable[[], httpx.AsyncClient], allow: set[str]):
        self.db = Store(db)
        self.http = http
        self.allow = allow

    def mine(self, username: str) -> list[dict]:
        return self.db.rows(
            "SELECT id, name, url, color, fetched_at, error, moved_at, moved_to "
            "FROM calendar_sources WHERE username = ? ORDER BY created_at",
            (username,),
        )

    async def refresh(self, source: dict) -> dict:
        try:
            body = await safe_fetch(self.http(), source["url"], self.allow)
            parse_events(body, dt.date.today(), dt.date.today(), source)
            fields = {"body": body, "fetched_at": time.time(), "error": None}
        except CalendarError as exc:
            fields = {"fetched_at": time.time(), "error": str(exc)}
        self.db.run(
            "UPDATE calendar_sources SET body = COALESCE(?, body), fetched_at = ?, error = ? "
            "WHERE id = ?",
            (fields.get("body"), fields["fetched_at"], fields["error"], source["id"]),
        )
        return {**source, **{k: v for k, v in fields.items() if k != "body"}}

    async def events(self, username: str, first: dt.date, last: dt.date) -> list[Event]:
        out: list[Event] = []
        mine = "SELECT * FROM calendar_sources WHERE username = ? AND moved_at IS NULL"
        rows = self.db.rows(mine, (username,))
        stale = [r for r in rows if (r["fetched_at"] or 0) < time.time() - FRESH_SECONDS]
        if stale:
            await asyncio.gather(*(self.refresh(r) for r in stale))
            rows = self.db.rows(mine, (username,))
        for r in rows:
            if r["body"]:
                try:
                    out += parse_events(r["body"], first, last, r)
                except CalendarError:
                    continue
        return out


class CalendarApp:
    """The Calendar app as an EventSource, read live as each person (cached briefly)."""

    def __init__(self, url: str, key: str, http: Callable[[], httpx.AsyncClient],
                 owner: Callable[[], str | None]):  # fmt: skip
        self.url = url.rstrip("/")
        self.key = key
        self.http = http
        self.owner = owner
        self.errors: dict[str, str] = {}
        self._cache: dict[tuple, tuple[float, list[Event]]] = {}

    def headers(self, username: str) -> dict:
        h = {"Authorization": f"Bearer {self.key}"}
        owner = self.owner()
        if username and username != "me" and not (owner and owner.lower() == username.lower()):
            h["X-Amy-As"] = username
        return h

    async def call(self, method: str, path: str, username: str, body: dict | None = None,
                   params: dict | None = None) -> httpx.Response:  # fmt: skip
        try:
            return await self.http().request(
                method, f"{self.url}{path}", json=body, params=params,
                headers=self.headers(username), timeout=CALENDAR_SECONDS,
            )  # fmt: skip
        except httpx.HTTPError as exc:
            raise CalendarError("Couldn't reach Calendar just now.") from exc

    async def events(self, username: str, first: dt.date, last: dt.date) -> list[Event]:
        key = (username.lower(), first, last)
        hit = self._cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
        try:
            resp = await self.call("GET", "/api/events", username, params={
                "from": (first - dt.timedelta(days=1)).isoformat(),
                "to": (last + dt.timedelta(days=1)).isoformat(), "tz": "UTC",
            })  # fmt: skip
            if resp.status_code != 200:
                raise CalendarError(f"Calendar answered {resp.status_code}.")
            out = calendar_events(resp.json(), first, last)
        except (CalendarError, ValueError) as exc:
            self.errors[username.lower()] = str(exc) or "Calendar sent something unexpected."
            return []
        self.errors.pop(username.lower(), None)
        if len(self._cache) > 200:
            self._cache.clear()
        self._cache[key] = (time.time() + CALENDAR_FRESH, out)
        return out

    def forget(self, username: str) -> None:
        self._cache = {k: v for k, v in self._cache.items() if k[0] != username.lower()}


def calendar_events(items: list, first: dt.date, last: dt.date) -> list[Event]:
    """Calendar's occurrences as planner events in local time, within ``[first, last]``:
    without Calendar's own Tasks items and invitations the person declined."""
    out = []
    for i in items:
        if not isinstance(i, dict) or i.get("tasks") or i.get("my_status") == "declined":
            continue
        if i.get("all_day"):
            s = dt.datetime.combine(dt.date.fromisoformat(i["start"][:10]), dt.time())
            e = dt.datetime.combine(dt.date.fromisoformat(i["end"][:10]), dt.time())
        else:
            s = _local(dt.datetime.fromisoformat(i["start"].replace("Z", "+00:00")))
            e = _local(dt.datetime.fromisoformat(i["end"].replace("Z", "+00:00")))
        if e.date() < first or s.date() > last or (e.date() == first and e.time() == dt.time()
                                                    and e > s and i.get("all_day")):  # fmt: skip
            continue
        color = i.get("color") or ""
        out.append(Event(
            uid=str(i.get("id") or ""), title=str(i.get("title") or "Busy")[:300],
            start=s.isoformat(timespec="minutes"), end=e.isoformat(timespec="minutes"),
            all_day=bool(i.get("all_day")), location=str(i.get("location") or "")[:300],
            source="calendar", source_name=str(i.get("calendar") or "Calendar")[:80],
            color=color if color in COLORS else "", busy=bool(i.get("busy", True)),
        ))  # fmt: skip
    out.sort(key=lambda x: (not x.all_day, x.start))
    return out


class Planner:
    def __init__(self, db: Database, tracker: Tracker, http: Callable[[], httpx.AsyncClient],
                 allow: set[str] | None = None,
                 calendar: tuple[str, str] | None = None):  # fmt: skip
        self.db = Store(db)
        self.t = tracker
        self.ics = IcsSources(db, http, {a.lower() for a in (allow or set())})
        self.calendar: CalendarApp | None = None
        if calendar and calendar[0] and calendar[1]:

            def owner() -> str | None:
                return tracker.access.owner() if tracker.access else None

            self.calendar = CalendarApp(calendar[0], calendar[1], http, owner)
        self.sources: list[EventSource] = [self.ics] + ([self.calendar] if self.calendar else [])
        with db.connect() as conn:
            conn.executescript(SCHEMA)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(calendar_sources)")}
            for col in ("moved_at REAL", "moved_to TEXT"):
                if col.split()[0] not in cols:
                    conn.execute(f"ALTER TABLE calendar_sources ADD COLUMN {col}")

    def prefs(self) -> dict:
        raw = self.t.db.settings().get(PREFS.format(user=self.t.me().lower()))
        return DEFAULT_PREFS | (raw if isinstance(raw, dict) else {})

    def save_prefs(self, body: dict) -> dict:
        p = self.prefs()
        if "work_start" in body:
            p["work_start"] = _minutes(body["work_start"])
        if "work_end" in body:
            p["work_end"] = _minutes(body["work_end"])
        if p["work_end"] <= p["work_start"]:
            raise TrackerError("Working hours end after they start.")
        if "estimate_hours" in body:
            p["estimate_hours"] = bool(body["estimate_hours"])
        self.t.db.set_setting(PREFS.format(user=self.t.me().lower()), p)
        return self.prefs_view(p)

    @staticmethod
    def prefs_view(p: dict) -> dict:
        return {**p, "work_start": _hhmm(p["work_start"]), "work_end": _hhmm(p["work_end"])}

    def _length(self, t: dict | None) -> int:
        if t and t.get("estimate") and self.prefs()["estimate_hours"]:
            return max(STEP, min(12 * 60, round(float(t["estimate"]) * 60 / STEP) * STEP))
        return DEFAULT_MINUTES

    def _block_view(self, b: dict, tasks: dict[str, dict]) -> dict:
        t = tasks.get(b["task_id"]) if b["task_id"] else None
        if b["task_id"] and t is None:
            t = self.t.task(b["task_id"]) if self.db.task(b["task_id"]) else None
        return {
            "id": b["id"], "day": b["day"], "start": _hhmm(b["start"]), "minutes": b["minutes"],
            "end": _hhmm(min(b["start"] + b["minutes"], 24 * 60 - 1)),
            "title": t["title"] if t else b["title"], "task": t["key"] if t else None,
            "done": bool(t and t.get("done_at")), "project": t.get("project_name") if t else None,
        }  # fmt: skip

    def blocks(self, first: str, last: str | None = None,
               username: str | None = None) -> list[dict]:  # fmt: skip
        rows = self.db.rows(
            "SELECT * FROM time_blocks WHERE username = ? AND day BETWEEN ? AND ? "
            "ORDER BY day, start",
            (username or self.t.me(), first, last or first),
        )
        visible = []
        for b in rows:
            if b["task_id"]:
                try:
                    self.t.task(b["task_id"])
                except TrackerError:
                    continue
            visible.append(b)
        return [self._block_view(b, {}) for b in visible]

    async def events(self, first: dt.date, last: dt.date,
                     username: str | None = None) -> list[dict]:  # fmt: skip
        who = username or self.t.me()
        got = await asyncio.gather(*(s.events(who, first, last) for s in self.sources))
        return [asdict(e) for part in got for e in part]

    async def day(self, day: str | None = None) -> dict:
        d = _day(day)
        date = dt.date.fromisoformat(d)
        blocks = self.blocks(d)
        placed = {b["task"] for b in blocks if b["task"]}
        open_ = [self._task_line(t) for t in self.tasks_for(d) if t["key"] not in placed]
        events = await self.events(date, date)
        return {
            "day": d, "blocks": blocks, "events": events,
            "unscheduled": open_, "prefs": self.prefs_view(self.prefs()),
            "calendars": [self._source_view(s) for s in self.ics.mine(self.t.me())],
            "calendar_app": self.calendar_app(),
        }  # fmt: skip

    def calendar_app(self) -> dict:
        """Whether the Calendar app feeds the planner, and why not right now if it can't."""
        if self.calendar is None:
            return {"linked": False, "error": None}
        return {"linked": True, "error": self.calendar.errors.get(self.t.me().lower())}

    def tasks_for(self, d: str) -> list[dict]:
        """The open tasks a day's plan is for: Today's for today (overdue first, then the
        person's own order), and for a later day what's due, starting or planned then."""
        today = dt.date.today().isoformat()
        if d < today:
            return []
        if d == today:
            groups = self.t.smart.view("today")["groups"]
            return [t for g in groups if g["id"] != "blocked" for t in g["tasks"]]
        smart = self.t.smart
        ctx = smart._ctx()
        found = [t for t in smart._pool(ctx) if smart._yours(t, ctx, "me") and not t.get("someday")
                 and (t.get("due") == d or t.get("start") == d
                      or (t.get("plan") or {}).get("day") == d)]  # fmt: skip
        rank = {p: i for i, p in enumerate(("urgent", "high", "medium", "low", "none"))}
        order = ctx.order
        found.sort(
            key=lambda t: (order.get(t["id"]) is None, order.get(t["id"]) or 0,
                           rank.get(t.get("priority"), 9), t.get("created_at") or 0)
        )  # fmt: skip
        return found

    def _task_line(self, t: dict) -> dict:
        return {"key": t["key"], "title": t["title"], "minutes": self._length(t),
                "due": t.get("due"), "project": t.get("project_name")}  # fmt: skip

    def add_block(self, body: dict) -> dict:
        d = _day(body.get("day"))
        task = None
        if body.get("task"):
            task = self.t.task(str(body["task"]))
        title = str(body.get("title") or "").strip()[:300]
        if task is None and not title:
            raise TrackerError("A block is for a task, or has a title.")
        start = _minutes(body.get("start", self.prefs()["work_start"]))
        minutes = self._clamp(body.get("minutes") or self._length(task), start)
        row = {"id": new_id(), "username": self.t.me(), "day": d, "start": start,
               "minutes": minutes, "task_id": task["id"] if task else None,
               "title": "" if task else title, "created_at": time.time()}  # fmt: skip
        self.db.insert("time_blocks", row)
        if task and not task.get("done_at"):
            self._plan(task, d)
        return self._block_view(row, {})

    def _plan(self, task: dict, day: str) -> None:
        if day < dt.date.today().isoformat():
            return
        if task.get("due") and task["due"] < dt.date.today().isoformat():
            return
        try:
            self.t.smart.plan(task["key"], day)
        except TrackerError:
            return

    @staticmethod
    def _clamp(minutes, start: int) -> int:
        try:
            m = int(minutes)
        except (TypeError, ValueError) as exc:
            raise TrackerError("minutes is a number.") from exc
        m = max(STEP, min(m, 12 * 60))
        return min(m, 24 * 60 - start)

    def _own(self, bid: str) -> dict:
        b = self.db.one("SELECT * FROM time_blocks WHERE id = ? AND username = ?",
                        (bid, self.t.me()))  # fmt: skip
        if b is None:
            raise TrackerError("No such block.")
        return b

    def update_block(self, bid: str, body: dict) -> dict:
        b = self._own(bid)
        fields = {}
        if "day" in body:
            fields["day"] = _day(body["day"])
        start = _minutes(body["start"]) if "start" in body else b["start"]
        fields["start"] = start
        fields["minutes"] = self._clamp(body.get("minutes", b["minutes"]), start)
        if "title" in body and not b["task_id"]:
            title = str(body["title"]).strip()[:300]
            if not title:
                raise TrackerError("A block without a task needs a title.")
            fields["title"] = title
        self.db.update("time_blocks", bid, fields)
        row = {**b, **fields}
        if row["task_id"] and "day" in fields:
            task = self.t.task(row["task_id"])
            self._plan(task, row["day"])
        return self._block_view(row, {})

    def delete_block(self, bid: str) -> None:
        self._own(bid)
        self.db.run("DELETE FROM time_blocks WHERE id = ?", (bid,))

    async def suggest(self, day: str | None = None) -> dict:
        """Today's tasks fitted into the day's free time, in order. Nothing is saved."""
        plan = await self.day(day)
        prefs = self.prefs()
        busy = [(_minutes(b["start"]), _minutes(b["start"]) + b["minutes"]) for b in plan["blocks"]]
        for e in plan["events"]:
            if e["all_day"] or not e.get("busy", True):
                continue
            s, en = dt.datetime.fromisoformat(e["start"]), dt.datetime.fromisoformat(e["end"])
            if s.date().isoformat() <= plan["day"] <= en.date().isoformat():
                a = s.hour * 60 + s.minute if s.date().isoformat() == plan["day"] else 0
                z = en.hour * 60 + en.minute if en.date().isoformat() == plan["day"] else 24 * 60
                busy.append((a, z))
        now = dt.datetime.now()
        cursor = prefs["work_start"]
        if plan["day"] == now.date().isoformat():
            cursor = max(cursor, -(-(now.hour * 60 + now.minute) // STEP) * STEP)
        out, left = [], []
        for t in plan["unscheduled"]:
            start = self._free(cursor, t["minutes"], busy, prefs["work_end"])
            if start is None:
                left.append(t)
                continue
            out.append({"task": t["key"], "title": t["title"], "start": _hhmm(start),
                        "minutes": t["minutes"]})  # fmt: skip
            busy.append((start, start + t["minutes"]))
            cursor = start + t["minutes"]
        return {"day": plan["day"], "blocks": out, "left_over": left}

    @staticmethod
    def _free(cursor: int, length: int, busy: list[tuple[int, int]], end: int) -> int | None:
        start = cursor
        while start + length <= end:
            clash = [z for a, z in busy if a < start + length and start < z]
            if not clash:
                return start
            start = -(-max(clash) // STEP) * STEP
        return None

    def accept(self, day: str | None, blocks: list[dict]) -> list[dict]:
        d = _day(day)
        return [self.add_block({**b, "day": d}) for b in blocks[:40]]

    @staticmethod
    def _source_view(s: dict) -> dict:
        return {"id": s["id"], "name": s["name"], "color": s["color"],
                "fetched_at": s["fetched_at"], "error": s["error"],
                "moved": bool(s.get("moved_at"))}  # fmt: skip

    async def add_calendar(self, body: dict) -> dict:
        if self.calendar is not None:
            raise TrackerError(
                "Subscribe to calendars in the Calendar app now: the day planner reads them "
                "from there."
            )
        url = str(body.get("url") or "").strip()
        if not url:
            raise TrackerError("Paste the calendar's ICS address.")
        if len(self.ics.mine(self.t.me())) >= MAX_SOURCES:
            raise TrackerError(f"At most {MAX_SOURCES} calendars.")
        color = str(body.get("color") or "")
        if color not in COLORS:
            raise TrackerError(f"color is one of: {', '.join(c for c in COLORS if c)}.")
        name = str(body.get("name") or "").strip()[:80] or urlsplit(url).hostname or "Calendar"
        body_text = await safe_fetch(self.ics.http(), url, self.ics.allow)
        cal_name = _calendar_name(body_text)
        row = {"id": new_id(), "username": self.t.me(), "name": body.get("name") and name
               or cal_name or name, "url": url, "color": color, "body": body_text,
               "fetched_at": time.time(), "error": None, "created_at": time.time()}  # fmt: skip
        parse_events(body_text, dt.date.today(), dt.date.today(), row)
        self.db.insert("calendar_sources", row)
        return self._source_view(row)

    def _calendar(self, cid: str) -> dict:
        s = self.db.one("SELECT * FROM calendar_sources WHERE id = ? AND username = ?",
                        (cid, self.t.me()))  # fmt: skip
        if s is None:
            raise TrackerError("No such calendar.")
        return s

    async def refresh_calendar(self, cid: str) -> dict:
        return self._source_view(await self.ics.refresh(self._calendar(cid)))

    def update_calendar(self, cid: str, body: dict) -> dict:
        s = self._calendar(cid)
        fields = {}
        if "name" in body:
            fields["name"] = str(body["name"]).strip()[:80] or s["name"]
        if "color" in body:
            if body["color"] not in COLORS:
                raise TrackerError(f"color is one of: {', '.join(c for c in COLORS if c)}.")
            fields["color"] = body["color"]
        if fields:
            self.db.update("calendar_sources", cid, fields)
        return self._source_view({**s, **fields})

    def delete_calendar(self, cid: str) -> None:
        self._calendar(cid)
        self.db.run("DELETE FROM calendar_sources WHERE id = ?", (cid,))

    async def move_calendars(self) -> dict:
        """Subscribe to each of my calendars in the Calendar app, as me, and stop reading them
        here. One that Calendar refuses stays here, with Calendar's reason."""
        if self.calendar is None:
            raise TrackerError("Install Calendar first: then your calendars can move there.")
        me = self.t.me()
        moved, failed = [], []
        for s in self.db.rows(
            "SELECT * FROM calendar_sources WHERE username = ? AND moved_at IS NULL "
            "ORDER BY created_at", (me,),
        ):  # fmt: skip
            body = {"url": s["url"], "name": s["name"], "color": s["color"] or "violet"}
            try:
                resp = await self.calendar.call("POST", "/api/calendars/subscribe", me, body)
            except CalendarError as exc:
                failed.append({"id": s["id"], "name": s["name"], "error": str(exc)})
                continue
            if resp.status_code != 201:
                failed.append({"id": s["id"], "name": s["name"], "error": _reason(resp)})
                continue
            self.db.run(
                "UPDATE calendar_sources SET moved_at = ?, moved_to = ? WHERE id = ?",
                (time.time(), str(resp.json().get("id") or ""), s["id"]),
            )
            moved.append({"id": s["id"], "name": s["name"]})
        self.calendar.forget(me)
        return {"moved": moved, "failed": failed}

    async def move_back(self, cid: str) -> dict:
        """Undo a move: read this calendar here again and remove it from Calendar."""
        s = self._calendar(cid)
        if not s.get("moved_at"):
            raise TrackerError("That calendar hasn't moved to Calendar.")
        if self.calendar is not None and s.get("moved_to"):
            resp = await self.calendar.call(
                "DELETE", f"/api/calendars/{s['moved_to']}", self.t.me()
            )
            if resp.status_code not in (204, 404):
                raise TrackerError(f"Calendar couldn't remove it: {_reason(resp)}")
            self.calendar.forget(self.t.me())
        self.db.run(
            "UPDATE calendar_sources SET moved_at = NULL, moved_to = NULL, fetched_at = NULL "
            "WHERE id = ?", (cid,),
        )  # fmt: skip
        return self._source_view({**s, "moved_at": None, "moved_to": None})

    def feed(self) -> dict:
        row = self.db.one("SELECT token FROM calendar_feeds WHERE username = ?", (self.t.me(),))
        return self._feed_view(row["token"] if row else None)

    def _feed_view(self, token: str | None) -> dict:
        if not token:
            return {"on": False, "path": None, "url": None}
        path = f"/api/public/calendar/{token}.ics"
        base = (self.t.settings().get("app_url") or "").rstrip("/")
        return {"on": True, "path": path, "url": f"{base}{path}" if base else None}

    def new_feed(self) -> dict:
        """Turn the feed on with a new private address (any old address stops working)."""
        token = secrets.token_urlsafe(24)
        self.db.run(
            "INSERT INTO calendar_feeds VALUES (?, ?, ?) ON CONFLICT(username) DO UPDATE SET "
            "token = excluded.token, created_at = excluded.created_at",
            (self.t.me(), token, time.time()),
        )
        return self._feed_view(token)

    def stop_feed(self) -> None:
        self.db.run("DELETE FROM calendar_feeds WHERE username = ?", (self.t.me(),))

    def feed_owner(self, token: str) -> str | None:
        token = token.removesuffix(".ics")
        if not token or len(token) > 100:
            return None
        row = self.db.one("SELECT username FROM calendar_feeds WHERE token = ?", (token,))
        return row["username"] if row else None

    def feed_ics(self, username: str) -> str:
        """The person's dated tasks and time blocks as an ICS calendar (run as that person)."""
        today = dt.date.today()
        cal = icalendar.Calendar()
        cal.add("prodid", "-//Amy-WorkspAIce//Tasks//EN")
        cal.add("version", "2.0")
        cal.add("x-wr-calname", "Tasks")
        base = (self.t.settings().get("app_url") or "").rstrip("/")
        stamp = dt.datetime.now(dt.UTC)
        first, last = (
            (today - dt.timedelta(days=30)).isoformat(),
            (today + dt.timedelta(days=180)).isoformat(),
        )
        for t in self.calendar_items(first, last)["items"]:
            if t["done"] or t["starts_only"] or not first <= t["end"] <= last:
                continue
            ev = icalendar.Event()
            ev.add("uid", f"task-{t['id']}@amy-tasks")
            ev.add("summary", t["title"])
            day = dt.date.fromisoformat(t["end"])
            ev.add("dtstart", day)
            ev.add("dtend", day + dt.timedelta(days=1))
            ev.add("dtstamp", stamp)
            if base:
                ev.add("url", f"{base}/?task={t['key']}")
            ev.add("description", f"{t['key']} in {t['project']}".strip())
            cal.add_component(ev)
        week_ago = (today - dt.timedelta(days=7)).isoformat()
        for b in self.blocks(week_ago, last, username):
            ev = icalendar.Event()
            ev.add("uid", f"block-{b['id']}@amy-tasks")
            ev.add("summary", b["title"])
            start = dt.datetime.combine(dt.date.fromisoformat(b["day"]),
                                        dt.time.fromisoformat(b["start"])).astimezone()  # fmt: skip
            ev.add("dtstart", start.astimezone(dt.UTC))
            ev.add("dtend", (start + dt.timedelta(minutes=b["minutes"])).astimezone(dt.UTC))
            ev.add("dtstamp", stamp)
            if b["task"] and base:
                ev.add("url", f"{base}/?task={b['task']}")
            cal.add_component(ev)
        return cal.to_ical().decode()

    def calendar_items(self, first: str, last: str, show: list[str] | None = None) -> dict:
        """The person's Tasks as calendar items for ``[first, last]`` (dates), read live by the
        Calendar app and Home, never copied: dated tasks with their progress, and time blocks.
        ``show``: ``assigned`` (yours, and everything in your lists), ``watching`` (tasks and
        projects you watch) and ``projects`` (every dated task in projects you can see)."""
        try:
            a, b = dt.date.fromisoformat(first), dt.date.fromisoformat(last)
        except (TypeError, ValueError) as exc:
            raise TrackerError("start and end are dates (YYYY-MM-DD).") from exc
        if b < a or (b - a).days > 400:
            raise TrackerError("Ask for at most 400 days, end on or after start.")
        want = {s for s in (show or ["assigned"]) if s in CALENDAR_SHOW} or {"assigned"}
        smart = self.t.smart
        ctx = smart._ctx()
        today = ctx.today.isoformat()
        me = self.t.me()
        service = current().service
        watched: set[str] = set()
        if "watching" in want:
            for w in self.t.db.rows(
                "SELECT target_type, target_id FROM watches WHERE lower(watcher) IN (?, 'me')",
                (me.lower(),),
            ):
                watched.add(f"{w['target_type']}:{w['target_id']}")
        picked = []
        for t in smart._pool(ctx, None):
            begin, due = t.get("start"), t.get("due")
            if not begin and not due:
                continue
            lo, hi = begin or due, due or begin
            if hi < lo:
                lo = hi
            if hi < first or lo > last:
                continue
            p = ctx.projects.get(t["project_id"]) or {}
            yours = smart._yours(t, ctx, "me")
            if (
                yours
                and p.get("kind") == "list"
                and service
                and p.get("owner")
                and not _same(p["owner"], me)
            ):
                yours = (t.get("assignee") or "").lower() in ("me", me.lower())
            why = (
                "assigned" if yours and "assigned" in want
                else "watching" if {f"task:{t['id']}", f"project:{t['project_id']}"} & watched
                else "projects" if "projects" in want and p.get("kind") != "list"
                else None
            )  # fmt: skip
            if why:
                picked.append((t, lo, hi, why))
        ids = [t["id"] for t, *_ in picked]
        progress: dict[str, dict] = {}
        for i in range(0, len(ids), 500):
            part = ids[i : i + 500]
            marks = ",".join("?" * len(part))
            sql = (
                "SELECT parent_id, count(*) AS total, sum(done_at IS NOT NULL) AS done FROM tasks "  # noqa: S608
                f"WHERE parent_id IN ({marks}) AND deleted_at IS NULL GROUP BY parent_id"
            )
            for r in self.t.db.rows(sql, part):
                progress[r["parent_id"]] = {"done": r["done"] or 0, "total": r["total"]}
        items = []
        for t, lo, hi, why in picked:
            done = bool(t.get("done_at"))
            items.append({
                "id": t["id"], "key": t["key"], "title": t["title"],
                "type": t.get("type") or "task",
                "project": t.get("project_name") or "", "project_key": t.get("project_key") or "",
                "list": t.get("project_kind") == "list", "start": lo, "end": hi,
                "starts_only": not t.get("due"), "status": _status_cat(t, ctx) or t["status"],
                "done": done, "overdue": bool(not done and t.get("due") and t["due"] < today),
                "blocked": bool(t.get("blocked")) and not done, "assignee": t.get("assignee"),
                "progress": progress.get(t["id"]), "milestone": t.get("type") == "milestone",
                "why": why, "path": f"/?task={t['key']}",
            })  # fmt: skip
        blocks = [
            b | {"path": f"/?task={b['task']}" if b["task"] else "/?view=today"}
            for b in self.blocks(first, last)
        ]
        return {"start": first, "end": last, "show": sorted(want), "items": items,
                "blocks": blocks}  # fmt: skip

    def summary(self, day: str) -> dict:
        """Today's blocks (no events: those need a fetch) for digests and tools."""
        return {"day": day, "blocks": self.blocks(day)}


def _reason(resp: httpx.Response) -> str:
    try:
        detail = resp.json().get("detail")
    except ValueError:
        detail = None
    return (
        str(detail)
        if isinstance(detail, str) and detail
        else f"Calendar answered {resp.status_code}."
    )


def _same(a: str | None, b: str | None) -> bool:
    return bool(a and b and a.lower() == b.lower())


def _calendar_name(text: str) -> str:
    try:
        cal = icalendar.Calendar.from_ical(text)
    except Exception:  # noqa: BLE001
        return ""
    return str(cal.get("X-WR-CALNAME") or "")[:80]
