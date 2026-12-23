"""Habits: streaks for repeating tasks, with skip and miss (AMY-103)."""

import datetime as dt

from tests.conftest import AUTH, Mcp


def test_streaks_skip_and_miss(client):
    c = client
    today = dt.date.today().isoformat()
    r = c.post(
        "/api/tasks", headers=AUTH, json={"project": "ME", "title": "Stretch", "habit": True}
    )
    assert r.status_code == 400
    c.post("/api/tasks", headers=AUTH, json={"project": "ME", "title": "Stretch", "habit": True,
           "repeat": "daily", "due": today})  # fmt: skip
    for key in ("ME-1", "ME-2"):
        c.post(f"/api/tasks/{key}/complete", headers=AUTH)
    h = c.get("/api/habits", headers=AUTH).json()
    assert len(h) == 1 and h[0]["streak"] == 2 and h[0]["key"] == "ME-3"
    s = c.post("/api/tasks/ME-3/skip", headers=AUTH).json()
    assert s["streak"] == 2 and s["skipped"] == 1
    c.post("/api/tasks/ME-4/complete", headers=AUTH)
    assert c.get("/api/habits", headers=AUTH).json()[0]["streak"] == 3
    m = c.post("/api/tasks/ME-5/miss", headers=AUTH).json()
    assert m["streak"] == 0 and m["best"] == 3 and m["missed"] == 1
    assert c.post("/api/tasks/ME-6/skip", headers=AUTH).status_code == 200
    plain = c.post("/api/tasks", headers=AUTH, json={"project": "ME", "title": "x"}).json()
    assert c.post(f"/api/tasks/{plain['key']}/skip", headers=AUTH).status_code == 400

    text, err = Mcp(c).call("habits")
    assert not err and "Stretch: streak 0" in text and "best 3" in text


def test_an_overdue_habit_counts_as_missed(client):
    c = client
    old = (dt.date.today() - dt.timedelta(days=3)).isoformat()
    c.post("/api/tasks", headers=AUTH, json={"project": "ME", "title": "Read", "habit": True,
           "repeat": "daily", "due": old})  # fmt: skip
    h = c.get("/api/habits", headers=AUTH).json()[0]
    assert h["late"] and h["streak"] == 0 and h["missed"] == 1
