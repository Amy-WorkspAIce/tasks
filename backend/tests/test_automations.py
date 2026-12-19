"""Automations (AMY-111): when this happens to a task, do that."""

import datetime as dt

from tests.conftest import AUTH
from tests.test_accounts import app_client, sign_in  # noqa: F401
from tests.test_templates import BUG_FORM


def rule(c, key, body, headers=AUTH):
    r = c.post(f"/api/projects/{key}/automations", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_status_and_completed_rules(client):
    c = client
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=AUTH)
    review = rule(c, "WEB", {"trigger": {"on": "status", "status": "In review"},
                             "actions": [{"do": "assign", "value": "sam"},
                                         {"do": "label", "value": "#needs-review"},
                                         {"do": "comment", "value": "Ready for a look."}]})  # fmt: skip
    assert review["name"] == "Moved to In review: assign to sam, add #needs-review, comment"
    rule(c, "WEB", {"trigger": {"on": "completed"}, "conditions": {"title_has": "tickets"},
                    "actions": [{"do": "follow_up", "value": "Pack bags"}]})  # fmt: skip

    t = c.post("/api/tasks", json={"project": "WEB", "title": "Fix login"}, headers=AUTH).json()
    r = c.patch(f"/api/tasks/{t['key']}", json={"status": "In review"}, headers=AUTH)
    assert r.json()["assignee"] == "sam"
    got = c.get(f"/api/tasks/{t['key']}", headers=AUTH).json()
    assert got["assignee"] == "sam" and got["labels"] == ["needs-review"]
    assert got["comments"][-1]["body"] == "Ready for a look."
    assert got["comments"][-1]["author"] == "automation"
    runs = c.get(f"/api/automations/{review['id']}/runs", headers=AUTH).json()
    assert runs[0]["ok"] and runs[0]["task_key"] == t["key"]
    assert "assigned to sam" in runs[0]["message"]

    c.post(f"/api/tasks/{t['key']}/complete", headers=AUTH)
    assert len(c.get("/api/tasks?project=WEB&include_done=false", headers=AUTH).json()) == 0
    buy = c.post("/api/tasks", json={"project": "WEB", "title": "Buy tickets"}, headers=AUTH).json()
    c.post(f"/api/tasks/{buy['key']}/complete", headers=AUTH)
    follow = c.get("/api/tasks?project=WEB&include_done=false", headers=AUTH).json()
    assert [x["title"] for x in follow] == ["Pack bags"]
    assert c.get(f"/api/tasks/{follow[0]['key']}", headers=AUTH).json()["relations"]

    c.patch(f"/api/automations/{review['id']}", json={"enabled": False}, headers=AUTH)
    t2 = c.post("/api/tasks", json={"project": "WEB", "title": "Other"}, headers=AUTH).json()
    c.patch(f"/api/tasks/{t2['key']}", json={"status": "In review"}, headers=AUTH)
    assert c.get(f"/api/tasks/{t2['key']}", headers=AUTH).json()["assignee"] == ""


def test_automations_never_trigger_each_other(client):
    c = client
    c.post("/api/projects", json={"key": "LOOP", "name": "Loop"}, headers=AUTH)
    rule(c, "LOOP", {"trigger": {"on": "status", "status": "In progress"},
                     "actions": [{"do": "move", "value": "In review"}]})  # fmt: skip
    rule(c, "LOOP", {"trigger": {"on": "status", "status": "In review"},
                     "actions": [{"do": "move", "value": "In progress"}]})  # fmt: skip
    t = c.post("/api/tasks", json={"project": "LOOP", "title": "Spin"}, headers=AUTH).json()
    c.patch(f"/api/tasks/{t['key']}", json={"status": "In progress"}, headers=AUTH)
    assert c.get(f"/api/tasks/{t['key']}", headers=AUTH).json()["status"] == "review"


def test_form_and_overdue_rules_and_bad_input(client):
    c = client
    c.post("/api/projects", json={"key": "WEB", "name": "Website"}, headers=AUTH)
    rule(c, "WEB", {"trigger": {"on": "created", "from_form": True},
                    "actions": [{"do": "label", "value": "from-form"}]})  # fmt: skip
    late = rule(c, "WEB", {"trigger": {"on": "overdue"},
                           "actions": [{"do": "priority", "value": "high"}]})  # fmt: skip
    plain = c.post("/api/tasks", json={"project": "WEB", "title": "Typed"}, headers=AUTH).json()
    assert plain["labels"] == []
    tpl = c.post("/api/projects/WEB/templates", json={**BUG_FORM, "form": "public"},
                 headers=AUTH).json()  # fmt: skip
    r = c.post(f"/api/public/forms/{tpl['form_token']}", json={"answers": {
        "what-happened": "Blank", "steps-to-reproduce": "Open", "how-bad-is-it": "urgent",
        "area": "Board"}})  # fmt: skip
    assert r.status_code == 201, r.text
    found = c.get("/api/tasks?project=WEB&label=from-form", headers=AUTH).json()
    assert len(found) == 1

    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    old = c.post("/api/tasks", json={"project": "WEB", "title": "Late", "due": yesterday},
                 headers=AUTH).json()  # fmt: skip
    rules = c.app.state.tracker.automations
    assert rules.check_overdue() == 1 and rules.check_overdue() == 0
    assert c.get(f"/api/tasks/{old['key']}", headers=AUTH).json()["priority"] == "high"
    assert c.get(f"/api/automations/{late['id']}/runs", headers=AUTH).json()[0]["ok"]

    bad = [{"trigger": {"on": "moon"}, "actions": [{"do": "label", "value": "x"}]},
           {"trigger": {"on": "completed"}, "actions": []},
           {"trigger": {"on": "status", "status": "Nope"}, "actions": [{"do": "label", "value": "x"}]},
           {"trigger": {"on": "completed"}, "actions": [{"do": "explode"}]}]  # fmt: skip
    for body in bad:
        assert c.post("/api/projects/WEB/automations", json=body, headers=AUTH).status_code in (
            400,
            404,
            422,
        )
    assert len(c.get("/api/projects/WEB/automations", headers=AUTH).json()) == 2


def test_only_owners_manage_automations(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")
    sam = sign_in(c, "sam")
    c.post("/api/projects", json={"key": "OPS", "name": "Ops"}, headers=alex)
    c.put("/api/shares/project/OPS", json={"username": "sam", "role": "editor"}, headers=alex)
    body = {"trigger": {"on": "completed"}, "actions": [{"do": "comment", "value": "Done!"}]}
    assert c.post("/api/projects/OPS/automations", json=body, headers=sam).status_code == 403
    made = rule(c, "OPS", body, alex)
    assert c.get("/api/projects/OPS/automations", headers=sam).status_code == 200
    assert c.delete(f"/api/automations/{made['id']}", headers=sam).status_code == 403


def test_amy_manages_automations(client):
    from tests.test_v2 import Mcp

    mcp = Mcp(client)
    client.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=AUTH)
    text, err = mcp.call("create_automation", project="WEB", trigger={"on": "completed"},
                         actions=[{"do": "comment", "value": "Thanks!"}])  # fmt: skip
    assert not err and "Completed: comment" in text
    text, _ = mcp.call("list_automations", project="WEB")
    assert "Completed: comment (on, ran 0 times)" in text
    _, err = mcp.call("create_automation", project="WEB", trigger={"on": "moon"}, actions=[])
    assert err
