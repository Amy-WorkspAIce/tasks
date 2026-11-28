"""The web API: projects, tasks, the board, sprints, notes, quick add, trash."""

import datetime as dt

from app import quick
from tests.conftest import AUTH


def post(client, path, body=None, **kw):
    return client.post(path, headers=AUTH, json=body or {}, **kw)


def patch(client, path, body):
    return client.patch(path, headers=AUTH, json=body)


def get(client, path):
    return client.get(path, headers=AUTH)


def test_default_project_and_key(client):
    ps = get(client, "/api/projects").json()
    assert [(p["key"], p["name"]) for p in ps] == [("ME", "My tasks")]
    assert [s["name"] for s in ps[0]["statuses"]] == ["To do", "In progress", "In review", "Done"]
    assert client.get("/api/projects").status_code == 401

    web = post(client, "/api/projects", {"key": "web", "name": "Website"})
    assert web.status_code == 201 and web.json()["key"] == "WEB"
    assert post(client, "/api/projects", {"key": "WEB"}).status_code == 400
    assert post(client, "/api/projects", {"key": "1X"}).status_code == 400


def test_tasks_board_and_activity(client):
    post(client, "/api/projects", {"key": "WEB", "name": "Website"})
    a = post(client, "/api/tasks", {"project": "WEB", "title": "Design header", "priority": "high",
                                    "labels": ["#UI", "ui", "design"], "due": "2030-01-05"}).json()  # fmt: skip
    b = post(client, "/api/tasks", {"project": "WEB", "title": "Write copy"}).json()
    c = post(
        client, "/api/tasks", {"project": "WEB", "title": "Ship it", "status": "In progress"}
    ).json()
    assert (a["key"], b["key"], c["key"]) == ("WEB-1", "WEB-2", "WEB-3")
    assert a["labels"] == ["ui", "design"] and a["status"] == "todo" and c["status"] == "doing"

    # New tasks go to the top of their column; moving places them after another.
    todo = get(client, "/api/tasks?project=WEB&status=todo").json()
    assert [t["key"] for t in todo] == ["WEB-2", "WEB-1"]
    moved = post(client, "/api/tasks/WEB-2/move", {"status": "todo", "after": "WEB-1"}).json()
    assert moved["status"] == "todo"
    assert [t["key"] for t in get(client, "/api/tasks?project=WEB&status=todo").json()] == [
        "WEB-1",
        "WEB-2",
    ]
    post(client, "/api/tasks/web-2/move", {"status": "doing", "after": None})
    assert [t["key"] for t in get(client, "/api/tasks?project=WEB&status=doing").json()] == [
        "WEB-2",
        "WEB-3",
    ]

    # Done sets done_at; reopening clears it.
    done = post(client, "/api/tasks/WEB-1/complete").json()
    assert done["status"] == "done" and done["done_at"]
    assert post(client, "/api/tasks/WEB-1/complete?done=false").json()["done_at"] is None
    assert len(get(client, "/api/tasks?project=WEB&include_done=false").json()) == 3

    detail = patch(client, "/api/tasks/WEB-1", {"assignee": "Amy", "checklist": [
        {"text": "Sketch"}, "Review", {"text": " "}]}).json()  # fmt: skip
    assert detail["assignee"] == "amy" and detail["checklist"] == [
        {"text": "Sketch", "done": False}, {"text": "Review", "done": False}]  # fmt: skip
    fields = [a["field"] for a in detail["activity"]]
    assert fields[:2] == ["assignee", "checklist"] or set(fields[:2]) == {"assignee", "checklist"}
    assert "status" in fields and fields[-1] == "created"

    # Subtasks, and no loops.
    sub = post(
        client, "/api/tasks", {"project": "WEB", "title": "Logo", "parent_id": "WEB-1"}
    ).json()
    assert get(client, "/api/tasks/WEB-1").json()["children"][0]["key"] == sub["key"]
    assert patch(client, "/api/tasks/WEB-1", {"parent_id": sub["key"]}).status_code == 400

    # Comments.
    assert post(client, "/api/tasks/WEB-1/comments", {"body": "Looks good"}).status_code == 201
    assert get(client, "/api/tasks/WEB-1").json()["comments"][0]["body"] == "Looks good"

    # Mistakes.
    assert (
        patch(client, "/api/tasks/WEB-1", {"status": "Blocked"})
        .json()["detail"]
        .startswith('No status "Blocked"')
    )
    assert patch(client, "/api/tasks/WEB-1", {"due": "soon"}).status_code == 400
    assert patch(client, "/api/tasks/WEB-1", {"priority": "max"}).status_code == 400
    assert get(client, "/api/tasks/WEB-99").status_code == 404


def test_filters(client):
    today = dt.date.today()
    post(
        client,
        "/api/tasks",
        {
            "project": "ME",
            "title": "Late",
            "due": (today - dt.timedelta(days=2)).isoformat(),
            "assignee": "me",
        },
    )
    post(
        client,
        "/api/tasks",
        {
            "project": "ME",
            "title": "Now",
            "due": today.isoformat(),
            "assignee": "me",
            "labels": ["home"],
        },
    )
    post(
        client,
        "/api/tasks",
        {"project": "ME", "title": "Later", "due": (today + dt.timedelta(days=20)).isoformat()},
    )
    titles = lambda q: sorted(t["title"] for t in get(client, f"/api/tasks?{q}").json())  # noqa: E731
    assert titles("due=overdue") == ["Late"]
    assert titles("due=today") == ["Late", "Now"]
    assert titles("assignee=me") == ["Late", "Now"]
    assert titles("assignee=none") == ["Later"]
    assert titles("label=home") == ["Now"]
    assert titles("q=lat") == ["Late", "Later"]
    assert titles("q=me-2") == ["Now"]


def test_sprints(client):
    post(client, "/api/projects", {"key": "APP"})
    s1 = post(client, "/api/projects/APP/sprints", {"goal": "Login"}).json()
    s2 = post(client, "/api/projects/APP/sprints", {}).json()
    assert s1["name"] == "APP Sprint 1" and s2["name"] == "APP Sprint 2"
    post(client, "/api/tasks", {"project": "APP", "title": "A", "sprint_id": s1["id"]})
    post(client, "/api/tasks", {"project": "APP", "title": "B", "sprint_id": "APP Sprint 1"})
    post(client, "/api/tasks/APP-1/complete")
    started = patch(client, f"/api/sprints/{s1['id']}", {"state": "active"}).json()
    assert started["state"] == "active" and started["start"] and started["end"]
    assert patch(client, f"/api/sprints/{s2['id']}", {"state": "active"}).status_code == 400
    assert len(get(client, "/api/tasks?sprint=active").json()) == 2
    closed = patch(
        client, f"/api/sprints/{s1['id']}", {"state": "closed", "move_open_to": s2["id"]}
    ).json()
    assert closed["state"] == "closed"
    b = get(client, "/api/tasks/APP-2").json()
    assert b["sprint_id"] == s2["id"]
    assert get(client, "/api/tasks/APP-1").json()["sprint_id"] == s1["id"]  # done tasks stay
    assert [s["name"] for s in get(client, "/api/projects/APP/sprints").json()] == ["APP Sprint 2"]


def test_project_statuses(client):
    post(client, "/api/projects", {"key": "OPS"})
    post(client, "/api/tasks", {"project": "OPS", "title": "x", "status": "In review"})
    p = patch(
        client,
        "/api/projects/OPS",
        {"statuses": ["Backlog", "Doing", {"name": "Shipped", "category": "done"}]},
    ).json()
    assert [(s["id"], s["category"]) for s in p["statuses"]] == [
        ("backlog", "todo"),
        ("doing", "doing"),
        ("shipped", "done"),
    ]
    assert get(client, "/api/tasks/OPS-1").json()["status"] == "backlog"  # its status went away
    assert patch(client, "/api/projects/OPS", {"statuses": ["A", "B"]}).status_code == 400


def test_quick_add(client):
    today = dt.date(2026, 11, 27)  # a Friday
    q = quick.parse("Call the bank tomorrow !high #finance @amy +HOME", today)
    assert q == {"title": "Call the bank", "priority": "high", "labels": ["finance"], "assignee": "amy",
                 "project": "HOME", "due": "2026-11-28"}  # fmt: skip
    assert quick.parse("Pay rent friday", today)["due"] == "2026-12-04"
    assert quick.parse("Review in 3 days", today)["due"] == "2026-11-30"
    assert quick.parse("Party dec 5", today)["due"] == "2026-12-05"
    assert quick.parse("Taxes 15 apr", today)["due"] == "2027-04-15"
    assert quick.parse("Plan 2027-01-02 #a #b", today) == {
        "title": "Plan",
        "labels": ["a", "b"],
        "due": "2027-01-02",
    }
    assert quick.parse("Email bob@example.com today")["title"] == "Email bob@example.com"
    assert quick.parse("!!!")["title"] == "!!!"

    t = post(client, "/api/quick", {"text": "Buy milk today !low #errands"}).json()
    assert (
        t["key"] == "ME-1"
        and t["assignee"] == "me"
        and t["priority"] == "low"
        and t["labels"] == ["errands"]
    )
    assert post(client, "/api/quick", {"text": "x +NOPE"}).status_code == 404


def test_notes(client):
    n = post(client, "/api/notes", {"title": "Ideas", "body": "See ME-1"}).json()
    p = patch(client, f"/api/notes/{n['id']}", {"body": "See ME-1 and ME-2", "pinned": True}).json()
    assert p["version"] == 2 and p["pinned"]
    assert len(get(client, f"/api/notes/{n['id']}/revisions").json()) == 1  # quick edits coalesce
    assert [x["title"] for x in get(client, "/api/notes?q=ME-2").json()] == ["Ideas"]
    found = get(client, "/api/search?q=ideas").json()
    assert found["notes"][0]["id"] == n["id"]

    post(client, "/api/tasks", {"project": "ME", "title": "Gone"})
    assert client.delete("/api/tasks/ME-1", headers=AUTH).status_code == 204
    assert client.delete(f"/api/notes/{n['id']}", headers=AUTH).status_code == 204
    trash = get(client, "/api/trash").json()
    assert [t["key"] for t in trash["tasks"]] == ["ME-1"] and trash["notes"][0]["id"] == n["id"]
    assert post(client, f"/api/tasks/{trash['tasks'][0]['id']}/restore").status_code == 200
    assert post(client, f"/api/notes/{n['id']}/restore").status_code == 200
    assert get(client, "/api/trash").json() == {"tasks": [], "notes": []}
