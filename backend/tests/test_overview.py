"""A project's home, status updates, workload and the portfolio (AMY-110)."""

import datetime as dt

from tests.conftest import AUTH, Mcp


def test_overview_updates_workload_and_portfolio(client):
    c = client
    today = dt.date.today()
    c.post("/api/projects", headers=AUTH, json={"key": "WEB", "name": "Website"})
    epic = c.post(
        "/api/tasks", headers=AUTH, json={"project": "WEB", "title": "Launch", "type": "epic"}
    ).json()
    c.post("/api/tasks", headers=AUTH, json={"project": "WEB", "title": "Go live", "type": "milestone",
           "due": (today - dt.timedelta(days=1)).isoformat()})  # fmt: skip
    a = c.post("/api/tasks", headers=AUTH, json={"project": "WEB", "title": "Copy", "parent_id": epic["id"],
               "assignee": "sam", "due": today.isoformat()}).json()  # fmt: skip
    c.post("/api/tasks", headers=AUTH, json={"project": "WEB", "title": "Images", "parent_id": epic["id"],
           "assignee": "sam", "due": (today - dt.timedelta(days=3)).isoformat()})  # fmt: skip
    c.post("/api/tasks", headers=AUTH, json={"project": "WEB", "title": "Someday", "assignee": ""})
    c.post(f"/api/tasks/{a['key']}/complete", headers=AUTH)

    o = c.get("/api/projects/WEB/overview", headers=AUTH).json()
    assert o["counts"] == {
        "open": 2,
        "done": 1,
        "total": 3,
        "overdue": 1,
        "blocked": 0,
        "unassigned": 1,
    }
    assert o["epics"][0] == {"key": epic["key"], "title": "Launch", "done": 1, "total": 2,
                             "closed": False, "due": None, "late": False}  # fmt: skip
    assert o["milestones"][0]["late"] and o["recent"]
    sam = next(r for r in o["workload"]["people"] if r["who"] == "sam")
    assert sam["overdue"] == 1 and sam["open"] == 1
    assert len(o["workload"]["weeks"]) == 4 and o["status"] is None

    assert (
        c.post("/api/projects/WEB/updates", headers=AUTH, json={"status": "fine"}).status_code
        == 400
    )
    u = c.post("/api/projects/WEB/updates", headers=AUTH,
               json={"status": "at_risk", "body": "Go live slipped."}).json()  # fmt: skip
    assert u["status"] == "at_risk"
    assert (
        c.get("/api/projects/WEB/overview", headers=AUTH).json()["status"]["body"]
        == "Go live slipped."
    )
    assert [x["status"] for x in c.get("/api/projects/WEB/updates", headers=AUTH).json()] == [
        "at_risk"
    ]

    port = {p["key"]: p for p in c.get("/api/portfolio", headers=AUTH).json()}
    assert "ME" not in port
    assert port["WEB"]["status"] == "at_risk" and port["WEB"]["done"] == 1
    assert port["WEB"]["next_milestone"]["title"] == "Go live"

    m = Mcp(c)
    text, err = m.call("project_overview", project="WEB")
    assert not err and "1/3 done" in text and "sam" in text
    text, err = m.call(
        "post_status_update", project="WEB", status="on_track", body="Back on track."
    )
    assert not err
    text, err = m.call("portfolio")
    assert not err and "on track" in text
