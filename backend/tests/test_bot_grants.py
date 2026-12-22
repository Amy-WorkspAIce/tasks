"""What a hub service account may make, who sees it, and what it needs to answer a form
(AMY-182, AMY-183, AMY-185)."""

import hashlib

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH
from tests.test_accounts import SECRET, sign_in
from tests.test_service_keys import bearer, project


@pytest.fixture
def accounts(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    with TestClient(create_app(settings)) as c:
        yield c


def hub_bot(c, key, projects, scopes, sponsor="sam", account="h1", name="storybook"):
    body = {"name": name, "key_hash": hashlib.sha256(key.encode()).hexdigest(),
            "grants": {"projects": projects, "role": "editor", "scopes": scopes},
            "sponsor": sponsor}  # fmt: skip
    r = c.put(f"/api/service-keys/hub/{account}", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["notes"]


def test_a_bot_creates_only_projects_its_grant_names_amy_182(accounts):
    c = accounts
    sign_in(c, "alex", "admin")
    key = "amy_" + "s" * 40
    notes = hub_bot(c, key, ["SBE"], ["tasks:read", "tasks:write", "projects:admin"])
    assert notes == ["No project SBE in Tasks yet: storybook may create it"]
    bot = bearer(key)
    r = c.post("/api/projects", json={"key": "OTHER", "name": "Other"}, headers=bot)
    assert r.status_code == 403
    assert "tasks:OTHER:editor" in r.json()["detail"]
    r = c.post("/api/projects", json={"key": "SBE", "name": "Storybook Engine"}, headers=bot)
    assert r.status_code == 201, r.text


def test_what_a_bot_makes_is_shared_with_its_sponsor_amy_183(accounts):
    c = accounts
    sign_in(c, "alex", "admin")
    sam = sign_in(c, "sam")
    key = "amy_" + "s" * 40
    hub_bot(c, key, ["SBE"], ["tasks:read", "tasks:write", "projects:admin", "notes:write"])
    bot = bearer(key)
    r = c.post("/api/projects", json={"key": "SBE", "name": "Storybook Engine"}, headers=bot)
    assert r.json()["owner"] == "storybook" and r.json()["shared_with"] == "sam"
    assert "SBE" in [p["key"] for p in c.get("/api/projects", headers=sam).json()]
    n = c.post("/api/notes", json={"title": "Plan"}, headers=bot).json()
    assert n["shared_with"] == "sam"
    assert c.get(f"/api/notes/{n['id']}", headers=sam).status_code == 200


def test_a_project_a_person_makes_reaches_the_bots_granted_it(accounts):
    c = accounts
    alex = sign_in(c, "alex", "admin")
    key = "amy_" + "s" * 40
    hub_bot(c, key, ["WEB"], ["tasks:read"])
    project(c, "WEB", alex)
    assert [p["key"] for p in c.get("/api/projects", headers=bearer(key)).json()] == ["WEB"]


def test_answering_a_form_needs_forms_answer_not_projects_admin_amy_185(accounts):
    c = accounts
    alex = sign_in(c, "alex", "admin")
    project(c, "AMY", alex)
    form = {"name": "Feature request", "form": "members",
            "questions": [{"label": "What?", "kind": "short", "to": "title"}]}  # fmt: skip
    tpl = c.post("/api/projects/AMY/templates", json=form, headers=alex).json()
    token = tpl["form_token"]
    answerer, plain = "amy_" + "a" * 40, "amy_" + "b" * 40
    hub_bot(c, answerer, ["AMY"], ["forms:answer"], account="h1", name="filer")
    hub_bot(c, plain, ["AMY"], ["tasks:read", "tasks:write"], account="h2", name="worker")
    bot = bearer(answerer)
    assert c.get(f"/api/forms/{token}", headers=bot).json()["name"] == "Feature request"
    r = c.post(f"/api/forms/{token}", json={"answers": {"what": "Snooze"}}, headers=bot)
    assert r.status_code == 201, r.text
    r = c.post("/api/projects/AMY/templates", json=form, headers=bot)
    assert r.status_code == 403 and "projects:admin" in r.json()["detail"]
    r = c.get(f"/api/forms/{token}", headers=bearer(plain))
    assert r.status_code == 403 and "forms:answer" in r.json()["detail"]


def test_projects_a_bot_owned_before_reach_its_sponsor_and_admins_see_all_amy_119(accounts):
    c = accounts
    alex = sign_in(c, "alex", "admin")
    sam = sign_in(c, "sam")
    key = "amy_" + "k" * 40
    hub_bot(c, key, ["KUM"], ["tasks:read", "tasks:write", "projects:admin"], name="kumiko")
    c.post("/api/projects", json={"key": "KUM", "name": "Kumiko"}, headers=bearer(key))
    access = c.app.state.access
    pid = c.app.state.tracker.db.project("KUM")["id"]
    access.forget_share("project", pid, "sam")
    assert "KUM" not in [p["key"] for p in c.get("/api/projects", headers=sam).json()]
    assert access.share_what_bots_own() == 1
    assert "KUM" in [p["key"] for p in c.get("/api/projects", headers=sam).json()]
    assert access.share_what_bots_own() == 0
    assert c.get("/api/admin/projects", headers=sam).status_code == 403
    every = {p["key"]: p for p in c.get("/api/admin/projects", headers=alex).json()}
    assert every["KUM"]["owner"] == "kumiko"
    assert {"username": "sam", "role": "editor"} in every["KUM"]["shares"]
