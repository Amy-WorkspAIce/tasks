"""Progress stats (AMY-112): private, off by default, and only about you."""

import datetime as dt

from app import stats
from tests.test_accounts import app_client, sign_in  # noqa: F401


def test_progress_is_private_and_off_until_turned_on(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")
    sam = sign_in(c, "sam")
    c.post("/api/projects", json={"key": "OPS", "name": "Ops"}, headers=alex)
    c.put("/api/shares/project/OPS", json={"username": "sam", "role": "editor"}, headers=alex)

    assert c.get("/api/me/progress", headers=alex).json() == {"enabled": False}
    mine = c.post("/api/tasks", json={"project": "OPS", "title": "Mine", "labels": ["infra"]},
                  headers=alex).json()  # fmt: skip
    assigned = c.post("/api/tasks", json={"project": "OPS", "title": "For me", "assignee": "alex"},
                      headers=alex).json()  # fmt: skip
    theirs = c.post("/api/tasks", json={"project": "OPS", "title": "Sam's"}, headers=alex).json()
    c.post(f"/api/tasks/{mine['key']}/complete", headers=alex)
    c.post(f"/api/tasks/{assigned['key']}/complete", headers=sam)
    c.post(f"/api/tasks/{theirs['key']}/complete", headers=sam)

    r = c.put("/api/me/progress", json={"enabled": True}, headers=alex).json()
    assert r["enabled"] and r["totals"]["today"] == 2 and r["totals"]["this_week"] == 2
    assert r["days"][-1] == {"date": dt.date.today().isoformat(), "count": 2}
    assert len(r["days"]) == 30 and len(r["weeks"]) == stats.WEEKS
    assert r["by_project"] == [{"key": "OPS", "name": "Ops", "count": 2}]
    assert r["by_label"] == [{"label": "infra", "count": 1}]
    assert r["streak"]["current"] == 1 and r["streak"]["best"] == 1

    assert c.get("/api/me/progress", headers=sam).json() == {"enabled": False}
    r = c.put("/api/me/progress", json={"enabled": True}, headers=sam).json()
    assert r["totals"]["today"] == 2
    assert c.put("/api/me/progress", json={"enabled": False}, headers=alex).json() == {
        "enabled": False
    }


def test_streaks():
    today = dt.date(2026, 12, 18)
    start = today - dt.timedelta(days=20)
    per_day = stats.Counter({today - dt.timedelta(days=d): 1 for d in (1, 2, 3, 6, 7, 8, 9, 10)})
    assert stats._streak(per_day, today, start) == {"current": 3, "best": 5,
                                                    "since": start.isoformat()}  # fmt: skip
    per_day[today] = 2
    assert stats._streak(per_day, today, start)["current"] == 4
