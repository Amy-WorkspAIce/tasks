"""Push: the event log, watches and notifications, webhooks (signed, retried, switched off)."""

import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import push as push_mod
from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH, Mcp


class Receiver:
    """A webhook endpoint that records what it gets; answers with ``status``."""

    def __init__(self):
        self.got: list[httpx.Request] = []
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != "hooks.example":
            return httpx.Response(404)
        self.got.append(request)
        return httpx.Response(self.status, text="ok" if self.status < 300 else "nope")

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.got]

    def wait(self, n: int, timeout: float = 5) -> list[dict]:
        end = time.time() + timeout
        while time.time() < end and len(self.got) < n:
            time.sleep(0.05)
        return self.bodies()


@pytest.fixture
def receiver():
    return Receiver()


@pytest.fixture
def app_client(tmp_path, receiver):
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "no-static")
    http = httpx.AsyncClient(transport=httpx.MockTransport(receiver.handler))
    with TestClient(create_app(settings, http=http)) as c:
        yield c


def api(c, method, path, body=None):
    resp = c.request(method, path, headers=AUTH, json=body)
    assert resp.status_code < 300, resp.text
    return resp.json() if resp.content else None


def test_events_are_typed_and_logged(app_client):
    c = app_client
    api(c, "POST", "/api/projects", {"key": "WEB", "name": "Website"})
    api(c, "POST", "/api/tasks", {"project": "WEB", "title": "Header"})
    api(c, "PATCH", "/api/tasks/WEB-1", {"assignee": "amy", "priority": "high"})
    api(c, "POST", "/api/tasks/WEB-1/complete")
    api(c, "POST", "/api/tasks/WEB-1/comments", {"body": "Shipped"})
    api(c, "POST", "/api/tasks/WEB-1/complete?done=false")

    log = api(c, "GET", "/api/activity?project=WEB&after=0")["events"]
    types = [e["type"] for e in log]
    assert types == ["project.created", "task.created", "task.assigned", "task.completed",
                     "task.commented", "task.reopened"]  # fmt: skip
    assigned = log[2]
    assert set(assigned["types"]) == {"task.assigned", "task.priority_changed", "task.updated"}
    assert {"field": "assignee", "old": None, "new": "amy"} in assigned["changes"]
    assert assigned["task"]["key"] == "WEB-1" and assigned["project"]["key"] == "WEB"
    done = log[3]
    assert done["types"][:2] == ["task.completed", "task.status_changed"]
    assert done["task"]["status_name"] == "Done" and done["task"]["done"] is True
    assert log[4]["comment"]["body"] == "Shipped"

    # Filters and paging.
    only = api(c, "GET", "/api/activity?types=task.completed,task.reopened&after=0")["events"]
    assert [e["type"] for e in only] == ["task.completed", "task.reopened"]
    newest = api(c, "GET", "/api/activity?task=WEB-1&limit=2")["events"]
    assert [e["type"] for e in newest] == ["task.reopened", "task.commented"]  # newest first
    since = api(c, "GET", f"/api/activity?after={log[3]['id']}")["events"]
    assert [e["type"] for e in since] == ["task.commented", "task.reopened"]
    assert c.get("/api/activity?types=nonsense", headers=AUTH).status_code == 400
    assert "task.status_changed" in api(c, "GET", "/api/event-types")


def test_watches_turn_others_changes_into_notifications(app_client):
    c = app_client
    mcp = Mcp(c)
    api(c, "POST", "/api/projects", {"key": "WEB", "name": "Website"})
    api(c, "POST", "/api/tasks", {"project": "WEB", "title": "Header"})
    api(c, "POST", "/api/tasks", {"project": "WEB", "title": "Footer", "assignee": "me"})
    api(c, "POST", "/api/watches", {"target": "WEB"})  # the whole board

    assert api(c, "GET", "/api/projects/WEB")["watching"] is True
    # The user's own changes don't notify the user.
    api(c, "PATCH", "/api/tasks/WEB-1", {"priority": "low"})
    assert api(c, "GET", "/api/notifications")["unread"] == 0

    # Amy's do.
    mcp.call("update_task", task="WEB-1", status="In progress")
    mcp.call("add_comment", task="WEB-2", text="Started on it")
    got = api(c, "GET", "/api/notifications")
    assert got["unread"] == 2
    msgs = [(n["title"], n["message"]) for n in got["notifications"]]
    assert ("WEB-2: Footer", "Amy commented: Started on it") in msgs
    assert ("WEB-1: Header", "Amy moved it to In progress") in msgs
    assert api(c, "POST", "/api/notifications/read", {})["unread"] == 0

    # Only some types.
    api(c, "POST", "/api/watches", {"target": "WEB", "events": ["task.completed"]})
    mcp.call("update_task", task="WEB-1", priority="high")
    assert api(c, "GET", "/api/notifications")["unread"] == 0
    mcp.call("complete_task", task="WEB-1")
    assert api(c, "GET", "/api/notifications")["unread"] == 1

    # Tasks assigned to the user are watched without asking (WEB-2), until turned off.
    c.request("DELETE", "/api/watches?target=WEB", headers=AUTH)
    api(c, "POST", "/api/notifications/read", {})
    mcp.call("update_task", task="WEB-2", due="2030-01-01")
    assert api(c, "GET", "/api/notifications")["unread"] == 1
    api(c, "PUT", "/api/settings", {"watch_assigned": False})
    mcp.call("update_task", task="WEB-2", due="2030-01-02")
    assert api(c, "GET", "/api/notifications")["unread"] == 1

    # Amy watches for herself and reads her notifications.
    text, err = mcp.call("watch", target="WEB-1", watcher="amy")
    assert not err and "notify Amy" in text
    api(c, "POST", "/api/tasks/WEB-1/comments", {"body": "Thanks!"})
    text, _ = mcp.call("notifications")
    assert "You commented: Thanks!" in text
    text, _ = mcp.call("notifications")
    assert "No new notifications" in text
    assert api(c, "GET", "/api/tasks/WEB-1")["watchers"] == ["amy"]
    text, err = mcp.call("watch", target="NOPE-9")
    assert err and "No task or project" in text


def test_webhooks_are_signed_filtered_and_retried(app_client, receiver, monkeypatch):
    c = app_client
    api(c, "POST", "/api/projects", {"key": "WEB", "name": "Website"})
    api(c, "POST", "/api/projects", {"key": "OPS", "name": "Ops"})
    hook = api(c, "POST", "/api/webhooks", {"name": "CI", "url": "https://hooks.example/in",
                                            "events": ["task.status_changed", "task.created"],
                                            "project": "WEB"})  # fmt: skip
    secret = hook["secret"]
    assert secret.startswith("whsec_") and len(secret) > 20
    listed = api(c, "GET", "/api/webhooks")[0]
    assert listed["secret"].endswith("…") and secret not in json.dumps(listed)  # shown once
    assert api(c, "GET", f"/api/webhooks/{hook['id']}?reveal=true")["secret"] == secret

    api(c, "POST", "/api/tasks", {"project": "WEB", "title": "Header"})  # sent
    api(c, "POST", "/api/tasks", {"project": "OPS", "title": "Backups"})  # other project
    api(c, "PATCH", "/api/tasks/WEB-1", {"priority": "high"})  # other type
    api(c, "PATCH", "/api/tasks/WEB-1", {"status": "In progress"})  # sent
    bodies = receiver.wait(2)
    assert [b["type"] for b in bodies] == ["task.created", "task.status_changed"]
    req = receiver.got[1]
    stamp, sig = req.headers["X-Amy-Timestamp"], req.headers["X-Amy-Signature"]
    want = "sha256=" + hmac.new(secret.encode(), stamp.encode() + b"." + req.content,
                                hashlib.sha256).hexdigest()  # fmt: skip
    assert sig == want and req.headers["X-Amy-Event"] == "task.status_changed"
    assert bodies[1]["changes"][0] == {"field": "status", "old": "todo", "new": "doing"}

    # A failing receiver: the delivery waits and tries again, on a schedule.
    receiver.status = 500
    api(c, "PATCH", "/api/tasks/WEB-1", {"status": "Done"})
    receiver.wait(3)
    push = c.app.state.push
    d = api(c, "GET", f"/api/webhooks/{hook['id']}")["deliveries"][0]
    assert d["status"] == "pending" and d["attempts"] == 1 and "500" in d["error"]
    assert d["next_at"] > time.time() + 30
    receiver.status = 200
    api(c, "POST", f"/api/deliveries/{d['id']}/redeliver")
    assert receiver.wait(4)[-1]["type"] == "task.completed"
    assert api(c, "GET", f"/api/webhooks/{hook['id']}")["failures"] == 0

    # Many failures in a row switch the webhook off.
    receiver.status = 500
    monkeypatch.setattr(push_mod, "DISABLE_AFTER", 3)
    for _ in range(3):
        push.ping(hook["id"])
    deadline = time.time() + 5
    while time.time() < deadline and api(c, "GET", f"/api/webhooks/{hook['id']}")["active"]:
        time.sleep(0.05)
    off = api(c, "GET", f"/api/webhooks/{hook['id']}")
    assert off["active"] is False and "failed deliveries" in off["disabled_reason"]
    receiver.status = 200
    on = api(c, "PATCH", f"/api/webhooks/{hook['id']}", {"active": True, "rotate_secret": True})
    assert on["active"] and on["secret"] != secret

    # The test button sends a ping now and says how it went.
    sent = api(c, "POST", f"/api/webhooks/{hook['id']}/test")
    assert sent["status"] == "ok" and sent["response_status"] == 200
    assert receiver.bodies()[-1]["type"] == "ping"

    bad = c.post("/api/webhooks", headers=AUTH, json={"url": "ftp://x"})
    assert bad.status_code == 400
    bad = c.post(
        "/api/webhooks",
        headers=AUTH,
        json={"url": "https://x.example", "events": ["task.exploded"]},
    )
    assert bad.status_code == 400 and "matches no event type" in bad.json()["detail"]
    assert c.delete(f"/api/webhooks/{hook['id']}", headers=AUTH).status_code == 204


def test_amy_manages_webhooks_and_reads_activity(app_client, receiver):
    c = app_client
    mcp = Mcp(c)
    mcp.call("create_tasks", tasks=[{"title": "Buy milk"}, {"title": "Pay rent"}])
    text, err = mcp.call("create_webhook", url="https://hooks.example/amy", name="Phone",
                         events=["task.completed"])  # fmt: skip
    assert not err and "whsec_" in text
    text, _ = mcp.call("list_webhooks")
    assert "Phone" in text and "task.completed" in text
    mcp.call("complete_task", task="ME-1")
    assert receiver.wait(1)[0]["task"]["key"] == "ME-1"

    text, _ = mcp.call("recent_activity", limit=10)
    assert "[task.completed] ME-1: Buy milk: Amy finished it" in text
    last = int(text.split("after=")[1].split(" ")[0].rstrip(")"))
    text, _ = mcp.call("recent_activity", after=last)
    assert "Nothing happened since then" in text
    mcp.call("complete_task", task="ME-2")
    text, _ = mcp.call("recent_activity", after=last)
    assert "ME-2" in text and "ME-1" not in text

    text, err = mcp.call("delete_webhook", webhook="Phone")
    assert not err
    text, _ = mcp.call("list_webhooks")
    assert "No webhooks" in text


def test_note_autosaves_dont_flood(app_client):
    c = app_client
    n = api(c, "POST", "/api/notes", {"title": "Ideas"})
    for i in range(5):
        api(c, "PATCH", f"/api/notes/{n['id']}", {"body": f"draft {i}"})
    types = [e["type"] for e in api(c, "GET", "/api/activity?after=0")["events"]]
    assert types.count("note.updated") == 1
