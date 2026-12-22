"""Plan the day in time blocks, and calendar feeds (AMY-104)."""

import datetime as dt

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH, Mcp
from tests.test_accounts import SECRET, sign_in

TODAY = dt.date.today()
TOMORROW = TODAY + dt.timedelta(days=1)


def ics(*events: str) -> str:
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN",
                        "X-WR-CALNAME:Work", *events, "END:VCALENDAR", ""])  # fmt: skip


def event(uid: str, day: dt.date, start: str, end: str, title: str, extra: str = "") -> str:
    d = day.strftime("%Y%m%d")
    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{d}T000000Z",
             f"DTSTART:{d}T{start.replace(':', '')}00", f"DTEND:{d}T{end.replace(':', '')}00",
             f"SUMMARY:{title}"]  # fmt: skip
    if extra:
        lines.append(extra)
    return "\r\n".join([*lines, "END:VEVENT"])


CALENDAR = ics(
    event("standup", TOMORROW - dt.timedelta(days=7), "09:00", "09:30", "Standup",
          "RRULE:FREQ=DAILY;COUNT=30"),
    event("review", TOMORROW, "10:00", "11:00", "Design review"),
    "\r\n".join(["BEGIN:VEVENT", "UID:holiday", f"DTSTART;VALUE=DATE:{TOMORROW:%Y%m%d}",
                 "SUMMARY:Holiday", "END:VEVENT"]),
)  # fmt: skip


class Calendars:
    """A pretend internet: what each URL answers."""

    def __init__(self):
        self.pages: dict[str, httpx.Response] = {}
        self.asked: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(str(request.url))
        page = self.pages.get(str(request.url))
        return page if page is not None else httpx.Response(404)


@pytest.fixture
def web():
    return Calendars()


@pytest.fixture
def client(tmp_path, web):
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "no-static",
                        calendar_allow_hosts="cal.test")  # fmt: skip
    http = httpx.AsyncClient(transport=httpx.MockTransport(web.handler))
    with TestClient(create_app(settings, http=http)) as c:
        yield c


def task(c, title: str, **fields) -> dict:
    r = c.post("/api/tasks", json={"project": "ME", "title": title, **fields}, headers=AUTH)
    assert r.status_code == 201, r.text
    return r.json()


def test_amy_104_blocks_put_tasks_on_the_day_and_plan_them(client):
    c = client
    a = task(client, "Write the brief")
    r = c.post("/api/planner/blocks", json={"task": a["key"], "start": "09:30"}, headers=AUTH)
    assert r.status_code == 201, r.text
    b = r.json()
    assert (b["start"], b["minutes"], b["end"], b["task"]) == ("09:30", 30, "10:00", a["key"])
    today = c.get("/api/views/today", headers=AUTH).json()["groups"]
    assert a["key"] in [t["key"] for g in today for t in g["tasks"]]

    moved = c.patch(f"/api/planner/blocks/{b['id']}", json={"start": "13:00", "minutes": 90},
                    headers=AUTH).json()  # fmt: skip
    assert (moved["start"], moved["end"]) == ("13:00", "14:30")
    note = c.post("/api/planner/blocks", json={"title": "Lunch", "start": 720, "minutes": 45},
                  headers=AUTH).json()  # fmt: skip
    day = c.get("/api/planner", headers=AUTH).json()
    assert [x["title"] for x in day["blocks"]] == ["Lunch", "Write the brief"]
    assert a["key"] not in [t["key"] for t in day["unscheduled"]]

    assert c.delete(f"/api/planner/blocks/{note['id']}", headers=AUTH).status_code == 204
    assert c.delete(f"/api/planner/blocks/{note['id']}", headers=AUTH).status_code == 404
    bad = c.post("/api/planner/blocks", json={"start": "09:00"}, headers=AUTH)
    assert bad.status_code == 400 and "task" in bad.json()["detail"]
    late = c.post("/api/planner/blocks", json={"title": "Late", "start": "23:30", "minutes": 120},
                  headers=AUTH).json()  # fmt: skip
    assert late["minutes"] == 30


def test_amy_104_block_length_follows_the_estimate_in_hours(client):
    c = client
    a = task(c, "Big one", estimate=2)
    assert c.post("/api/planner/blocks", json={"task": a["key"], "start": "09:00"},
                  headers=AUTH).json()["minutes"] == 30  # fmt: skip
    prefs = c.put("/api/me/planner", json={"estimate_hours": True, "work_start": "08:00"},
                  headers=AUTH).json()  # fmt: skip
    assert prefs["work_start"] == "08:00" and prefs["estimate_hours"] is True
    assert c.post("/api/planner/blocks", json={"task": a["key"], "start": "09:00"},
                  headers=AUTH).json()["minutes"] == 120  # fmt: skip
    assert c.put("/api/me/planner", json={"work_end": "07:00"}, headers=AUTH).status_code == 400


def test_amy_104_calendar_events_and_a_suggested_plan_around_them(client, web):
    c = client
    web.pages["https://cal.test/work.ics"] = httpx.Response(200, text=CALENDAR)
    cal = c.post("/api/me/calendars", json={"url": "webcal://cal.test/work.ics", "color": "cyan"},
                 headers=AUTH)  # fmt: skip
    assert cal.status_code == 201, cal.text
    assert cal.json()["name"] == "Work" and cal.json()["error"] is None
    for title in ("First", "Second", "Third"):
        task(c, title, due=TOMORROW.isoformat())

    day = c.get(f"/api/planner?day={TOMORROW}", headers=AUTH).json()
    titles = [e["title"] for e in day["events"]]
    assert titles == ["Holiday", "Standup", "Design review"]
    assert day["events"][0]["all_day"] and day["events"][1]["start"].endswith("T09:00")

    s = c.post(f"/api/planner/suggest?day={TOMORROW}", headers=AUTH).json()
    assert [(b["title"], b["start"]) for b in s["blocks"]] == [
        ("First", "09:30"),
        ("Second", "11:00"),
        ("Third", "11:30"),
    ]
    assert c.get(f"/api/planner?day={TOMORROW}", headers=AUTH).json()["blocks"] == []
    saved = c.post("/api/planner/accept", json={"day": str(TOMORROW), "blocks": s["blocks"]},
                   headers=AUTH)  # fmt: skip
    assert saved.status_code == 201 and len(saved.json()) == 3
    assert c.post(f"/api/planner/suggest?day={TOMORROW}", headers=AUTH).json()["blocks"] == []


@pytest.mark.parametrize("url, words", [
    ("http://127.0.0.1/cal.ics", "inside your network"),
    ("http://localhost:8530/api/export", "inside your network"),
    ("http://[::1]/x.ics", "inside your network"),
    ("http://169.254.169.254/latest/meta-data", "inside your network"),
    ("ftp://cal.test/x.ics", "starts with https://"),
    ("file:///etc/passwd", "starts with https://"),
])  # fmt: skip
def test_amy_104_calendar_urls_cant_reach_into_the_network(client, web, url, words):
    r = client.post("/api/me/calendars", json={"url": url}, headers=AUTH)
    assert r.status_code == 400 and words in r.json()["detail"], r.text
    assert web.asked == []


def test_amy_104_redirects_are_checked_and_big_calendars_refused(client, web):
    c = client
    web.pages["https://cal.test/moved.ics"] = httpx.Response(
        302, headers={"location": "http://127.0.0.1:8530/api/export"}
    )
    r = c.post("/api/me/calendars", json={"url": "https://cal.test/moved.ics"}, headers=AUTH)
    assert r.status_code == 400 and "inside your network" in r.json()["detail"]
    assert web.asked == ["https://cal.test/moved.ics"]
    web.pages["https://cal.test/huge.ics"] = httpx.Response(200, content=b"x" * (3 << 20))
    r = c.post("/api/me/calendars", json={"url": "https://cal.test/huge.ics"}, headers=AUTH)
    assert r.status_code == 400 and "2 MB" in r.json()["detail"]
    web.pages["https://cal.test/page.html"] = httpx.Response(200, text="<html>hi</html>")
    r = c.post("/api/me/calendars", json={"url": "https://cal.test/page.html"}, headers=AUTH)
    assert r.status_code == 400 and "ICS" in r.json()["detail"]


def test_amy_104_a_private_feed_of_dated_tasks_and_blocks(client):
    c = client
    a = task(c, "Pay rent", due=TOMORROW.isoformat())
    task(c, "No date")
    c.post("/api/planner/blocks", json={"task": a["key"], "start": "09:00", "day": "tomorrow"},
           headers=AUTH)  # fmt: skip
    assert c.get("/api/me/calendar-feed", headers=AUTH).json()["on"] is False
    feed = c.post("/api/me/calendar-feed", headers=AUTH).json()
    body = c.get(feed["path"])
    assert body.status_code == 200 and body.headers["content-type"].startswith("text/calendar")
    text = body.text
    assert text.count("BEGIN:VEVENT") == 2 and "SUMMARY:Pay rent" in text
    assert f"DTSTART;VALUE=DATE:{TOMORROW:%Y%m%d}" in text and "No date" not in text

    again = c.post("/api/me/calendar-feed", headers=AUTH).json()
    assert c.get(feed["path"]).status_code == 404 and c.get(again["path"]).status_code == 200
    assert c.delete("/api/me/calendar-feed", headers=AUTH).status_code == 204
    assert c.get(again["path"]).status_code == 404
    assert c.get("/api/public/calendar/nonsense.ics").status_code == 404


def test_amy_104_blocks_calendars_and_feeds_are_each_persons_own(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    with TestClient(create_app(settings)) as c:
        alex, sam = sign_in(c, "alex", "admin"), sign_in(c, "sam")
        mine = c.post("/api/quick", json={"text": f"Alex's due {TOMORROW}"}, headers=alex).json()
        theirs = c.post("/api/quick", json={"text": f"Sam's secret due {TOMORROW}"},
                        headers=sam).json()  # fmt: skip
        assert mine["due"] == theirs["due"] == TOMORROW.isoformat()
        b = c.post("/api/planner/blocks", json={"task": mine["key"], "start": "09:00",
                                                "day": "tomorrow"}, headers=alex).json()  # fmt: skip
        assert c.get(f"/api/planner?day={TOMORROW}", headers=sam).json()["blocks"] == []
        assert c.patch(f"/api/planner/blocks/{b['id']}", json={"start": "10:00"},
                       headers=sam).status_code == 404  # fmt: skip
        r = c.post("/api/planner/blocks", json={"task": theirs["key"], "start": "09:00"},
                   headers=alex)  # fmt: skip
        assert r.status_code == 404
        feed = c.post("/api/me/calendar-feed", headers=sam).json()
        text = c.get(feed["path"]).text
        assert "Sam's secret" in text and "Alex's" not in text


def test_amy_104_amy_plans_the_day_as_a_suggestion_first(client):
    m = Mcp(client)
    task(client, "Draft", due=TOMORROW.isoformat())
    text, err = m.call("plan_my_day", day=str(TOMORROW))
    assert not err and "Suggested plan" in text and "Draft" in text
    assert client.get(f"/api/planner?day={TOMORROW}", headers=AUTH).json()["blocks"] == []
    text, err = m.call("plan_my_day", day=str(TOMORROW), accept=True)
    assert not err and "Put 1 block" in text
    text, err = m.call("list_blocks", day=str(TOMORROW))
    assert not err and "09:00–09:30" in text and "Draft" in text
    text, err = m.call("add_block", title="Gym", start="18:00", minutes=60, day=str(TOMORROW))
    assert not err and "18:00–19:00 Gym" in text
    _, err = m.call("add_block", start="25:00", title="x")
    assert err
