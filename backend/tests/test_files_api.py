"""The files API for Home (ADR-0017): notes, with projects as folders."""

import time

from app.access import sign_token
from tests.test_accounts import SECRET, app_client, sign_in  # noqa: F401


def access(name: str, role: str = "member") -> dict:
    now = int(time.time())
    claims = {"v": 1, "kind": "access", "aud": "tasks", "sub": name, "name": name, "role": role,
              "iat": now, "exp": now + 300}  # fmt: skip
    return {"Authorization": f"Bearer {sign_token(SECRET, claims)}"}


def test_notes_as_files(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")
    bob = sign_in(c, "bob")
    c.post("/api/projects", json={"key": "AMY", "name": "Amy"}, headers=alex)
    n = c.post("/api/notes", json={"title": "Plan", "project": "AMY"}, headers=alex).json()
    c.post("/api/notes", json={"title": "Bob's"}, headers=bob)
    c.post("/api/notes", json={"title": "agenda 10"}, headers=alex)
    c.post("/api/notes", json={"title": "Agenda 9"}, headers=alex)
    by_name = c.get("/api/files?sort=name", headers=access("alex", "admin")).json()
    assert [i["name"] for i in by_name["items"]] == ["Agenda 9", "agenda 10", "Plan"]
    assert by_name["sort"] == "name"

    got = c.get("/api/files", headers=access("alex", "admin")).json()
    assert got["app"] == "Tasks"
    item = next(i for i in got["items"] if i["name"] == "Plan")
    assert item["path"] == "Amy" and item["open"] == f"/notes/{n['id']}" and item["kind"] == "note"
    assert all(i["name"] != "Bob's" for i in got["items"])
    assert [i["name"] for i in c.get("/api/files", headers=access("bob")).json()["items"]] == [
        "Bob's"
    ]
    assert (
        c.patch(f"/api/files/{n['id']}", headers=access("bob"), json={"name": "x"}).status_code
        == 404
    )
    assert [
        i["name"]
        for i in c.get("/api/files?folder=AMY", headers=access("alex", "admin")).json()["items"]
    ] == ["Plan"]
    r = c.patch(
        f"/api/files/{n['id']}",
        headers=access("alex", "admin"),
        json={"name": "Plan 2", "folder": ""},
    )
    assert r.status_code == 200 and r.json()["name"] == "Plan 2" and r.json()["folder"] is None
    assert c.delete(f"/api/files/{n['id']}", headers=access("alex", "admin")).status_code == 204
    assert all(
        i["id"] != n["id"]
        for i in c.get("/api/files", headers=access("alex", "admin")).json()["items"]
    )


def test_task_attachments_are_files_marked_with_their_task(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")
    sign_in(c, "bob")
    c.post("/api/projects", json={"key": "AMY", "name": "Amy"}, headers=alex)
    key = c.post("/api/tasks", json={"title": "Fix sign-in", "project": "AMY"},
                 headers=alex).json()["key"]  # fmt: skip
    r = c.post(f"/api/tasks/{key}/attachments", headers=alex,
               files={"file": ("spec.pdf", b"%PDF-1.4 x", "application/pdf")})  # fmt: skip
    assert r.status_code == 201, r.text

    got = c.get("/api/files?q=spec", headers=access("alex", "admin")).json()["items"]
    assert len(got) == 1
    f = got[0]
    assert f["kind"] == "file" and f["name"] == "spec.pdf" and f["path"] == "Amy"
    assert f["attached_to"] == {"id": key, "title": "Fix sign-in", "open": f"/browse/{key}"}
    assert f["open"] == f"/browse/{key}"
    assert (
        c.get("/api/files?sort=name", headers=access("alex", "admin")).json()["items"][0]["name"]
        == "spec.pdf"
    )
    assert c.get("/api/files?q=spec", headers=access("bob")).json()["items"] == []
    r = c.delete(f"/api/files/{f['id']}", headers=access("alex", "admin"))
    assert r.status_code == 400 and "on their task" in r.json()["detail"]

    c.delete(f"/api/tasks/{key}", headers=alex)
    assert c.get("/api/files?q=spec", headers=access("alex", "admin")).json()["items"] == []


def test_new_menu_makes_tasks_and_notes(app_client):  # noqa: F811
    c = app_client
    sign_in(c, "alex", "admin")
    h = access("alex", "admin")
    assert c.get("/api/create", headers=h).json() == {"kinds": ["task", "note"]}
    r = c.post(
        "/api/create/task", headers=h, json={"title": "Pay rent !high", "when": "2027-02-01"}
    )
    assert r.status_code == 201, r.text
    made = r.json()
    assert made["open"] == f"/browse/{made['id']}" and made["title"] == "Pay rent"
    task = c.get(f"/api/tasks/{made['id']}", headers=h).json()
    assert task["priority"] == "high" and task["due"] == "2027-02-01"
    note = c.post("/api/create/note", headers=h, json={"title": "Ideas", "text": "one"}).json()
    assert note["open"].startswith("/notes/") and note["title"] == "Ideas"
    assert c.post("/api/create/deck", headers=h, json={}).status_code == 404
