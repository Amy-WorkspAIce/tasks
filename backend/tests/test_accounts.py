"""Accounts (sign-in through the hub) and sharing projects, tasks and notes."""

import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app.access import sign_token
from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH, Mcp

SECRET = "hub-secret-for-tests"


def token(name: str, role: str = "member", **over) -> str:
    now = int(time.time())
    claims = {"v": 1, "aud": "tasks", "sub": f"id-{name}", "name": name, "role": role,
              "iat": now, "exp": now + 120, "jti": uuid.uuid4().hex, **over}  # fmt: skip
    return sign_token(over.pop("secret", SECRET), claims)


@pytest.fixture
def app_client(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    with TestClient(create_app(settings)) as c:
        yield c


def sign_in(c: TestClient, name: str, role: str = "member") -> dict:
    r = c.post("/api/auth/hub", json={"token": token(name, role)})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['session']}"}


def test_sign_in_checks_the_token(app_client, tmp_path):
    c = app_client
    bad = token("alex")[:-3] + "AAA"
    assert c.post("/api/auth/hub", json={"token": bad}).status_code == 401
    assert c.post("/api/auth/hub", json={"token": token("alex", aud="docs")}).status_code == 401
    old = int(time.time()) - 600
    assert c.post("/api/auth/hub", json={"token": token("alex", exp=old)}).status_code == 401
    assert c.post("/api/auth/hub", json={"token": "nonsense"}).status_code == 401
    t = token("alex")
    assert c.post("/api/auth/hub", json={"token": t}).status_code == 200
    assert c.post("/api/auth/hub", json={"token": t}).status_code == 401  # used once only
    assert c.get("/api/me", headers={"Authorization": "Bearer tks_made_up"}).status_code == 401

    # Without the hub's secret there are no accounts: the key is the only way in.
    settings = Settings(data_dir=tmp_path / "other", api_key="k2", static_dir=tmp_path / "x")
    with TestClient(create_app(settings)) as plain:
        assert plain.post("/api/auth/hub", json={"token": token("alex")}).status_code == 400


def test_first_admin_claims_the_existing_data(app_client):
    c = app_client
    # Before accounts: the single user ("me") made a task and a note with the key.
    c.post(
        "/api/tasks", json={"project": "ME", "title": "Old task", "assignee": "me"}, headers=AUTH
    )
    c.post("/api/notes", json={"title": "Old note"}, headers=AUTH)
    c.post("/api/watches", json={"target": "ME"}, headers=AUTH)

    bob = sign_in(c, "bob")  # a member first: claims nothing
    assert c.get("/api/me", headers=AUTH).json()["owner"] is None
    assert [p["key"] for p in c.get("/api/projects", headers=bob).json()] == ["BOB"]

    alex = sign_in(c, "alex", "admin")
    me = c.get("/api/me", headers=alex).json()
    assert me["username"] == "alex" and me["owner"] == "alex" and me["personal_project"] == "ME"
    projects = c.get("/api/projects", headers=alex).json()
    assert [(p["key"], p["role"]) for p in projects] == [("ME", "owner")]
    task = c.get("/api/tasks?project=ME", headers=alex).json()[0]
    assert task["assignee"] == "alex"
    assert c.get("/api/tasks?assignee=me", headers=alex).json()[0]["title"] == "Old task"
    assert [n["title"] for n in c.get("/api/notes", headers=alex).json()] == ["Old note"]
    assert c.get("/api/projects/ME", headers=alex).json()["watching"] is True

    # Bob sees none of it; the key (Amy) sees everything, and "me" is alex for it.
    assert c.get("/api/projects/ME", headers=bob).status_code == 404
    assert c.get(f"/api/tasks/{task['key']}", headers=bob).status_code == 404
    assert c.get("/api/tasks?project=ME", headers=bob).status_code == 404
    assert c.get("/api/notes", headers=bob).json() == []
    assert c.get("/api/search?q=old", headers=bob).json() == {"tasks": [], "notes": []}
    assert {p["key"] for p in c.get("/api/projects", headers=AUTH).json()} == {"ME", "BOB"}
    made = c.post("/api/quick", json={"text": "Call the bank"}, headers=AUTH).json()
    assert made["key"].startswith("ME-") and made["assignee"] == "alex"
    mine = c.post("/api/quick", json={"text": "Bob's thing"}, headers=bob).json()
    assert mine["key"].startswith("BOB-") and mine["assignee"] == "bob"


def test_sharing_a_project(app_client):
    c = app_client
    alex, bob = sign_in(c, "alex", "admin"), sign_in(c, "bob")
    c.post("/api/projects", json={"key": "AMY", "name": "Amy"}, headers=alex)
    t = c.post("/api/tasks", json={"project": "AMY", "title": "Build sharing"}, headers=alex).json()

    assert c.get("/api/projects/AMY", headers=bob).status_code == 404
    r = c.put("/api/shares/project/AMY", json={"username": "bob", "role": "viewer"}, headers=alex)
    assert r.status_code == 200 and r.json()["shares"][0]["username"] == "bob"
    assert {p["key"]: p["role"] for p in c.get("/api/projects", headers=bob).json()}[
        "AMY"
    ] == "viewer"
    assert c.get(f"/api/tasks/{t['key']}", headers=bob).json()["role"] == "viewer"
    # A viewer reads but doesn't change.
    assert c.patch(f"/api/tasks/{t['key']}", json={"title": "x"}, headers=bob).status_code == 403
    assert (
        c.post("/api/tasks", json={"project": "AMY", "title": "x"}, headers=bob).status_code == 403
    )
    assert (
        c.post(f"/api/tasks/{t['key']}/comments", json={"body": "hi"}, headers=bob).status_code
        == 403
    )
    # An editor changes tasks, but only the owner renames, archives or shares.
    c.put("/api/shares/project/AMY", json={"username": "bob", "role": "editor"}, headers=alex)
    assert (
        c.patch(f"/api/tasks/{t['key']}", json={"assignee": "bob"}, headers=bob).status_code == 200
    )
    assert (
        c.post("/api/tasks", json={"project": "AMY", "title": "Bob's"}, headers=bob).status_code
        == 201
    )
    assert c.patch("/api/projects/AMY", json={"name": "Mine now"}, headers=bob).status_code == 403
    r = c.put("/api/shares/project/AMY", json={"username": "carol", "role": "viewer"}, headers=bob)
    assert r.status_code == 403
    info = c.get("/api/shares/project/AMY", headers=bob).json()
    assert info["owner"] == "alex" and info["role"] == "editor" and info["can_share"] is False
    assert c.get("/api/shared", headers=bob).json()["projects"][0]["key"] == "AMY"

    # Unsharing takes it away again.
    c.delete("/api/shares/project/AMY?username=bob", headers=alex)
    assert c.get("/api/projects/AMY", headers=bob).status_code == 404
    assert all(x["project_id"] != t["project_id"] for x in c.get("/api/tasks", headers=bob).json())

    # Everyone signed in.
    carol = sign_in(c, "carol")
    c.put("/api/shares/project/AMY", json={"username": "everyone", "role": "viewer"}, headers=alex)
    assert c.get("/api/projects/AMY", headers=carol).status_code == 200


def test_sharing_one_task(app_client):
    c = app_client
    alex, carol = sign_in(c, "alex", "admin"), sign_in(c, "carol")
    c.post("/api/projects", json={"key": "WEB", "name": "Website"}, headers=alex)
    a = c.post("/api/tasks", json={"project": "WEB", "title": "Shared one"}, headers=alex).json()
    c.post("/api/tasks", json={"project": "WEB", "title": "Private one"}, headers=alex)
    c.put(
        f"/api/shares/task/{a['key']}", json={"username": "carol", "role": "editor"}, headers=alex
    )

    assert c.get(f"/api/tasks/{a['key']}", headers=carol).json()["role"] == "editor"
    # She sees the project's name and columns, but only her task in it.
    assert c.get("/api/projects/WEB", headers=carol).json()["role"] == "guest"
    assert [x["title"] for x in c.get("/api/tasks?project=WEB", headers=carol).json()] == [
        "Shared one"
    ]
    assert "WEB" not in [p["key"] for p in c.get("/api/projects", headers=carol).json()]
    assert c.get("/api/projects/WEB/sprints", headers=carol).status_code == 404
    assert c.post(f"/api/tasks/{a['key']}/complete", headers=carol).status_code == 200
    assert (
        c.post("/api/tasks", json={"project": "WEB", "title": "x"}, headers=carol).status_code
        == 404
    )
    assert c.get("/api/shared", headers=carol).json()["tasks"][0]["key"] == a["key"]


def test_sharing_notes(app_client):
    c = app_client
    alex, bob = sign_in(c, "alex", "admin"), sign_in(c, "bob")
    n = c.post("/api/notes", json={"title": "Ideas"}, headers=alex).json()
    assert n["owner"] == "alex"
    assert c.get(f"/api/notes/{n['id']}", headers=bob).status_code == 404
    c.put(f"/api/shares/note/{n['id']}", json={"username": "bob", "role": "viewer"}, headers=alex)
    assert c.get(f"/api/notes/{n['id']}", headers=bob).json()["role"] == "viewer"
    assert c.patch(f"/api/notes/{n['id']}", json={"body": "x"}, headers=bob).status_code == 403
    assert [x["title"] for x in c.get("/api/notes", headers=bob).json()] == ["Ideas"]
    assert c.get("/api/shared", headers=bob).json()["notes"][0]["title"] == "Ideas"

    # Notes filed under a shared project come with it.
    c.post("/api/projects", json={"key": "AMY", "name": "Amy"}, headers=alex)
    pn = c.post("/api/notes", json={"title": "Plan", "project": "AMY"}, headers=alex).json()
    assert c.get(f"/api/notes/{pn['id']}", headers=bob).status_code == 404
    c.put("/api/shares/project/AMY", json={"username": "bob", "role": "editor"}, headers=alex)
    assert c.patch(f"/api/notes/{pn['id']}", json={"body": "more"}, headers=bob).status_code == 200

    # Giving a note away: the old owner keeps editing it.
    c.post(f"/api/shares/note/{n['id']}/transfer", json={"username": "bob"}, headers=alex)
    assert c.get(f"/api/notes/{n['id']}", headers=bob).json()["role"] == "owner"
    assert c.get(f"/api/notes/{n['id']}", headers=alex).json()["role"] == "editor"


def test_events_and_admin_only_parts(app_client):
    c = app_client
    alex, bob = sign_in(c, "alex", "admin"), sign_in(c, "bob")
    c.post("/api/projects", json={"key": "SEC", "name": "Secret"}, headers=alex)
    c.post("/api/tasks", json={"project": "SEC", "title": "Hidden"}, headers=alex)
    titles = [
        (e.get("task") or {}).get("title")
        for e in c.get("/api/activity", headers=bob).json()["events"]
    ]
    assert "Hidden" not in titles
    assert "Hidden" in [(e.get("task") or {}).get("title")
                        for e in c.get("/api/activity", headers=alex).json()["events"]]  # fmt: skip
    # People watch for themselves only, and only what they can see.
    assert c.post("/api/watches", json={"target": "SEC"}, headers=bob).status_code == 404
    w = c.post("/api/watches", json={"target": "BOB", "watcher": "alex"}, headers=bob).json()
    assert w["watcher"] == "bob"
    # Webhooks and app settings are for admins.
    hook = {"url": "https://hooks.example/x"}
    assert c.post("/api/webhooks", json=hook, headers=bob).status_code == 403
    assert c.put("/api/settings", json={"watch_assigned": False}, headers=bob).status_code == 403
    assert c.post("/api/webhooks", json=hook, headers=alex).status_code == 201


def test_notifications_follow_access(app_client):
    c = app_client
    alex, bob = sign_in(c, "alex", "admin"), sign_in(c, "bob")
    c.post("/api/projects", json={"key": "AMY", "name": "Amy"}, headers=alex)
    c.put("/api/shares/project/AMY", json={"username": "bob", "role": "editor"}, headers=alex)
    t = c.post(
        "/api/tasks", json={"project": "AMY", "title": "Yours", "assignee": "bob"}, headers=alex
    ).json()
    got = c.get("/api/notifications", headers=bob).json()
    assert got["unread"] >= 1 and "Yours" in got["notifications"][0]["title"]
    assert c.get("/api/notifications", headers=alex).json()["unread"] == 0  # her own change

    c.post("/api/notifications/read", json={}, headers=bob)
    c.delete("/api/shares/project/AMY?username=bob", headers=alex)
    c.patch(f"/api/tasks/{t['key']}", json={"priority": "high"}, headers=alex)
    assert c.get("/api/notifications", headers=bob).json()["unread"] == 0  # can't see it now


def test_amy_shares_for_the_user(app_client):
    c = app_client
    sign_in(c, "alex", "admin")
    sign_in(c, "bob")
    mcp = Mcp(c)
    text, err = mcp.call("share", item="ME", username="bob", role="editor")
    assert not err and "bob (editor)" in text
    text, err = mcp.call("share", item="ME", username="bob", role="none")
    assert not err and "nobody" in text
    text, err = mcp.call("share", item="ME", username="not a name!")
    assert err
