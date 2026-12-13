"""Service keys: scripts and agents acting as a named bot on chosen projects."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH
from tests.test_accounts import SECRET, sign_in


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def project(c: TestClient, key: str, headers=AUTH) -> None:
    r = c.post("/api/projects", json={"key": key, "name": key.title()}, headers=headers)
    assert r.status_code in (200, 201), r.text


def test_a_service_key_acts_as_its_bot_on_its_projects_only(client):
    c = client
    project(c, "AMY")
    project(c, "SECRET")
    c.post("/api/tasks", json={"project": "SECRET", "title": "Hidden"}, headers=AUTH)

    r = c.post("/api/service-keys", json={"name": "Claude", "projects": ["AMY"], "role": "editor"},
               headers=AUTH)  # fmt: skip
    assert r.status_code == 201, r.text
    made = r.json()
    bot = bearer(made["key"])
    assert made["key"].startswith("tsk_") and made["projects"] == [
        {"key": "AMY", "name": "Amy", "role": "editor"}
    ]
    assert "key" not in c.get("/api/service-keys", headers=AUTH).json()[0]  # never shown again

    me = c.get("/api/me", headers=bot).json()
    assert me["username"] == "Claude" and me["role"] == "bot" and not me["service"]
    assert [p["key"] for p in c.get("/api/projects", headers=bot).json()] == ["AMY"]
    assert c.get("/api/tasks?project=SECRET", headers=bot).status_code == 404

    # Changes are credited to the bot, and "me" is the bot.
    t = c.post("/api/tasks", json={"project": "AMY", "title": "Add endpoint", "assignee": "me"},
               headers=bot).json()  # fmt: skip
    assert t["assignee"] == "Claude" and t["created_by"] == "Claude"
    c.patch(f"/api/tasks/{t['key']}", json={"priority": "high"}, headers=bot)
    activity = c.get(f"/api/tasks/{t['key']}", headers=AUTH).json()["activity"]
    assert {a["author"] for a in activity} == {"Claude"}

    # Bots aren't admins.
    assert c.get("/api/service-keys", headers=bot).status_code == 403
    assert c.post("/api/service-keys", json={"name": "Evil", "projects": ["SECRET"]},
                  headers=bot).status_code == 403  # fmt: skip

    # Viewer: read only.
    kid = made["id"]
    r = c.put(
        f"/api/service-keys/{kid}", json={"projects": ["AMY"], "role": "viewer"}, headers=AUTH
    )
    assert r.json()["projects"][0]["role"] == "viewer"
    assert (
        c.post("/api/tasks", json={"project": "AMY", "title": "Nope"}, headers=bot).status_code
        == 403
    )
    assert c.get(f"/api/tasks/{t['key']}", headers=bot).status_code == 200

    # Rotate: the old key stops working.
    new = c.post(f"/api/service-keys/{kid}/rotate", headers=AUTH).json()["key"]
    assert c.get("/api/me", headers=bot).status_code == 401
    assert c.get("/api/me", headers=bearer(new)).json()["username"] == "Claude"

    # Revoke: gone, and so is its access; what it did stays.
    assert c.delete(f"/api/service-keys/{kid}", headers=AUTH).status_code == 204
    assert c.get("/api/me", headers=bearer(new)).status_code == 401
    assert c.get("/api/service-keys", headers=AUTH).json() == []
    assert c.get("/api/shares/project/AMY", headers=AUTH).json()["shares"] == []
    assert c.get(f"/api/tasks/{t['key']}", headers=AUTH).status_code == 200


def test_service_key_names_and_scopes_are_checked(client):
    c = client
    project(c, "AMY")
    for name in ("me", "x", "has space", "amy"):
        assert c.post("/api/service-keys", json={"name": name, "projects": ["AMY"]},
                      headers=AUTH).status_code in (400, 422), name  # fmt: skip
    assert (
        c.post("/api/service-keys", json={"name": "Bot", "projects": []}, headers=AUTH).status_code
        == 422
    )
    assert (
        c.post(
            "/api/service-keys", json={"name": "Bot", "projects": ["NOPE"]}, headers=AUTH
        ).status_code
        == 404
    )
    assert c.post("/api/service-keys", json={"name": "Bot", "projects": ["AMY"], "role": "owner"},
                  headers=AUTH).status_code == 400  # fmt: skip
    assert (
        c.post(
            "/api/service-keys", json={"name": "Bot", "projects": ["AMY"]}, headers=AUTH
        ).status_code
        == 201
    )
    assert (
        c.post(
            "/api/service-keys", json={"name": "bot", "projects": ["AMY"]}, headers=AUTH
        ).status_code
        == 400
    )


def test_only_a_projects_owner_can_give_a_bot_access(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    with TestClient(create_app(settings)) as c:
        alex = sign_in(c, "alex", "admin")  # claims existing data: owns ME
        root = sign_in(c, "root", "admin")  # another admin, owns ROOT
        r = c.post("/api/service-keys", json={"name": "CI", "projects": ["ME"]}, headers=root)
        assert r.status_code in (403, 404)
        r = c.post("/api/service-keys", json={"name": "CI", "projects": ["ME"]}, headers=alex)
        assert r.status_code == 201, r.text
        assert any(u["username"] == "CI" and u["role"] == "bot"
                   for u in c.get("/api/users", headers=alex).json())  # fmt: skip


def test_hub_service_accounts(client):
    import hashlib
    import secrets

    c = client
    project(c, "AMY")
    project(c, "OTHER")
    key = "amy_" + secrets.token_urlsafe(32)
    body = {"name": "Claude", "key_hash": hashlib.sha256(key.encode()).hexdigest(),
            "grants": {"projects": ["AMY", "NOPE"], "role": "editor"}}  # fmt: skip
    r = c.put("/api/service-keys/hub/abc123", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == ["No project NOPE in Tasks"]

    bot = bearer(key)
    assert c.get("/api/me", headers=bot).json()["username"] == "Claude"
    assert [p["key"] for p in c.get("/api/projects", headers=bot).json()] == ["AMY"]
    r = c.post("/api/tasks", json={"project": "AMY", "title": "From the hub bot"}, headers=bot)
    assert r.status_code in (200, 201), r.text
    # bots can't manage hub accounts; Tasks can't rotate or revoke them
    assert c.put("/api/service-keys/hub/x", json=body, headers=bot).status_code == 403
    listed = c.get("/api/service-keys", headers=AUTH).json()
    assert listed[0]["from_hub"] is True and listed[0]["id"] == "hub-abc123"
    assert c.post("/api/service-keys/hub-abc123/rotate", headers=AUTH).status_code == 400
    assert c.delete("/api/service-keys/hub-abc123", headers=AUTH).status_code == 400

    # without grants, scope set in Tasks stays; a new key hash replaces the old key
    new = "amy_" + secrets.token_urlsafe(32)
    again = body | {"key_hash": hashlib.sha256(new.encode()).hexdigest(), "grants": {}}
    c.put("/api/service-keys/hub/abc123", json=again, headers=AUTH)
    assert c.get("/api/me", headers=bot).status_code == 401
    assert [p["key"] for p in c.get("/api/projects", headers=bearer(new)).json()] == ["AMY"]
    # a name taken by another bot is refused
    taken = body | {"key_hash": "0" * 64}
    assert c.put("/api/service-keys/hub/other", json=taken, headers=AUTH).status_code == 409

    assert c.delete("/api/service-keys/hub/abc123", headers=AUTH).status_code == 204
    assert c.get("/api/me", headers=bearer(new)).status_code == 401
    assert c.get("/api/service-keys", headers=AUTH).json() == []
