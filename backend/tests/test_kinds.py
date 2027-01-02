"""Lists and projects: one model, two faces (AMY-90)."""

import sqlite3

from app.db import Database
from tests.conftest import AUTH


def test_a_list_and_switching_faces(client):
    c = client
    me = c.get("/api/projects/ME", headers=AUTH).json()
    assert me["kind"] == "list" and me["name"] == "Inbox"

    g = c.post("/api/projects", json={"name": "Groceries", "kind": "list"}, headers=AUTH).json()
    assert g["key"] == "GROC" and g["kind"] == "list"
    again = c.post("/api/projects", json={"name": "Groceries", "kind": "list"}, headers=AUTH)
    assert again.json()["key"] == "GROC2"
    bad = c.post("/api/projects", json={"name": "X", "kind": "pile"}, headers=AUTH)
    assert bad.status_code == 400

    t = c.post("/api/tasks", json={"project": "GROC", "title": "Milk"}, headers=AUTH).json()
    assert t["project_kind"] == "list"
    c.post(f"/api/tasks/{t['key']}/move", json={"status": "doing"}, headers=AUTH)

    p = c.patch("/api/projects/GROC", json={"kind": "project"}, headers=AUTH).json()
    assert p["kind"] == "project"
    t2 = c.get(f"/api/tasks/{t['key']}", headers=AUTH).json()
    assert t2["status"] == "doing" and t2["project_kind"] == "project"
    back = c.patch("/api/projects/GROC", json={"kind": "list"}, headers=AUTH).json()
    assert back["kind"] == "list" and back["statuses"] == p["statuses"]
    assert c.patch("/api/projects/GROC", json={"kind": "x"}, headers=AUTH).status_code == 400
    assert (
        c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=AUTH).json()["kind"]
        == "project"
    )


def test_old_personal_projects_become_lists(tmp_path):
    path = tmp_path / "old.db"
    Database(path)
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE projects DROP COLUMN kind")
        for key, personal in (("ME", 1), ("WEB", 0)):
            db.execute(
                "INSERT INTO projects (id, key, name, statuses, created_at, updated_at, personal) "
                "VALUES (?, ?, ?, '[]', 0, 0, ?)",
                (key.lower(), key, key, personal),
            )
    fresh = Database(path)
    assert fresh.project("ME")["kind"] == "list"
    assert fresh.project("WEB")["kind"] == "project"


def test_amy_makes_and_switches_lists(client, mcp):
    text, err = mcp.call("create_project", name="Errands", kind="list")
    assert not err and "Created the list Errands (key ERRA)" in text
    text, err = mcp.call("list_projects")
    assert not err and "ERRA: Errands (a list)" in text
    text, err = mcp.call("update_project", project="ERRA", kind="project")
    assert not err and "Updated project ERRA" in text
    assert client.get("/api/projects/ERRA", headers=AUTH).json()["kind"] == "project"


def test_a_link_with_a_broken_port_is_just_a_link():
    from app.service import link_kind

    assert link_kind("http://192.168.50.132:8510./w/abc") == "link"
    assert link_kind("http://192.168.50.132:8510/w/abc") == "sheets"
