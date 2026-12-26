"""Many new tasks in one call (AMY-250): epics with their stories, all or nothing."""

from tests.conftest import AUTH
from tests.test_service_keys import project

BOARD = [
    {"ref": "e1", "title": "Accounts", "type": "epic"},
    {"ref": "s1", "title": "Sign up", "type": "story", "parent": "e1", "section": "Now"},
    {
        "ref": "s2",
        "title": "Sign in",
        "type": "story",
        "parent": "e1",
        "relations": [{"relation": "blocked_by", "task": "s1"}],
    },
    {"title": "Email check", "parent": "s1", "priority": "high"},
]


def batch(c, tasks, **kw):
    return c.post("/api/tasks/batch", json={"tasks": tasks, **kw}, headers=AUTH)


def test_a_board_loads_in_one_call_with_parents_by_ref(client):
    c = client
    project(c, "GGN")
    r = batch(c, BOARD, project="GGN", dry_run=True)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] and not out["saved"]
    assert [t["key"] for t in out["tasks"]] == ["GGN-1", "GGN-2", "GGN-3", "GGN-4"]
    assert out["tasks"][3]["parent"] == "GGN-2"
    assert c.get("/api/tasks?project=GGN", headers=AUTH).json() == []

    r = batch(c, BOARD, project="GGN")
    assert r.status_code == 201, r.text
    keys = [t["key"] for t in r.json()["tasks"]]
    assert keys == ["GGN-1", "GGN-2", "GGN-3", "GGN-4"]
    sign_up = c.get("/api/tasks/GGN-2", headers=AUTH).json()
    assert sign_up["parent_key"] == "GGN-1" and sign_up["section_id"]
    email = c.get("/api/tasks/GGN-4", headers=AUTH).json()
    assert email["parent_key"] == "GGN-2" and email["section_id"] == sign_up["section_id"]
    sign_in = c.get("/api/tasks/GGN-3", headers=AUTH).json()
    assert any("GGN-2" in str(rel) for rel in sign_in.get("relations", [])), sign_in.get(
        "relations"
    )
    listed = [t["key"] for t in c.get("/api/tasks?project=GGN", headers=AUTH).json()]
    assert sorted(listed) == keys
    r = batch(c, [{"title": "Later", "parent": "GGN-1"}], project="GGN")
    assert r.status_code == 201 and r.json()["tasks"][0]["key"] == "GGN-5"


def test_every_problem_is_reported_and_nothing_is_saved(client):
    c = client
    project(c, "GGN")
    bad = [
        {"ref": "a", "title": "Fine"},
        {"ref": "a", "title": "Same ref"},
        {"title": "", "parent": "a"},
        {"title": "Orphan", "parent": "nope"},
        {"title": "Wrong status", "status": "Blocked"},
        {"title": "Odd", "colour": "red"},
        {"title": "Elsewhere", "project": "ZZ"},
        {"ref": "x", "title": "Loop 1", "parent": "y"},
        {"ref": "y", "title": "Loop 2", "parent": "x"},
        {"title": "Self", "ref": "me", "relations": [{"relation": "blocks", "task": "me"}]},
    ]
    r = batch(c, bad, project="GGN")
    assert r.status_code == 422, r.text
    out = r.json()
    assert not out["saved"]
    where = {p["index"] for p in out["problems"]}
    assert {1, 2, 3, 4, 5, 6, 7, 8, 9} <= where and 0 not in where
    text = " ".join(p["error"] for p in out["problems"])
    assert "used twice" in text and "No status" in text and "colour" in text
    assert "loop" in text and "No project" in text and "itself" in text
    assert c.get("/api/tasks?project=GGN", headers=AUTH).json() == []
    assert batch(c, [{"title": "x"}] * 501, project="GGN").status_code == 400


def test_a_parent_must_be_in_the_same_project(client):
    c = client
    project(c, "GGN")
    project(c, "WEB")
    r = batch(
        c,
        [
            {"ref": "e", "title": "Epic", "type": "epic", "project": "WEB"},
            {"title": "Story", "parent": "e", "project": "GGN"},
        ],
    )
    assert r.status_code == 422 and "is in WEB" in r.json()["problems"][0]["error"]


def test_amy_creates_a_board_all_or_nothing(client, mcp):
    project(client, "GGN")
    text, err = mcp.call("create_tasks", project="GGN", dry_run=True, tasks=BOARD)
    assert not err and "nothing was created yet" in text and "GGN-4 Email check" in text
    text, err = mcp.call(
        "create_tasks", project="GGN", tasks=[{"title": "ok"}, {"title": "x", "status": "Blocked"}]
    )
    assert err and "Nothing was created" in text and "item 2" in text
    assert client.get("/api/tasks?project=GGN", headers=AUTH).json() == []
    text, err = mcp.call("create_tasks", project="GGN", tasks=BOARD)
    assert not err and "Created 4 task(s)" in text
