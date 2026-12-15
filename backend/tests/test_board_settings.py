"""Board settings (AMY-117): hidden columns and other view options, a project default and
each person's own."""

from tests.conftest import AUTH
from tests.test_accounts import app_client, sign_in  # noqa: F401 - fixture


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
    # The task is still found everywhere else.
    found = c.get("/api/tasks?project=WEB&include_done=true", headers=AUTH).json()
    assert [x["key"] for x in found] == [t["key"]]
    assert c.get("/api/search?q=Shipped", headers=AUTH).status_code == 200

    # Checked: unknown columns and options, and hiding everything.
    bad = [{"hidden": ["Nope"]}, {"colour": "red"}, {"group": "moon"}, {"done_days": 900},
           {"hidden": ["To do", "In progress", "In review", "Done"]}]  # fmt: skip
    for settings in bad:
        r = c.put("/api/projects/WEB/board-settings", json={"settings": settings}, headers=AUTH)
        assert r.status_code == 400, settings

    # Back to the default.
    r = c.put("/api/projects/WEB/board-settings", json={"settings": None}, headers=AUTH)
    assert r.json()["mine"] is None and r.json()["effective"]["hidden"] == []


def test_my_settings_override_the_project_default(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")  # claims the data, owns new projects
    sam = sign_in(c, "sam")
    c.post("/api/projects", json={"key": "OPS", "name": "Ops"}, headers=alex)
    c.put("/api/shares/project/OPS", json={"username": "sam", "role": "editor"}, headers=alex)

    # The owner sets the default: everyone gets it.
    r = c.put("/api/projects/OPS/board-settings",
              json={"which": "default", "settings": {"hidden": ["Done"], "compact": True}},
              headers=alex)  # fmt: skip
    assert r.status_code == 200, r.text
    view = c.get("/api/projects/OPS/board-settings", headers=sam).json()
    assert view["effective"]["hidden"] == ["done"] and view["effective"]["compact"] is True
    assert view["can_set_default"] is False

    # Sam can't change the default, but keeps their own view.
    r = c.put("/api/projects/OPS/board-settings",
              json={"which": "default", "settings": {"hidden": []}}, headers=sam)  # fmt: skip
    assert r.status_code == 403
    r = c.put("/api/projects/OPS/board-settings", json={"settings": {"hidden": []}}, headers=sam)
    assert r.json()["effective"]["hidden"] == [] and r.json()["effective"]["compact"] is True
    # Alex's own view still follows the default.
    assert c.get("/api/projects/OPS/board-settings", headers=alex).json()["effective"][
        "hidden"
    ] == ["done"]
    # The default also comes with the project, and through PATCH.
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
