"""Organising lists and projects: your own sidebar order and areas (AMY-97, AMY-181),
sections (AMY-92), the Inbox and triage hints (AMY-93), moving tasks between lists and
projects and bulk edits (AMY-100), and the quick-add preview (AMY-96)."""

from tests.conftest import AUTH
from tests.test_accounts import app_client, sign_in  # noqa: F401, F811


def new(c, key, name, kind="list", headers=AUTH):
    r = c.post("/api/projects", json={"key": key, "name": name, "kind": kind}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def task(c, project, title, headers=AUTH, **fields):
    r = c.post("/api/tasks", json={"project": project, "title": title, **fields}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def order(c, headers=AUTH):
    return [p["key"] for p in c.get("/api/projects", headers=headers).json()]


def test_sidebar_order_moves_new_items_and_resets(client):
    c = client
    for key, name in (("GRO", "Groceries"), ("WEB", "Website"), ("ERR", "Errands")):
        new(c, key, name)
    assert order(c) == ["ERR", "GRO", "ME", "WEB"]

    r = c.post("/api/me/project-order/move", json={"project": "WEB", "position": "first"},
               headers=AUTH)  # fmt: skip
    assert r.status_code == 200, r.text
    assert order(c) == ["WEB", "ERR", "GRO", "ME"]
    c.post("/api/me/project-order/move", json={"project": "ME", "after": "WEB"}, headers=AUTH)
    assert order(c) == ["WEB", "ME", "ERR", "GRO"]

    new(c, "AAA", "Aardvarks")
    assert order(c)[-1] == "AAA"

    c.put("/api/me/project-order", json={"ids": ["GRO", "ERR"]}, headers=AUTH)
    assert order(c)[:2] == ["GRO", "ERR"]

    assert c.delete("/api/me/project-order", headers=AUTH).status_code == 200
    assert order(c) == ["AAA", "ERR", "GRO", "ME", "WEB"]


def test_areas_group_the_sidebar(client):
    c = client
    new(c, "GRO", "Groceries")
    new(c, "WEB", "Website", "project")
    work = c.post("/api/areas", json={"name": "Work"}, headers=AUTH).json()
    home = c.post("/api/areas", json={"name": "Home"}, headers=AUTH).json()
    assert c.post("/api/areas", json={"name": "work"}, headers=AUTH).status_code == 400

    c.post("/api/me/project-order/move", json={"project": "WEB", "area": work["id"]}, headers=AUTH)
    c.post("/api/me/project-order/move", json={"project": "GRO", "area": "Home"}, headers=AUTH)
    ps = {p["key"]: p for p in c.get("/api/projects", headers=AUTH).json()}
    assert ps["WEB"]["area"] == work["id"] and ps["GRO"]["area"] == home["id"]
    assert ps["ME"]["area"] is None
    assert order(c) == ["ME", "WEB", "GRO"]

    c.put("/api/areas/order", json={"ids": [home["id"], work["id"]]}, headers=AUTH)
    assert order(c) == ["ME", "GRO", "WEB"]

    c.patch(f"/api/areas/{work['id']}", json={"collapsed": True, "name": "Job"}, headers=AUTH)
    side = c.get("/api/sidebar", headers=AUTH).json()
    assert [(a["name"], a["collapsed"]) for a in side["areas"]] == [("Home", False), ("Job", True)]

    assert c.delete(f"/api/areas/{home['id']}", headers=AUTH).status_code == 204
    ps = {p["key"]: p for p in c.get("/api/projects", headers=AUTH).json()}
    assert ps["GRO"]["area"] is None


def test_order_and_areas_are_per_person(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")
    sam = sign_in(c, "sam")
    new(c, "GRO", "Groceries", headers=alex)
    new(c, "WEB", "Website", headers=alex)
    for key in ("GRO", "WEB"):
        c.put(
            f"/api/shares/project/{key}", json={"username": "sam", "role": "editor"}, headers=alex
        )
    before = order(c, sam)
    c.post("/api/me/project-order/move", json={"project": "WEB", "position": "first"}, headers=alex)
    c.post("/api/areas", json={"name": "Work"}, headers=alex)
    assert order(c, alex)[0] == "WEB"
    assert order(c, sam) == before
    assert c.get("/api/areas", headers=sam).json() == []


def test_sections_quick_add_and_moves(client):
    c = client
    new(c, "GRO", "Groceries")
    dairy = c.post("/api/projects/GRO/sections", json={"name": "Dairy"}, headers=AUTH).json()
    r = c.post("/api/quick", json={"text": "Milk /dairy"}, headers=AUTH)
    assert r.status_code == 201
    r = c.post("/api/quick", json={"text": "Apples +GRO /frozen_food"}, headers=AUTH)
    apples = r.json()
    assert apples["project_key"] == "GRO" and apples["section"] == "frozen food"
    milk = c.post("/api/quick", json={"text": "Butter +GRO /Dairy"}, headers=AUTH).json()
    assert milk["section_id"] == dairy["id"] and milk["section"] == "Dairy"

    secs = c.get("/api/projects/GRO/sections", headers=AUTH).json()
    assert [s["name"] for s in secs] == ["Dairy", "frozen food"]
    c.patch(f"/api/sections/{secs[1]['id']}", json={"name": "Produce", "position": "first"},
            headers=AUTH)  # fmt: skip
    assert [s["name"] for s in c.get("/api/projects/GRO/sections", headers=AUTH).json()] == [
        "Produce", "Dairy"]  # fmt: skip

    sub = task(c, "GRO", "Salted", parent_id=milk["id"])
    assert sub["section_id"] == dairy["id"]
    r = c.post(f"/api/tasks/{milk['key']}/reorder", json={"section": "Produce", "last": True},
               headers=AUTH)  # fmt: skip
    assert r.status_code == 200 and r.json()["section"] == "Produce"
    assert c.get(f"/api/tasks/{sub['key']}", headers=AUTH).json()["section"] == "Produce"
    history = c.get(f"/api/tasks/{milk['key']}", headers=AUTH).json()["activity"]
    assert any(a["field"] == "section" and a["new"] == "Produce" for a in history)

    c.patch(f"/api/tasks/{milk['key']}", json={"section": ""}, headers=AUTH)
    assert c.get(f"/api/tasks/{milk['key']}", headers=AUTH).json()["section_id"] is None

    c.patch(f"/api/sections/{dairy['id']}", json={"archived": True}, headers=AUTH)
    assert [s["name"] for s in c.get("/api/projects/GRO/sections?archived=false",
                                     headers=AUTH).json()] == ["Produce"]  # fmt: skip
    prod = c.get("/api/projects/GRO/sections", headers=AUTH).json()[0]
    assert c.delete(f"/api/sections/{prod['id']}", headers=AUTH).status_code == 204
    assert c.get(f"/api/tasks/{apples['key']}", headers=AUTH).json()["section_id"] is None


def test_move_between_lists_keeps_everything_and_the_old_key(client):
    c = client
    new(c, "WEB", "Website", "project")
    new(c, "GRO", "Groceries")
    c.patch("/api/projects/GRO", json={"statuses": [
        {"name": "Open", "category": "todo"}, {"name": "Got it", "category": "done"}]},
        headers=AUTH)  # fmt: skip
    t = task(c, "WEB", "Buy milk", labels=["shop"])
    kid = task(c, "WEB", "Oat milk", parent_id=t["id"])
    c.post(f"/api/tasks/{t['key']}/comments", json={"body": "Semi-skimmed"}, headers=AUTH)
    c.post(f"/api/tasks/{t['key']}/move", json={"status": "doing"}, headers=AUTH)

    r = c.patch(f"/api/tasks/{t['key']}", json={"project": "GRO", "section": "Dairy"},
                headers=AUTH)  # fmt: skip
    assert r.status_code == 200, r.text
    moved = r.json()
    assert moved["key"].startswith("GRO-") and moved["section"] == "Dairy"
    assert moved["labels"] == ["shop"] and moved["comments"][0]["body"] == "Semi-skimmed"
    assert t["key"] in moved["aliases"]
    assert c.get(f"/api/tasks/{t['key']}", headers=AUTH).json()["key"] == moved["key"]
    assert any(a["field"] == "project" and a["old"] == t["key"] for a in moved["activity"])
    child = c.get(f"/api/tasks/{kid['key']}", headers=AUTH).json()
    assert child["project_key"] == "GRO" and child["parent_id"] == t["id"]
    assert child["section"] == "Dairy"


def test_bulk_changes_report_each_task_and_how_to_undo(client):
    c = client
    new(c, "GRO", "Groceries")
    keys = [task(c, "ME", f"Thing {i}")["key"] for i in range(3)]
    r = c.post("/api/tasks/bulk", json={"keys": [*keys, "ME-999"], "action": "update",
                                        "fields": {"priority": "high", "due": "2027-01-05"}},
               headers=AUTH)  # fmt: skip
    body = r.json()
    assert len(body["done"]) == 3 and body["failed"][0]["key"] == "ME-999"
    assert body["before"][keys[0]] == {"priority": "none", "due": None}

    r = c.post("/api/tasks/bulk", json={"keys": keys[:2], "action": "move",
                                        "fields": {"project": "GRO"}}, headers=AUTH)  # fmt: skip
    moved = [d["key"] for d in r.json()["done"]]
    assert all(k.startswith("GRO-") for k in moved)
    assert r.json()["before"][moved[0]]["project"] == "ME"
    assert "section_id" in r.json()["before"][moved[0]]

    r = c.post("/api/tasks/bulk", json={"keys": moved, "action": "complete"}, headers=AUTH)
    assert len(r.json()["done"]) == 2
    r = c.post("/api/tasks/bulk", json={"keys": moved, "action": "delete"}, headers=AUTH)
    assert len(r.json()["done"]) == 2
    r = c.post("/api/tasks/bulk", json={"keys": moved, "action": "restore"}, headers=AUTH)
    assert len(r.json()["done"]) == 2
    assert c.post("/api/tasks/bulk", json={"keys": keys, "action": "zap"},
                  headers=AUTH).status_code == 400  # fmt: skip


def test_quick_preview_counts_and_triage_hints(client):
    c = client
    new(c, "GRO", "Groceries")
    c.post("/api/quick", json={"text": "Semi-skimmed milk +GRO /Dairy"}, headers=AUTH)
    r = c.post("/api/quick/preview", json={"text": "Oat milk tomorrow !high #shop +GRO /Dairy"},
               headers=AUTH).json()  # fmt: skip
    assert r["title"] == "Oat milk" and r["project"]["name"] == "Groceries"
    assert r["section"] == {"name": "Dairy", "new": False}
    fields = {tok["field"]: tok["text"] for tok in r["tokens"]}
    assert fields == {"priority": "!high", "label": "#shop", "project": "+GRO",
                      "section": "/Dairy", "due": "tomorrow"}  # fmt: skip
    assert "error" in c.post("/api/quick/preview", json={"text": "x +NOPE"}, headers=AUTH).json()
    assert c.get("/api/tasks?project=ME", headers=AUTH).json() == []

    inbox = c.post("/api/quick", json={"text": "Buy milk"}, headers=AUTH).json()
    n = c.get("/api/counts", headers=AUTH).json()
    assert n["inbox"] == 1 and n["inbox_key"] == "ME"
    hint = c.get(f"/api/inbox/suggest?keys={inbox['key']}", headers=AUTH).json()[0]
    assert hint["suggestions"][0]["project"] == "GRO"
    assert hint["suggestions"][0]["section"] == "Dairy"

    later = c.post("/api/quick", json={"text": "Renew passport someday"}, headers=AUTH).json()
    dated = c.post("/api/quick", json={"text": "Call mum friday"}, headers=AUTH).json()
    planned = c.post("/api/quick", json={"text": "Water plants"}, headers=AUTH).json()
    c.put(f"/api/tasks/{planned['key']}/plan", json={"day": "today"}, headers=AUTH)
    waiting = [t["key"] for t in c.get("/api/inbox/waiting", headers=AUTH).json()]
    assert waiting == [inbox["key"]]
    assert later["key"] not in waiting and dated["key"] not in waiting
    assert c.get("/api/counts", headers=AUTH).json()["inbox"] == 1


def test_amy_arranges_sections_moves_and_triages(mcp, client):
    c = client
    new(c, "GRO", "Groceries")
    text, err = mcp.call("edit_sections", project="GRO", action="add", name="Dairy")
    assert not err, text
    text, err = mcp.call("create_tasks", tasks=[{"title": "Milk", "project": "GRO",
                                                 "section": "Dairy"}])  # fmt: skip
    assert not err and "GRO-" in text
    text, _ = mcp.call("list_sections", project="GRO")
    assert "Dairy (1 open)" in text
    text, err = mcp.call("arrange_sidebar", project="GRO", position="first", area="Home")
    assert not err and "Home: Groceries" in text
    c.post("/api/quick", json={"text": "Buy more milk"}, headers=AUTH)
    text, _ = mcp.call("triage_inbox")
    assert "Buy more milk" in text and "Groceries › Dairy" in text
    key = c.get("/api/tasks?project=ME", headers=AUTH).json()[0]["key"]
    text, err = mcp.call("update_task", task=key, project="GRO", section="Dairy")
    assert not err and "Moved from" in text
    text, err = mcp.call("update_tasks", tasks=["GRO-1", "GRO-2"], action="complete")
    assert not err and "Completed 2 of 2" in text
