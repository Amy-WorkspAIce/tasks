"""Start dates, Someday, milestones, the project timeline and a task's history
(AMY-95, AMY-109)."""

import datetime as dt

from tests.conftest import AUTH

TODAY = dt.date.today()


def day(n: int) -> str:
    return (TODAY + dt.timedelta(days=n)).isoformat()


def test_start_dates_and_someday(client):
    c = client
    c.post("/api/projects", json={"key": "OPS", "name": "Ops"}, headers=AUTH)
    later = c.post("/api/tasks", json={"project": "OPS", "title": "Later", "start": day(3),
                                       "due": day(5)}, headers=AUTH).json()  # fmt: skip
    assert later["start"] == day(3) and later["someday"] is False
    now = c.post("/api/tasks", json={"project": "OPS", "title": "Now", "start": day(0)},
                 headers=AUTH).json()  # fmt: skip
    park = c.post("/api/tasks", json={"project": "OPS", "title": "Park", "someday": True},
                  headers=AUTH).json()  # fmt: skip

    r = c.patch(f"/api/tasks/{later['key']}", json={"start": day(9)}, headers=AUTH)
    assert r.status_code == 400 and "after the due date" in r.json()["detail"]

    ready = c.get("/api/tasks?project=OPS&available=true", headers=AUTH).json()
    assert [t["title"] for t in ready] == ["Now"]
    waiting = c.get("/api/tasks?project=OPS&available=false", headers=AUTH).json()
    assert {t["title"] for t in waiting} == {"Later", "Park"}

    back = c.patch(f"/api/tasks/{park['key']}", json={"due": day(2)}, headers=AUTH).json()
    assert back["someday"] is False
    assert now["start"] == day(0)

    q = c.post("/api/quick", json={"text": "Plan trip start monday due fri +OPS"},
               headers=AUTH).json()  # fmt: skip
    assert q["title"] == "Plan trip" and q["start"] and q["due"] and q["start"] <= q["due"]
    q = c.post("/api/quick", json={"text": "Learn piano someday +OPS"}, headers=AUTH).json()
    assert q["title"] == "Learn piano" and q["someday"] is True


def test_repeating_task_moves_its_start_along(client):
    c = client
    t = c.post("/api/tasks", json={"project": "ME", "title": "Report", "start": day(-2), "due": day(0),
                                   "repeat": "weekly"}, headers=AUTH).json()  # fmt: skip
    done = c.post(f"/api/tasks/{t['key']}/complete", headers=AUTH).json()
    nxt = c.get(f"/api/tasks/{done['next_id']}", headers=AUTH).json()
    gap = dt.date.fromisoformat(nxt["due"]) - dt.date.fromisoformat(nxt["start"])
    assert gap == dt.timedelta(days=2) and nxt["due"] > day(0)


def test_timeline_and_history(client, mcp):
    c = client
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=AUTH)
    design = c.post("/api/tasks", json={"project": "WEB", "title": "Design", "start": day(0),
                                        "due": day(4)}, headers=AUTH).json()  # fmt: skip
    build = c.post("/api/tasks", json={"project": "WEB", "title": "Build", "start": day(5),
                                       "due": day(12)}, headers=AUTH).json()  # fmt: skip
    launch = c.post("/api/tasks", json={"project": "WEB", "title": "Launch", "type": "milestone",
                                        "due": day(14)}, headers=AUTH).json()  # fmt: skip
    c.post(f"/api/tasks/{design['key']}/relations", json={"relation": "blocks",
           "other": build["key"]}, headers=AUTH)  # fmt: skip
    c.patch(f"/api/tasks/{design['key']}", json={"status": "In progress"}, headers=AUTH)
    c.patch(f"/api/tasks/{design['key']}", json={"status": "In review"}, headers=AUTH)
    c.post(f"/api/tasks/{design['key']}/complete", headers=AUTH)

    tl = c.get("/api/projects/WEB/timeline", headers=AUTH).json()
    by = {i["key"]: i for i in tl["items"]}
    assert by[launch["key"]]["type"] == "milestone" and by[launch["key"]]["due"] == day(14)
    assert by[design["key"]]["started_at"] and by[design["key"]]["done_at"]
    assert by[design["key"]]["category"] == "done" and by[build["key"]]["started_at"] is None
    assert tl["links"] == [{"from": design["id"], "to": build["id"]}]
    assert tl["today"] == day(0)

    h = c.get(f"/api/tasks/{design['key']}/history", headers=AUTH).json()
    kinds = [e["kind"] for e in h["events"]]
    assert kinds[0] == "created" and "started" in kinds and kinds[-1] == "done"
    assert kinds.index("started") < kinds.index("moved") < kinds.index("done")
    moved = next(e for e in h["events"] if e["kind"] == "moved")
    assert moved["old_name"] == "In progress" and moved["new_name"] == "In review"
    assert {x["name"] for x in h["in_status"]} <= {"To do", "In progress", "In review"}
    assert h["started_at"] and h["done_at"] and h["worked"] is not None

    text, err = mcp.call("list_timeline", project="WEB", include_done=True)
    assert not err and "Launch" in text and f"{design['key']} → {build['key']}" in text
    text, err = mcp.call("get_task", task=design["key"])
    assert not err and "History: created" in text and "started" in text
    text, err = mcp.call("update_task", task=build["key"], start=day(6))
    assert not err
    assert c.get(f"/api/tasks/{build['key']}", headers=AUTH).json()["start"] == day(6)
