from tests.test_accounts import app_client, sign_in  # noqa: F401


def test_trash_and_activity_in_the_suite_shape(app_client):  # noqa: F811
    c = app_client
    alex = sign_in(c, "alex", "admin")
    jo = sign_in(c, "jo")
    p = c.post("/api/projects", json={"name": "Web", "key": "WEB"}, headers=alex).json()
    t = c.post("/api/tasks", json={"project": p["key"], "title": "Fix login"}, headers=alex).json()
    n = c.post("/api/notes", json={"title": "Plan", "body": "x"}, headers=alex).json()
    ripple = {**alex, "X-Amy-Ripple": "ripple-from-cal", "X-Amy-Ripple-From": "calendar"}
    c.delete(f"/api/tasks/{t['key']}", headers=ripple)
    c.delete(f"/api/notes/{n['id']}", headers=alex)
    trash = c.get("/api/suite/trash", headers=alex).json()
    assert trash["app"] == "tasks" and trash["keep_days"] == 30
    assert [(i["title"], i["kind"]) for i in trash["items"]] == [("Plan", "note"),
                                                                ("WEB-1 Fix login", "task")]  # fmt: skip
    assert c.get("/api/suite/trash", headers=jo).json()["items"] == []
    entries = c.get("/api/suite/activity", headers=alex).json()["entries"]
    theirs = c.get("/api/suite/activity", headers=jo).json()["entries"]
    assert theirs and all(e["by"] == "jo" for e in theirs)
    deleted = next(e for e in entries if e["ripple"] == "ripple-from-cal")
    assert deleted["started_in"] == "calendar" and deleted["can_undo"] and deleted["by"] == "alex"
    created = next(e for e in entries if "created" in e["what"])
    assert created["can_undo"] is False
    assert c.post(f"/api/suite/activity/{created['id']}/undo", headers=alex).status_code == 409
    assert c.post(f"/api/suite/activity/{deleted['id']}/undo", headers=alex).json() == {
        "undone": True
    }
    assert c.get(f"/api/tasks/{t['key']}", headers=alex).status_code == 200
    again = c.get("/api/suite/activity", headers=alex).json()["entries"]
    assert next(e for e in again if e["id"] == deleted["id"])["undone"] is True
    note_item = next(i for i in trash["items"] if i["kind"] == "note")
    back = c.post(f"/api/suite/trash/{note_item['id']}/restore", headers=alex).json()
    assert back == {"restored": True, "open": f"/notes/{n['id']}"}
    c.delete(f"/api/tasks/{t['key']}", headers=alex)
    item = c.get("/api/suite/trash", headers=alex).json()["items"][0]
    assert c.delete(f"/api/suite/trash/{item['id']}", headers=jo).status_code in (403, 404)
    assert c.delete(f"/api/suite/trash/{item['id']}", headers=alex).json() == {"deleted": True}
    assert c.get("/api/suite/trash", headers=alex).json()["items"] == []
    assert c.post("/api/suite/trash/bogus/restore", headers=alex).status_code == 404
