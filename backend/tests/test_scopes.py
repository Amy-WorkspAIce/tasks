"""Scopes for service accounts (AMY-116): every route and tool has one, and bots get only
what theirs allow."""

import hashlib
import json
from pathlib import Path

from amy_common.scopes import NEVER

from app.scopes import SCOPES
from tests.conftest import AUTH
from tests.test_service_keys import bearer, project


def test_every_route_and_tool_has_a_scope(client):
    app = client.app
    assert SCOPES.uncovered(app) == []
    assert SCOPES.uncovered_tools(app.state.mcp.tools) == []
    for method, path in [("GET", "/api/service-keys"), ("PUT", "/api/service-keys/hub/{account_id}"),
                         ("GET", "/api/backup"), ("PUT", "/api/settings")]:  # fmt: skip
        assert SCOPES.scope_for(method, path) == NEVER


def test_the_manifest_lists_the_scopes():
    manifest = json.loads((Path(__file__).parents[2] / "amy-app.json").read_text("utf-8"))
    assert manifest["scopes"] == SCOPES.manifest()


def test_a_bot_gets_only_its_scopes(client):
    c = client
    project(c, "AMY")
    r = c.post("/api/service-keys", json={"name": "Reader", "projects": ["AMY"], "role": "editor",
               "scopes": ["tasks:read"]}, headers=AUTH)  # fmt: skip
    assert r.status_code == 201, r.text
    assert r.json()["scopes"] == ["tasks:read"]
    bot = bearer(r.json()["key"])
    assert c.get("/api/tasks?project=AMY", headers=bot).status_code == 200
    r = c.post("/api/tasks", json={"project": "AMY", "title": "No"}, headers=bot)
    assert r.status_code == 403 and "tasks:write" in r.json()["detail"]
    assert "notes:read" in c.get("/api/notes", headers=bot).json()["detail"]
    me = c.get("/api/service-accounts/me", headers=bot).json()
    assert me == {"username": "Reader", "role": "bot", "app": "tasks", "scopes": ["tasks:read"],
                  "projects": ["AMY"]}  # fmt: skip
    assert c.get("/api/service-accounts/me", headers=AUTH).json()["scopes"] is None

    def rpc(method, params):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return c.post("/mcp", json=body, headers=bot).json()["result"]

    names = {t["name"] for t in rpc("tools/list", {})["tools"]}
    assert "list_tasks" in names and "create_tasks" not in names and "share" not in names
    out = rpc("tools/call", {"name": "create_tasks", "arguments": {"tasks": []}})
    assert out["isError"] and "tasks:write" in out["content"][0]["text"]

    kid = c.get("/api/service-keys", headers=AUTH).json()[0]["id"]
    r = c.put(f"/api/service-keys/{kid}", json={"projects": ["AMY"], "scopes": ["nope:read"]},
              headers=AUTH)  # fmt: skip
    assert r.status_code == 400
    r = c.put(f"/api/service-keys/{kid}", json={"projects": ["AMY"],
              "scopes": ["tasks:read", "tasks:write"]}, headers=AUTH)  # fmt: skip
    assert r.json()["scopes"] == ["tasks:read", "tasks:write"]
    assert (
        c.post("/api/tasks", json={"project": "AMY", "title": "Now"}, headers=bot).status_code
        == 201
    )


def test_hub_accounts_get_scopes(client):
    c = client
    project(c, "AMY")
    key = "amy_" + "x" * 40
    body = {"name": "hubbot", "key_hash": hashlib.sha256(key.encode()).hexdigest(),
            "grants": {"projects": ["AMY"], "role": "editor",
                       "scopes": ["tasks:read", "notes:read", "mail:send"]}}  # fmt: skip
    r = c.put("/api/service-keys/hub/h1", json=body, headers=AUTH)
    assert r.json()["notes"] == ["Tasks has no scope mail:send"]
    bot = bearer(key)
    assert c.get("/api/notes", headers=bot).status_code == 200
    assert c.post("/api/notes", json={"title": "x"}, headers=bot).status_code == 403

    key2 = "amy_" + "y" * 40
    old = {"name": "oldbot", "key_hash": hashlib.sha256(key2.encode()).hexdigest(),
           "grants": {"projects": ["AMY"], "role": "viewer"}}  # fmt: skip
    r = c.put("/api/service-keys/hub/h2", json=old, headers=AUTH)
    assert "update the Admin Dashboard" in r.json()["notes"][-1]
    r = c.get("/api/tasks?project=AMY", headers=bearer(key2))
    assert r.status_code == 403 and "AMY-129" in r.json()["detail"]


def test_amy_129_role_only_keys_get_least_privilege(client):
    c = client
    project(c, "OPS")
    r = c.post("/api/service-keys", json={"name": "CI", "projects": ["OPS"], "role": "editor"},
               headers=AUTH)  # fmt: skip
    assert r.status_code == 201, r.text
    scopes = r.json()["scopes"]
    assert "tasks:write" in scopes and "projects:admin" not in scopes
    bot = bearer(r.json()["key"])
    r = c.post("/api/projects", json={"key": "NEW", "name": "New"}, headers=bot)
    assert r.status_code == 403 and "grant doesn't name it" in r.json()["detail"]
    r = c.patch("/api/projects/OPS", json={"name": "Ops"}, headers=bot)
    assert r.status_code == 403 and "projects:admin" in r.json()["detail"]
