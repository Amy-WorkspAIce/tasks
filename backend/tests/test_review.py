"""The weekly review and report (AMY-106, AMY-164)."""

import datetime as dt
import time

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.review import week_of
from tests.conftest import AUTH, Mcp

TODAY = dt.date.today()


def task(c, title: str, **fields) -> dict:
    r = c.post("/api/tasks", json={"project": "ME", "title": title, **fields}, headers=AUTH)
    assert r.status_code == 201, r.text
    return r.json()


def step(review: dict, sid: str) -> dict:
    return next(s for s in review["steps"] if s["id"] == sid)


def test_amy_106_review_steps_hold_what_needs_a_decision(client):
    c = client
    loose = task(c, "Loose idea")
    late = task(c, "Late one", due=(TODAY - dt.timedelta(days=3)).isoformat())
    soon = task(c, "Soon", due=(TODAY + dt.timedelta(days=4)).isoformat())
    later = task(c, "Much later", due=(TODAY + dt.timedelta(days=30)).isoformat())
    parked = task(c, "Learn piano", someday=True)
    c.post("/api/projects", json={"key": "OLD", "name": "Old project"}, headers=AUTH)
    stale = c.post("/api/tasks", json={"project": "OLD", "title": "Stuck"}, headers=AUTH).json()
    c.post("/api/projects", json={"key": "NEW", "name": "Busy project"}, headers=AUTH)
    c.post("/api/tasks", json={"project": "NEW", "title": "Fresh"}, headers=AUTH)
    db = c.app.state.tracker.db
    with db.connect() as conn:
        conn.execute("UPDATE tasks SET updated_at = ? WHERE id = ?",
                     (time.time() - 20 * 86400, stale["id"]))  # fmt: skip

    r = c.get("/api/review", headers=AUTH).json()
    assert r["week"] == week_of(TODAY) and r["progress"] == {"done": 0, "total": 6}
    keys = {s["id"]: [i.get("key") for i in s["items"]] for s in r["steps"]}
    assert keys["inbox"] == [loose["key"]]
    assert keys["overdue"] == [late["key"]]
    assert soon["key"] in keys["next_week"] and later["key"] not in keys["next_week"]
    assert keys["someday"] == [parked["key"]]
    idle = step(r, "idle")["items"]
    assert [i["key"] for i in idle] == ["OLD"] and idle[0]["quiet_days"] >= 19


def test_amy_106_a_review_can_be_left_and_picked_up_again(client):
    c = client
    r = c.put("/api/review/steps/inbox", json={"done": True}, headers=AUTH).json()
    assert r["progress"]["done"] == 1 and r["started"] and not r["finished"]
    c.put("/api/review/steps/overdue", json={}, headers=AUTH)
    r = c.get("/api/review", headers=AUTH).json()
    assert [s["id"] for s in r["steps"] if s["done"]] == ["inbox", "overdue"]
    r = c.put("/api/review/steps/inbox", json={"done": False}, headers=AUTH).json()
    assert r["progress"]["done"] == 1
    assert c.put("/api/review/steps/nope", json={}, headers=AUTH).status_code == 404
    r = c.post("/api/review/finish", json={}, headers=AUTH).json()
    assert r["finished"] and r["due"] is False


def test_amy_106_reminder_day_and_due(client):
    c = client
    review = c.app.state.tracker.review
    p = c.put("/api/me/review", json={"day": "monday", "time": "00:00", "remind": True},
              headers=AUTH).json()  # fmt: skip
    assert p == {"day": 0, "time": "00:00", "remind": True}
    assert review.is_due() is True
    assert c.get("/api/review/summary", headers=AUTH).json()["due"] is True
    c.put("/api/me/review", json={"day": 6, "time": "23:59"}, headers=AUTH)
    sunday_night = dt.datetime.combine(TODAY + dt.timedelta(days=6 - TODAY.weekday()),
                                       dt.time(23, 59))  # fmt: skip
    assert review.is_due(sunday_night) is True
    assert review.is_due(sunday_night - dt.timedelta(minutes=1)) is False
    assert c.put("/api/me/review", json={"day": 9}, headers=AUTH).status_code == 400


def test_amy_164_report_lists_the_week_and_numbers_only_with_stats_on(client):
    c = client
    for title in ("One", "Two"):
        t = task(c, title, assignee="me")
        c.post(f"/api/tasks/{t['key']}/complete", headers=AUTH)
    rep = c.get("/api/review", headers=AUTH).json()["report"]
    assert sorted(x["title"] for x in rep["finished"]) == ["One", "Two"]
    assert rep["stats_on"] is False and rep["stats"] is None
    assert c.get("/api/review/summary", headers=AUTH).json()["line"] is None

    c.put("/api/me/progress", json={"enabled": True}, headers=AUTH)
    rep = c.get("/api/review", headers=AUTH).json()["report"]
    assert rep["stats"]["finished"] == 2 and rep["stats"]["week_before"] == 0
    line = c.get("/api/review/summary", headers=AUTH).json()["line"]
    assert line == "You finished 2 task(s) in the last 7 days, 2 more than the week before."


def test_amy_164_amy_answers_how_the_week_went(client):
    m = Mcp(client)
    text, err = m.call("my_progress")
    assert not err and "hasn't turned on progress stats" in text
    t = task(client, "Ship it", assignee="me")
    client.post(f"/api/tasks/{t['key']}/complete", headers=AUTH)
    client.put("/api/me/progress", json={"enabled": True}, headers=AUTH)
    text, err = m.call("my_progress")
    assert not err and "this week 1" in text
    task(client, "Unsorted")
    text, err = m.call("week_review")
    assert not err and "0 of 6 steps" in text and "Empty your Inbox: 1" in text
    assert "Finished since" in text


def test_amy_106_review_reminder_and_planned_blocks_reach_the_phone(tmp_path):
    sent: list[httpx.Request] = []

    def ntfy(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200)

    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "no-static")
    http = httpx.AsyncClient(transport=httpx.MockTransport(ntfy))
    with TestClient(create_app(settings, http=http)) as c:
        c.put("/api/settings", json={"ntfy_url": "https://ntfy.test/me", "digest_enabled": True,
                                     "digest_time": "07:00"}, headers=AUTH)  # fmt: skip
        c.put("/api/me/review", json={"day": TODAY.weekday(), "time": "08:00", "remind": True},
              headers=AUTH)  # fmt: skip
        c.post("/api/planner/blocks", json={"title": "Deep work", "start": "09:00"}, headers=AUTH)
        notifier = c.app.state.notifier
        import asyncio

        morning = dt.datetime.combine(TODAY, dt.time(7, 30))
        got = asyncio.run(notifier.tick(morning))
        assert "Planned (1):" in got["digest"] and "09:00 Deep work" in got["digest"]
        assert "review" not in got
        later = dt.datetime.combine(TODAY, dt.time(8, 1))
        assert asyncio.run(notifier.tick(later))["review"] == week_of(TODAY)
        assert "review" not in asyncio.run(notifier.tick(later + dt.timedelta(minutes=5)))
        titles = [r.headers["Title"] for r in sent]
        assert titles == ["Today's tasks", "Time for your weekly review"]
