"""Tasks in the suite's one inbox, and pushes through the hub's one setting (AMY-261)."""

import asyncio
import datetime as dt
import json

import httpx
import pytest
from amy_common.notify import Courier
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.test_accounts import SECRET, sign_in

TODAY = dt.date.today()


@pytest.fixture
def suite(tmp_path):
    ntfy: list[httpx.Request] = []
    hub: list[dict] = []

    def own(request: httpx.Request) -> httpx.Response:
        ntfy.append(request)
        return httpx.Response(200)

    def hub_answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        hub.append(body)
        if body["to"] == "nobody":
            return httpx.Response(200, json={"handled": False, "sent": False})
        return httpx.Response(200, json={"handled": True, "sent": True})

    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    http = httpx.AsyncClient(transport=httpx.MockTransport(own))
    with TestClient(create_app(settings, http=http)) as c:
        c.app.state.notifier.courier = Courier("tasks", SECRET, "http://amy-hub:8480",
                                               transport=httpx.MockTransport(hub_answer))  # fmt: skip
        c.ntfy, c.hub = ntfy, hub
        yield c


def test_pushes_go_through_the_hub_and_bring_the_old_topic_along(suite):
    c = suite
    alex, sam = sign_in(c, "alex", "admin"), sign_in(c, "sam")
    c.put(
        "/api/me/notify",
        headers=sam,
        json={"ntfy_url": "https://ntfy.test/sam", "ntfy_token": "tk"},
    )
    assert c.get("/api/me/notify", headers=sam).json()["suite_notifications"] is True
    assert c.get("/api/settings", headers=alex).json()["suite_notifications"] is True
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=alex)
    pid = c.app.state.tracker.db.project("WEB")["id"]
    c.app.state.access.share("project", {"id": pid, "owner": "alex"}, "sam", "editor")
    c.post("/api/tasks", headers=alex, json={"project": "WEB", "title": "Sam's call",
           "assignee": "sam", "remind_at": f"{TODAY}T09:00"})  # fmt: skip
    got = asyncio.run(c.app.state.notifier.tick(dt.datetime.combine(TODAY, dt.time(9, 0))))
    assert got["reminders"] == ["WEB-1"]
    sent = [h for h in c.hub if h["kind"] == "reminder"]
    assert sent[0]["to"] == "sam" and sent[0]["link"] == "/browse/WEB-1"
    assert sent[0]["importance"] == "high" and sent[0]["app"] == "tasks"
    assert sent[0]["legacy"] == {"ntfy_url": "https://ntfy.test/sam", "ntfy_token": "tk"}
    assert c.ntfy == []
    assert c.post("/api/me/notify/test", headers=sam).json() == {"sent": True}
    assert len(c.ntfy) == 1

    box = c.get("/api/inbox", headers=sam).json()
    assert box["app"] == "tasks" and box["unread"] == len(box["notices"]) >= 1
    n = next(x for x in box["notices"] if x["kind"] == "reminder")
    assert (
        n["kind"] == "reminder" and n["title"].startswith("WEB-1") and n["link"] == "/browse/WEB-1"
    )
    assert c.get("/api/inbox", headers=alex).json()["notices"] == []


def test_without_the_hub_a_person_keeps_their_own_topic(suite):
    c = suite
    sam = sign_in(c, "sam")
    c.app.state.notifier.courier = Courier("tasks", SECRET, "")
    c.put("/api/me/notify", headers=sam, json={"ntfy_url": "https://ntfy.test/sam"})
    assert c.get("/api/me/notify", headers=sam).json()["suite_notifications"] is False
    assert asyncio.run(c.app.state.notifier.push("Hi", "there", to="sam")) is True
    assert c.ntfy[0].url.path == "/sam" and c.hub == []


def test_a_person_the_hub_doesnt_know_falls_back(suite):
    c = suite
    c.app.state.notifier.tracker.db.set_setting(
        "notify:nobody", {"ntfy_url": "https://ntfy.test/n"}
    )
    assert asyncio.run(c.app.state.notifier.push("Hi", "there", to="nobody")) is True
    assert c.hub[0]["to"] == "nobody" and c.ntfy[0].url.path == "/n"


def test_watch_notifications_share_read_and_done_with_home(suite):
    c = suite
    alex, sam = sign_in(c, "alex", "admin"), sign_in(c, "sam")
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=alex)
    pid = c.app.state.tracker.db.project("WEB")["id"]
    c.app.state.access.share("project", {"id": pid, "owner": "alex"}, "sam", "editor")
    c.post("/api/tasks", headers=alex, json={"project": "WEB", "title": "Watched"})
    assert c.post("/api/watches", headers=sam, json={"target": "WEB-1"}).status_code in (200, 201)
    c.patch("/api/tasks/WEB-1", headers=alex, json={"title": "Watched, renamed"})
    box = c.get("/api/inbox", headers=sam).json()
    watch = [n for n in box["notices"] if n["kind"] == "watch"]
    assert watch and watch[0]["id"].startswith("w") and watch[0]["link"] == "/browse/WEB-1"
    wid = watch[0]["id"]
    assert c.post("/api/inbox/read", headers=sam, json={"ids": [wid]}).json()["unread"] == 0
    assert c.get("/api/notifications", headers=sam).json()["unread"] == 0
    assert c.post(f"/api/inbox/{wid}/done", headers=sam, json={"done": True}).json() == {"ok": True}
    assert c.get("/api/notifications", headers=sam).json()["notifications"] == []
    assert c.post(f"/api/inbox/{wid}/done", headers=sam, json={"done": False}).status_code == 200
    assert len(c.get("/api/notifications", headers=sam).json()["notifications"]) == 1
    assert c.post(f"/api/inbox/{wid}/done", headers=alex, json={"done": True}).status_code == 404
    assert c.post("/api/inbox/w999/done", headers=sam, json={"done": True}).status_code == 404
