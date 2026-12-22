"""Each person's own phone notifications, digest and timer (AMY-55)."""

import asyncio
import datetime as dt

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.test_accounts import SECRET, sign_in

TODAY = dt.date.today()


@pytest.fixture
def people(tmp_path):
    sent: list[httpx.Request] = []

    def ntfy(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200)

    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    http = httpx.AsyncClient(transport=httpx.MockTransport(ntfy))
    with TestClient(create_app(settings, http=http)) as c:
        c.sent = sent
        yield c


def test_each_person_gets_their_own_pushes_and_digest(people):
    c = people
    alex, sam = sign_in(c, "alex", "admin"), sign_in(c, "sam")
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=alex)
    pid = c.app.state.tracker.db.project("WEB")["id"]
    c.app.state.access.share("project", {"id": pid, "owner": "alex"}, "sam", "editor")
    c.put("/api/me/notify", headers=alex, json={"ntfy_url": "https://ntfy.test/alex"})
    r = c.put("/api/me/notify", headers=sam, json={"ntfy_url": "https://ntfy.test/sam",
              "ntfy_token": "tk_sam", "digest_enabled": True, "digest_time": "07:00"})  # fmt: skip
    assert r.status_code == 200 and r.json()["ntfy_token_set"] and "ntfy_token" not in r.json()
    assert c.get("/api/me/notify", headers=sam).json()["ntfy_url"] == "https://ntfy.test/sam"
    assert c.get("/api/me/notify", headers=alex).json()["ntfy_url"] == "https://ntfy.test/alex"
    assert c.put("/api/me/notify", headers=sam, json={"ntfy_url": "ftp://x"}).status_code == 400
    assert "ntfy_url" not in c.get("/api/settings", headers=sam).json()

    c.post("/api/tasks", headers=alex, json={"project": "WEB", "title": "Sam's call",
           "assignee": "sam", "due": TODAY.isoformat(), "remind_at": f"{TODAY}T09:00"})  # fmt: skip
    c.post("/api/tasks", headers=alex, json={"project": "WEB", "title": "Alex's call",
           "due": TODAY.isoformat(), "remind_at": f"{TODAY}T09:00"})  # fmt: skip
    notifier = c.app.state.notifier
    got = asyncio.run(notifier.tick(dt.datetime.combine(TODAY, dt.time(9, 0))))
    by_host = {r.url.path: r for r in c.sent}
    assert sorted(got["reminders"]) == ["WEB-1", "WEB-2"]
    assert "/sam" in by_host and "/alex" in by_host
    assert by_host["/sam"].headers["authorization"] == "Bearer tk_sam"
    assert "Sam's call" in got["digests"]["sam"] and "Alex's call" not in got["digests"]["sam"]
    assert c.post("/api/me/notify/test", headers=sam).json() == {"sent": True}


def test_each_person_has_their_own_timer(people):
    c = people
    alex, sam = sign_in(c, "alex", "admin"), sign_in(c, "sam")
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=alex)
    pid = c.app.state.tracker.db.project("WEB")["id"]
    c.app.state.access.share("project", {"id": pid, "owner": "alex"}, "sam", "editor")
    for title in ("One", "Two"):
        c.post("/api/tasks", headers=alex, json={"project": "WEB", "title": title})
    c.post("/api/tasks/WEB-1/timer", headers=alex)
    c.post("/api/tasks/WEB-2/timer", headers=sam)
    assert c.get("/api/timer", headers=alex).json()["running"]["key"] == "WEB-1"
    assert c.get("/api/timer", headers=sam).json()["running"]["key"] == "WEB-2"
    assert c.post("/api/timer/stop", headers=sam).json()["stopped"]["key"] == "WEB-2"
    assert c.get("/api/timer", headers=alex).json()["running"]["key"] == "WEB-1"
    assert c.get("/api/timer", headers=sam).json()["running"] is None
