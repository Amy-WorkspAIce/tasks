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


def test_list_names_on_rows_and_in_notifications(client):
    from app.push import describe

    c = client
    c.post("/api/projects", json={"name": "Groceries", "kind": "list"}, headers=AUTH)
    c.post("/api/projects", json={"key": "WEB", "name": "Website"}, headers=AUTH)
    milk = add(c, project="GROC", title="Milk")
    fix = add(c, project="WEB", title="Fix login")
    assert milk["project_name"] == "Groceries" and milk["project_kind"] == "list"
    found = c.get("/api/search", params={"q": "milk"}, headers=AUTH).json()["tasks"]
    assert found[0]["project_name"] == "Groceries"
    view = c.get("/api/find", params={"q": "fix"}, headers=AUTH).json()["tasks"]
    assert view[0]["project_name"] == "Website"

    c.post(f"/api/tasks/{milk['key']}/complete", headers=AUTH)
    c.post(f"/api/tasks/{fix['key']}/complete", headers=AUTH)
    events = c.get("/api/activity", params={"types": "task.completed"}, headers=AUTH).json()
    names = [describe(e)[0] for e in events["events"]]
    assert "Milk · Groceries" in names and f"{fix['key']}: Fix login" in names


def test_your_own_order_in_today(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    from tests.test_accounts import SECRET, sign_in

    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    with TestClient(create_app(settings)) as c:
        alex, bob = sign_in(c, "alex", "admin"), sign_in(c, "bob")
        party = c.post("/api/projects", json={"name": "Party", "kind": "list"}, headers=alex)
        key = party.json()["key"]
        c.put(f"/api/shares/project/{key}", json={"username": "bob", "role": "editor"},
              headers=alex)  # fmt: skip
        a, b, d = (add_as(c, alex, project=key, title=x, due=day(0)) for x in "ABC")
        cake = add_as(c, alex, project=key, title="Cake")

        def today(who):
            groups = c.get("/api/views/today", headers=who).json()["groups"]
            return {g["id"]: [t["title"] for t in g["tasks"]] for g in groups}

        base = today(alex)["today"]
        assert base == today(bob)["today"] and sorted(base) == ["A", "B", "C"]
        theirs = [x for x in base if x != "A"]
        theirs.insert(theirs.index("B") + 1, "A")
        ours = ["A"] + [x for x in base if x != "A"]
        put = c.put(f"/api/tasks/{a['key']}/plan", json={"day": "today", "after": ""},
                    headers=alex)  # fmt: skip
        assert put.status_code == 200 and put.json()["plan"]["day"] == day(0)
        c.put(f"/api/tasks/{a['key']}/plan", json={"day": "today", "after": b["key"]},
              headers=bob)  # fmt: skip
        assert today(alex)["today"] == ours
        assert today(bob)["today"] == theirs and ours != theirs

        c.put(f"/api/tasks/{cake['key']}/plan", json={"day": "today", "after": d["key"]},
              headers=alex)  # fmt: skip
        ours.insert(ours.index("C") + 1, "Cake")
        assert today(alex)["today"] == ours
        assert "Cake" not in today(bob)["today"]
        rows = c.get("/api/views/today", headers=alex).json()["groups"][1]["tasks"]
        assert {t["title"]: t["plan"] for t in rows}["B"] is None

        c.put(f"/api/tasks/{a['key']}/plan", json={"day": "today", "evening": True, "after": ""},
              headers=alex)  # fmt: skip
        assert today(alex)["evening"] == ["A"]
        assert today(alex)["today"] == [x for x in ours if x != "A"]
        bad = c.put(f"/api/tasks/{b['key']}/plan", json={"day": "today", "after": "NOPE-9"},
                    headers=alex)  # fmt: skip
        assert bad.status_code in (400, 404)


def add_as(c, who, **body):
    r = c.post("/api/tasks", json=body, headers=who)
    assert r.status_code == 201, r.text
    return r.json()


def test_sorting_and_grouping_filters(client, mcp):
    c = client
    c.post("/api/projects", json={"name": "Home", "kind": "list"}, headers=AUTH)
    c.post("/api/projects", json={"key": "WEB", "name": "Website"}, headers=AUTH)
    add(c, project="HOME", title="Rent", due=day(2), priority="low")
    add(c, project="HOME", title="Bins", due=day(1))
    add(c, project="WEB", title="Login", priority="urgent")

    f = c.get("/api/find", params={"q": "", "sort": "due"}, headers=AUTH).json()
    assert [t["title"] for t in f["tasks"] if t["title"] in ("Rent", "Bins", "Login")] == [
        "Bins", "Rent", "Login"]  # fmt: skip
    f = c.get("/api/find", params={"q": "sort:priority & group:list"}, headers=AUTH).json()
    assert f["sort"] == "priority" and f["group"] == "list" and "sorted by priority" in f[
        "description"]  # fmt: skip
    names = {g["name"] for g in f["groups"]}
    assert {"Home", "Website"} <= names
    assert c.get("/api/find", params={"q": "sort:colour"}, headers=AUTH).status_code == 400
    assert c.get("/api/find", params={"q": "a", "group": "x"}, headers=AUTH).status_code == 400

    saved = c.post("/api/filters", json={"name": "Home", "query": "list:home", "sort": "title",
                                         "group": "due"}, headers=AUTH).json()  # fmt: skip
    assert saved["sort"] == "title" and saved["group"] == "due" and saved["count"] == 2
    plain = c.post("/api/filters", json={"name": "Home 2", "query": "list:home"},
                   headers=AUTH).json()  # fmt: skip
    assert plain["count"] == saved["count"] and plain["sort"] == ""
    ch = c.patch(f"/api/filters/{saved['id']}", json={"group": ""}, headers=AUTH).json()
    assert ch["group"] == "" and ch["sort"] == "title"
    assert (
        c.patch(f"/api/filters/{saved['id']}", json={"sort": "x"}, headers=AUTH).status_code == 400
    )

    text, err = mcp.call("find_tasks", query="list:home", sort="title")
    assert not err and text.index("Bins") < text.index("Rent")
    text, err = mcp.call("find_tasks", query="list:home", sort="due", group="priority")
    assert not err and "Low:" in text and "No priority:" in text
