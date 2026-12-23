"""More automation triggers, conditions, presets and "run now" (AMY-165)."""

import datetime as dt

from tests.conftest import AUTH


def rule(c, body):
    r = c.post("/api/projects/WEB/automations", headers=AUTH, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def task(c, **fields):
    return c.post("/api/tasks", headers=AUTH, json={"project": "WEB", **fields}).json()


def test_new_triggers(client):
    c = client
    c.post("/api/projects", headers=AUTH, json={"key": "WEB", "name": "Web"})
    rule(
        c,
        {"trigger": {"on": "assigned", "to": "sam"}, "actions": [{"do": "label", "value": "sams"}]},
    )
    rule(c, {"trigger": {"on": "unassigned"}, "actions": [{"do": "label", "value": "orphan"}]})
    rule(c, {"trigger": {"on": "commented"}, "actions": [{"do": "priority", "value": "high"}]})
    rule(c, {"trigger": {"on": "labeled", "label": "urgent"},
             "actions": [{"do": "priority", "value": "urgent"}]})  # fmt: skip
    rule(c, {"trigger": {"on": "subtasks_done"}, "actions": [{"do": "move", "value": "In review"}]})

    a = task(c, title="A")
    c.patch(f"/api/tasks/{a['key']}", headers=AUTH, json={"assignee": "sam"})
    assert "sams" in c.get(f"/api/tasks/{a['key']}", headers=AUTH).json()["labels"]
    c.patch(f"/api/tasks/{a['key']}", headers=AUTH, json={"assignee": ""})
    assert "orphan" in c.get(f"/api/tasks/{a['key']}", headers=AUTH).json()["labels"]
    c.post(f"/api/tasks/{a['key']}/comments", headers=AUTH, json={"body": "hi"})
    assert c.get(f"/api/tasks/{a['key']}", headers=AUTH).json()["priority"] == "high"
    c.patch(f"/api/tasks/{a['key']}", headers=AUTH, json={"labels": ["urgent"]})
    assert c.get(f"/api/tasks/{a['key']}", headers=AUTH).json()["priority"] == "urgent"

    parent = task(c, title="Parent")
    kids = [task(c, title=f"Kid {i}", parent_id=parent["id"]) for i in range(2)]
    c.post(f"/api/tasks/{kids[0]['key']}/complete", headers=AUTH)
    assert c.get(f"/api/tasks/{parent['key']}", headers=AUTH).json()["status"] == "todo"
    c.post(f"/api/tasks/{kids[1]['key']}/complete", headers=AUTH)
    assert c.get(f"/api/tasks/{parent['key']}", headers=AUTH).json()["status"] == "review"


def test_due_soon_conditions_presets_and_run_now(client):
    c = client
    c.post("/api/projects", headers=AUTH, json={"key": "WEB", "name": "Web"})
    today = dt.date.today()
    soon = task(c, title="Soon", due=(today + dt.timedelta(days=1)).isoformat())
    task(c, title="Later", due=(today + dt.timedelta(days=9)).isoformat())
    rule(
        c, {"trigger": {"on": "due_soon", "days": 2}, "actions": [{"do": "label", "value": "soon"}]}
    )
    assert c.app.state.tracker.automations.check_overdue(today) == 1
    assert c.get(f"/api/tasks/{soon['key']}", headers=AUTH).json()["labels"] == ["soon"]
    assert c.app.state.tracker.automations.check_overdue(today) == 0

    presets = c.get("/api/automation-presets", headers=AUTH).json()
    assert {"done-unassign", "form-bugs", "subtasks-review"} <= {p["id"] for p in presets}
    c.post("/api/projects", headers=AUTH, json={"key": "TINY", "name": "Tiny",
           "statuses": [{"name": "Open", "category": "todo"}, {"name": "Closed", "category": "done"}]})  # fmt: skip
    fits = {p["id"] for p in c.get("/api/automation-presets?project=TINY", headers=AUTH).json()}
    assert "done-unassign" in fits and "subtasks-review" not in fits
    p = next(p for p in presets if p["id"] == "done-unassign")
    done_rule = rule(c, {k: p[k] for k in ("name", "trigger", "actions")})
    t1 = task(c, title="Mine", assignee="sam")
    c.post(f"/api/tasks/{t1['key']}/complete", headers=AUTH)
    assert c.get(f"/api/tasks/{t1['key']}", headers=AUTH).json()["assignee"] == ""

    for name in ("x", "y"):
        task(c, title=name, assignee="sam")
    nobody = rule(c, {"trigger": {"on": "assigned"}, "conditions": {"assignee": "sam"},
                      "actions": [{"do": "label", "value": "sam"}], "enabled": True})  # fmt: skip
    dry = c.post(f"/api/automations/{nobody['id']}/run?dry_run=true", headers=AUTH).json()
    assert dry["count"] == 2 and not dry["ran"]
    assert c.post(f"/api/automations/{nobody['id']}/run", headers=AUTH).json()["count"] == 2
    tagged = c.get("/api/find", params={"q": "#sam"}, headers=AUTH).json()["tasks"]
    assert len(tagged) == 2
    assert done_rule["name"] == "When done, unassign"
