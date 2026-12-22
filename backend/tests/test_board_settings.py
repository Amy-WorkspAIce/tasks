"""Board settings (AMY-117): hidden columns and other view options, a project default and
each person's own."""

from tests.conftest import AUTH
from tests.test_accounts import app_client, sign_in  # noqa: F401


def test_hidden_columns_leave_the_board_only(client):
    c = client
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=AUTH)
    t = c.post("/api/tasks", json={"project": "WEB", "title": "Shipped"}, headers=AUTH).json()
    c.post(f"/api/tasks/{t['key']}/complete", headers=AUTH)

    r = c.put("/api/projects/WEB/board-settings", json={"settings": {"hidden": ["Done"]}},
              headers=AUTH)  # fmt: skip
    assert r.status_code == 200, r.text
    assert r.json()["mine"] == {"hidden": ["done"]}
    assert r.json()["effective"]["hidden"] == ["done"] and r.json()["default"] == {}
    found = c.get("/api/tasks?project=WEB&include_done=true", headers=AUTH).json()
    assert [x["key"] for x in found] == [t["key"]]
    assert c.get("/api/search?q=Shipped", headers=AUTH).status_code == 200

    bad = [{"hidden": ["Nope"]}, {"colour": "red"}, {"group": "moon"}, {"done_days": 900},
           {"hidden": ["To do", "In progress", "In review", "Done"]}]  # fmt: skip
    for settings in bad:
        r = c.put("/api/projects/WEB/board-settings", json={"settings": settings}, headers=AUTH)
        assert r.status_code == 400, settings

    r = c.put("/api/projects/WEB/board-settings", json={"settings": None}, headers=AUTH)
    assert r.json()["mine"] is None and r.json()["effective"]["hidden"] == []


def test_my_settings_override_the_project_default(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")
    sam = sign_in(c, "sam")
    c.post("/api/projects", json={"key": "OPS", "name": "Ops"}, headers=alex)
    c.put("/api/shares/project/OPS", json={"username": "sam", "role": "editor"}, headers=alex)

    r = c.put("/api/projects/OPS/board-settings",
              json={"which": "default", "settings": {"hidden": ["Done"], "compact": True}},
              headers=alex)  # fmt: skip
    assert r.status_code == 200, r.text
    view = c.get("/api/projects/OPS/board-settings", headers=sam).json()
    assert view["effective"]["hidden"] == ["done"] and view["effective"]["compact"] is True
    assert view["can_set_default"] is False

    r = c.put("/api/projects/OPS/board-settings",
              json={"which": "default", "settings": {"hidden": []}}, headers=sam)  # fmt: skip
    assert r.status_code == 403
    r = c.put("/api/projects/OPS/board-settings", json={"settings": {"hidden": []}}, headers=sam)
    assert r.json()["effective"]["hidden"] == [] and r.json()["effective"]["compact"] is True
    assert c.get("/api/projects/OPS/board-settings", headers=alex).json()["effective"][
        "hidden"
    ] == ["done"]
    assert c.get("/api/projects/OPS", headers=sam).json()["board"]["hidden"] == ["done"]
    r = c.patch("/api/projects/OPS", json={"board": {"done_days": 3}}, headers=alex)
    assert r.json()["board"] == {"done_days": 3}
    assert c.patch("/api/projects/OPS", json={"board": {}}, headers=sam).status_code == 403


def test_amy_sets_the_default(mcp, client):
    client.post("/api/projects", json={"key": "AMY", "name": "Amy"}, headers=AUTH)
    text, err = mcp.call("update_project", project="AMY", board={"hidden": ["Done"]})
    assert not err and "hides Done" in text
    view = client.get("/api/projects/AMY/board-settings", headers=AUTH).json()
    assert view["default"] == {"hidden": ["done"]}


def test_blocked_by_a_reason_or_a_task(client):
    c = client
    c.post("/api/projects", json={"key": "BLK", "name": "Blocked"}, headers=AUTH)
    a = c.post("/api/tasks", json={"project": "BLK", "title": "Waits"}, headers=AUTH).json()
    b = c.post("/api/tasks", json={"project": "BLK", "title": "First"}, headers=AUTH).json()
    assert a["blocked"] is False

    r = c.patch(f"/api/tasks/{a['key']}", json={"blocked_reason": "  Waiting on   the vendor "},
                headers=AUTH)  # fmt: skip
    assert r.json()["blocked"] is True and r.json()["blocked_reason"] == "Waiting on the vendor"
    assert r.json()["status"] == "todo"
    blocked = c.get("/api/tasks?project=BLK&blocked=true", headers=AUTH).json()
    assert [x["key"] for x in blocked] == [a["key"]]

    r = c.patch(f"/api/tasks/{a['key']}", json={"blocked_reason": ""}, headers=AUTH)
    assert r.json()["blocked"] is False and r.json()["blocked_reason"] is None

    c.post(f"/api/tasks/{a['key']}/relations", json={"relation": "blocked_by", "other": b["key"]},
           headers=AUTH)  # fmt: skip
    assert c.get(f"/api/tasks/{a['key']}", headers=AUTH).json()["blocked"] is True
    c.post(f"/api/tasks/{b['key']}/complete", headers=AUTH)
    assert c.get(f"/api/tasks/{a['key']}", headers=AUTH).json()["blocked"] is False

    r = c.put("/api/projects/BLK/board-settings", json={"settings": {"blocked_column": False}},
              headers=AUTH)  # fmt: skip
    assert r.json()["effective"]["blocked_column"] is False
    r = c.put("/api/projects/BLK/board-settings", json={"settings": None}, headers=AUTH)
    assert r.json()["effective"]["blocked_column"] is True


def test_empty_groups_are_hidden_by_default(client):
    c = client
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=AUTH)
    eff = c.get("/api/projects/WEB/board-settings", headers=AUTH).json()["effective"]
    assert eff["hide_empty"] is True and eff["hide_empty_columns"] is False

    r = c.put("/api/projects/WEB/board-settings",
              json={"settings": {"group": "epic", "hidden": ["Done"], "hide_empty": False,
                                 "hide_empty_columns": 1}}, headers=AUTH)  # fmt: skip
    assert r.status_code == 200, r.text
    eff = r.json()["effective"]
    assert eff["hide_empty"] is False and eff["hide_empty_columns"] is True
    assert eff["group"] == "epic" and eff["hidden"] == ["done"]
