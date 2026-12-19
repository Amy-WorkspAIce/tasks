"""Smart views, saved filters and reusable lists (AMY-94, AMY-101, AMY-102)."""

import datetime as dt

import pytest

from app.smart import QueryError, parse
from tests.conftest import AUTH

TODAY = dt.date.today()


def day(n: int) -> str:
    return (TODAY + dt.timedelta(days=n)).isoformat()


def add(c, **body):
    r = c.post("/api/tasks", json=body, headers=AUTH)
    assert r.status_code == 201, r.text
    return r.json()


def titles(ts):
    return sorted(t["title"] for t in ts)


def test_the_query_language():
    for q, text in [
        ("due < next week & #home & !done", "due before"),
        ("assigned:me p1", "assigned to you · urgent priority"),
        ("list:groceries | no date", " or "),
        ("-#work & not blocked", "not #work · not blocked"),
        ('status:"in review"', "status in review"),
        ("buy milk", '"buy" · "milk"'),
    ]:
        assert text in parse(q, TODAY)[1], q
    for bad in ("due < whenever", "colour:red", "due", "a &"):
        with pytest.raises(QueryError):
            parse(bad, TODAY)


def test_views_plans_and_filters(client, mcp):
    c = client
    c.post("/api/projects", json={"key": "WEB", "name": "Website"}, headers=AUTH)
    c.post("/api/projects", json={"name": "Home", "kind": "list"}, headers=AUTH)
    add(c, project="HOME", title="Pay rent", due=day(-1), labels=["home"])
    add(c, project="HOME", title="Water plants", due=day(0))
    add(c, project="HOME", title="Paint fence", start=day(3), due=day(5))
    add(c, project="HOME", title="Learn piano", someday=True)
    add(c, project="HOME", title="Tidy desk")
    add(c, project="HOME", title="Gym", due=day(1), repeat="every day")
    mine = add(c, project="WEB", title="Fix login", assignee="me", priority="urgent")
    add(c, project="WEB", title="Someone else's", assignee="sam")
    gone = add(c, project="HOME", title="Old errand")
    c.post(f"/api/tasks/{gone['key']}/complete", headers=AUTH)

    v = c.get("/api/views/today", headers=AUTH).json()
    g = {x["id"]: titles(x["tasks"]) for x in v["groups"]}
    assert g["overdue"] == ["Pay rent"] and g["today"] == ["Water plants"] and g["evening"] == []

    r = c.put(f"/api/tasks/{mine['key']}/plan", json={"day": "today", "evening": True},
              headers=AUTH).json()  # fmt: skip
    assert r["plan"] == {"day": day(0), "evening": True}
    g = {
        x["id"]: titles(x["tasks"])
        for x in c.get("/api/views/today", headers=AUTH).json()["groups"]
    }
    assert g["evening"] == ["Fix login"]
    c.put(f"/api/tasks/{mine['key']}/plan", json={"day": None}, headers=AUTH)

    up = c.get("/api/views/upcoming?days=7", headers=AUTH).json()["days"]
    assert len(up) == 7 and up[0]["date"] == day(1)
    first = [(i["kind"], i["task"]["title"]) for i in up[0]["items"]]
    assert ("due", "Gym") in first
    assert ("repeat", "Gym") in [(i["kind"], i["task"]["title"]) for i in up[1]["items"]]
    assert ("start", "Paint fence") in [(i["kind"], i["task"]["title"]) for i in up[2]["items"]]

    any_ = titles(c.get("/api/views/anytime", headers=AUTH).json()["tasks"])
    assert "Tidy desk" in any_ and "Fix login" in any_ and "Learn piano" not in any_
    assert "Paint fence" not in any_ and "Someone else's" not in any_
    assert titles(c.get("/api/views/someday", headers=AUTH).json()["tasks"]) == ["Learn piano"]
    assert titles(c.get("/api/views/logbook", headers=AUTH).json()["tasks"]) == ["Old errand"]
    assert c.get("/api/views/nope", headers=AUTH).status_code == 404

    f = c.get("/api/find", params={"q": "#home | p1"}, headers=AUTH).json()
    assert titles(f["tasks"]) == ["Fix login", "Pay rent"]
    f = c.get("/api/find", params={"q": "list:home & done"}, headers=AUTH).json()
    assert titles(f["tasks"]) == ["Old errand"]
    assert c.get("/api/find", params={"q": "due <"}, headers=AUTH).status_code == 400

    saved = c.post("/api/filters", json={"name": "Home now", "query": "list:home & due <= today",
                                         "color": "cyan"}, headers=AUTH).json()  # fmt: skip
    assert saved["count"] == 2 and saved["pinned"] is True
    assert c.post("/api/filters", json={"name": "Bad", "query": "due < whenever"},
                  headers=AUTH).status_code == 400  # fmt: skip
    ch = c.patch(f"/api/filters/{saved['id']}", json={"name": "Home today", "pinned": False},
                 headers=AUTH).json()  # fmt: skip
    assert ch["name"] == "Home today" and ch["pinned"] is False
    assert [x["name"] for x in c.get("/api/filters", headers=AUTH).json()] == ["Home today"]
    assert c.delete(f"/api/filters/{saved['id']}", headers=AUTH).status_code == 204
    assert c.get("/api/filters", headers=AUTH).json() == []

    text, err = mcp.call("smart_view", view="today")
    assert not err and "Overdue:" in text and "Pay rent" in text
    text, err = mcp.call("find_tasks", query="#home")
    assert not err and "Pay rent" in text
    text, err = mcp.call("save_filter", name="Urgent", query="p1")
    assert not err and "1 task(s) now" in text
    text, err = mcp.call("plan_task", task=mine["key"], day="today")
    assert not err and "Planned" in text


def test_reusable_lists(client, mcp):
    c = client
    built = c.get("/api/list-templates", headers=AUTH).json()
    packing = next(x for x in built if x["id"] == "builtin-packing")
    assert packing["built_in"] and packing["items"][0]["children"]

    trip = c.post("/api/projects", json={"name": "Trip", "kind": "list",
                                         "template": "builtin-packing"}, headers=AUTH).json()  # fmt: skip
    ts = c.get(f"/api/tasks?project={trip['key']}", headers=AUTH).json()
    top = [t["title"] for t in ts if not t["parent_id"]]
    assert top == ["Papers", "Clothes", "Toiletries", "Tech", "Before leaving"]
    assert sum(1 for t in ts if t["parent_id"]) > 10
    bad = c.post("/api/projects", json={"name": "X", "kind": "list", "template": "nope"},
                 headers=AUTH)  # fmt: skip
    assert bad.status_code == 400
    assert not any(p["name"] == "X" for p in c.get("/api/projects", headers=AUTH).json())

    for t in ts[:3]:
        c.post(f"/api/tasks/{t['key']}/complete", headers=AUTH)
    r = c.post(f"/api/projects/{trip['key']}/uncheck", headers=AUTH).json()
    assert r["reopened"] == 3
    again = c.get(f"/api/tasks?project={trip['key']}", headers=AUTH).json()
    assert not any(t["done_at"] for t in again)

    saved = c.post(f"/api/projects/{trip['key']}/list-template", json={"name": "My trip"},
                   headers=AUTH).json()  # fmt: skip
    assert saved["name"] == "My trip" and len(saved["items"]) == 5
    copy = c.post("/api/projects", json={"name": "Trip 2", "kind": "list",
                                         "template": saved["id"]}, headers=AUTH).json()  # fmt: skip
    assert len(c.get(f"/api/tasks?project={copy['key']}", headers=AUTH).json()) == len(ts)
    assert c.delete("/api/list-templates/builtin-packing", headers=AUTH).status_code == 400
    assert c.delete(f"/api/list-templates/{saved['id']}", headers=AUTH).status_code == 204

    text, err = mcp.call("create_project", name="Shop", template="builtin-groceries")
    assert not err and "Created the list Shop" in text and "8 task(s)" in text
    text, err = mcp.call("uncheck_list", project=trip["key"])
    assert not err and "Unchecked 0" in text
    text, err = mcp.call("list_list_templates")
    assert not err and "builtin-moving" in text
