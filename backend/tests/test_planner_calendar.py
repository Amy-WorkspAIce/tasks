"""The day planner reads the Calendar app (AMY-214), and calendars move there (AMY-216)."""

import datetime as dt
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH
from tests.test_accounts import SECRET, sign_in
from tests.test_planner import CALENDAR, TOMORROW, task

CAL = "http://calendar.test"


def utc(day: dt.date, hhmm: str) -> str:
    local = dt.datetime.combine(day, dt.time.fromisoformat(hhmm)).astimezone()
    return local.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def occurrence(title: str, start: str, end: str, **extra) -> dict:
    return {"id": title, "title": title, "start": utc(TOMORROW, start), "end": utc(TOMORROW, end),
            "all_day": False, "calendar": "Personal", "color": "magenta", "busy": True,
            "tasks": False, "my_status": None, "location": ""} | extra  # fmt: skip


class FakeWeb:
    """Calendar's API and one outside ICS calendar."""

    def __init__(self):
        self.events = [
            occurrence("Design review", "10:00", "11:00"),
            occurrence("Focus (free)", "09:00", "10:00", busy=False),
            occurrence("Declined sync", "11:00", "12:00", my_status="declined"),
            occurrence("Write the brief", "13:00", "14:00", tasks=True, color="cyan"),
            {"id": "h", "title": "Holiday", "start": TOMORROW.isoformat(),
             "end": (TOMORROW + dt.timedelta(days=1)).isoformat(), "all_day": True,
             "calendar": "Holidays", "color": "blue", "busy": False, "tasks": False},
        ]  # fmt: skip
        self.calls: list[tuple[str, str, str | None]] = []
        self.subscribed: list[dict] = []
        self.refuse: set[str] = set()
        self.down = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        as_ = request.headers.get("X-Amy-As")
        if url.startswith("https://cal.test/"):
            return httpx.Response(200, text=CALENDAR)
        assert request.headers["Authorization"] == "Bearer calendar-key"
        self.calls.append((request.method, request.url.path, as_))
        if self.down:
            return httpx.Response(503)
        if request.url.path == "/api/events":
            return httpx.Response(200, json=self.events)
        if request.url.path == "/api/calendars/subscribe":
            body = json.loads(request.content)
            if body["url"] in self.refuse:
                return httpx.Response(400, json={"detail": "That host is inside your network."})
            self.subscribed.append(body | {"as": as_})
            return httpx.Response(201, json={"id": f"sub{len(self.subscribed)}"})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(404)


@pytest.fixture
def web():
    return FakeWeb()


def app(tmp_path, web, linked: bool) -> TestClient:
    extra = {"calendar_url": CAL, "calendar_key": "calendar-key"} if linked else {}
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "no-static",
                        calendar_allow_hosts="cal.test", hub_secret=SECRET,
                        **extra)  # fmt: skip
    http = httpx.AsyncClient(transport=httpx.MockTransport(web.handler))
    return TestClient(create_app(settings, http=http))


def test_amy_214_the_plan_leaves_room_for_calendar_meetings(tmp_path, web):
    with app(tmp_path, web, linked=True) as c:
        for title in ("First", "Second", "Third"):
            task(c, title, due=TOMORROW.isoformat())
        day = c.get(f"/api/planner?day={TOMORROW}", headers=AUTH).json()
        assert day["calendar_app"] == {"linked": True, "error": None}
        assert [e["title"] for e in day["events"]] == ["Holiday", "Focus (free)", "Design review"]
        review = day["events"][2]
        assert review["start"].endswith("T10:00") and review["source_name"] == "Personal"
        assert day["events"][0]["color"] == "" and not day["events"][1]["busy"]

        c.put("/api/me/planner", json={"work_start": "09:00", "work_end": "12:00"}, headers=AUTH)
        plan = c.post(f"/api/planner/suggest?day={TOMORROW}", headers=AUTH).json()
        starts = [b["start"] for b in plan["blocks"]]
        assert starts == ["09:00", "09:30", "11:00"]
        assert {a for _, _, a in web.calls} == {None}


def test_amy_214_each_person_gets_their_own_calendar(tmp_path, web):
    with app(tmp_path, web, linked=True) as c:
        sign_in(c, "alex", "admin")
        kim = sign_in(c, "kim")
        c.get(f"/api/planner?day={TOMORROW}", headers=kim)
        assert ("GET", "/api/events", "kim") in web.calls


def test_amy_214_planner_keeps_working_when_calendar_is_down(tmp_path, web):
    web.down = True
    with app(tmp_path, web, linked=True) as c:
        day = c.get(f"/api/planner?day={TOMORROW}", headers=AUTH).json()
        assert day["events"] == [] and day["calendar_app"]["linked"]
        assert "503" in day["calendar_app"]["error"]


def test_amy_216_calendars_move_to_calendar_and_back(tmp_path, web):
    with app(tmp_path, web, linked=False) as c:
        for path in ("work", "lan"):
            r = c.post("/api/me/calendars", json={"url": f"https://cal.test/{path}.ics"},
                       headers=AUTH)  # fmt: skip
            assert r.status_code == 201, r.text
        assert c.post("/api/me/calendars/move", headers=AUTH).status_code == 400
    web.refuse.add("https://cal.test/lan.ics")
    with app(tmp_path, web, linked=True) as c:
        refused = c.post("/api/me/calendars", json={"url": "https://cal.test/x.ics"}, headers=AUTH)
        assert refused.status_code == 400 and "Calendar app" in refused.json()["detail"]
        before = c.get(f"/api/planner?day={TOMORROW}", headers=AUTH).json()
        assert "Standup" in [e["title"] for e in before["events"]]

        out = c.post("/api/me/calendars/move", headers=AUTH).json()
        assert [m["name"] for m in out["moved"]] == ["Work"]
        assert out["failed"][0]["error"] == "That host is inside your network."
        assert web.subscribed[0]["url"] == "https://cal.test/work.ics"
        cals = c.get("/api/me/calendars", headers=AUTH).json()
        assert [x["moved"] for x in cals] == [True, False]

        work = cals[0]["id"]
        back = c.post(f"/api/me/calendars/{work}/move-back", headers=AUTH)
        assert back.status_code == 200 and back.json()["moved"] is False
        assert ("DELETE", "/api/calendars/sub1", None) in web.calls
        again = c.post(f"/api/me/calendars/{work}/move-back", headers=AUTH)
        assert again.status_code == 400
