"""Links shown both ways through the hub (AMY-264) and sharing that follows them (AMY-272)."""

import json
import time

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH
from tests.test_accounts import SECRET, sign_in


def fake_hub(seen: list, linked_from: list | None = None):
    def handle(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        seen.append((req.method, req.url.path, body, dict(req.url.params)))
        if req.url.path.startswith("/api/links/to/"):
            return httpx.Response(200, json={"linked_from": linked_from or []})
        if req.url.path == "/api/links/share-check":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "app": "docs",
                            "app_name": "Docs",
                            "id": "p1",
                            "title": "Spec",
                            "kind": "page",
                        }
                    ]
                },
            )
        if req.url.path.startswith("/api/links/items/"):
            return httpx.Response(200, json={"targets": []})
        return httpx.Response(200, json={"items": 0, "told": []})

    return httpx.MockTransport(handle)


def _app(tmp_path, monkeypatch, seen, linked_from=None):
    monkeypatch.setenv("AMY_HUB_URL", "http://hub:8480")
    settings = Settings(
        data_dir=tmp_path, api_key="test-key", hub_secret=SECRET, static_dir=tmp_path / "no-static"
    )
    app = create_app(settings)
    app.state.links.transport = fake_hub(seen, linked_from)
    return app


def _wait(seen: list, test, timeout: float = 6) -> list:
    deadline = time.time() + timeout
    while time.time() < deadline:
        hits = [s for s in seen if test(s)]
        if hits:
            return hits
        time.sleep(0.05)
    return []


def test_a_tasks_links_are_reported_with_who_may_see_it(tmp_path, monkeypatch):
    seen: list = []
    with TestClient(_app(tmp_path, monkeypatch, seen)) as c:
        alex = sign_in(c, "alex", "admin")
        assert _wait(seen, lambda s: s[1] == "/api/links/all")
        t = c.post(
            "/api/tasks",
            headers=alex,
            json={
                "project": "ME",
                "title": "Fix sign-in",
                "description": "Notes in http://server:8500/d/ab12",
                "links": [{"url": "http://server:8510/w/wb1", "title": "Budget"}],
            },
        ).json()
        hits = _wait(seen, lambda s: s[0] == "PUT" and s[1] == f"/api/links/items/{t['key']}")
        assert hits, seen
        body = hits[-1][2]
        assert body["title"] == f"{t['key']} Fix sign-in" and body["open"] == f"/browse/{t['key']}"
        assert {x["url"] for x in body["targets"]} == {
            "http://server:8510/w/wb1",
            "http://server:8500/d/ab12",
        }
        assert "alex" in body["visible_to"]
        assert _wait(seen, lambda s: s[1] == f"/api/links/changed/{t['key']}")

        c.delete(f"/api/tasks/{t['key']}", headers=alex)
        assert _wait(seen, lambda s: s[0] == "DELETE" and s[1] == f"/api/links/items/{t['key']}")


def test_linked_from_is_asked_as_the_person(tmp_path, monkeypatch):
    seen: list = []
    answer = [
        {
            "app": "calendar",
            "app_name": "Calendar",
            "id": "ev1",
            "title": "Weekly review",
            "kind": "event",
            "open": "/e/ev1",
            "label": "",
        }
    ]
    with TestClient(_app(tmp_path, monkeypatch, seen, answer)) as c:
        alex = sign_in(c, "alex", "admin")
        t = c.post("/api/tasks", headers=alex, json={"title": "Plan", "project": "ME"}).json()
        r = c.get(f"/api/links/from/{t['key']}", headers=alex)
        assert r.status_code == 200 and r.json()["items"] == answer
        assert [s for s in seen if s[1].startswith("/api/links/to/")][-1][3] == {"as": "alex"}
        kim = sign_in(c, "kim")
        assert c.get(f"/api/links/from/{t['key']}", headers=kim).status_code == 404


def test_sharing_a_project_asks_about_its_tasks_links(tmp_path, monkeypatch):
    seen: list = []
    with TestClient(_app(tmp_path, monkeypatch, seen)) as c:
        alex = sign_in(c, "alex", "admin")
        sign_in(c, "kim")
        p = c.post("/api/projects", headers=alex, json={"key": "WEB", "name": "Web"}).json()
        t = c.post("/api/tasks", headers=alex, json={"title": "Plan", "project": "WEB"}).json()
        r = c.post(
            "/api/links/share-check",
            headers=alex,
            json={"ids": [f"project:{p['key']}"], "person": "kim"},
        )
        assert r.json()["items"][0]["id"] == "p1"
        asked = [s for s in seen if s[1] == "/api/links/share-check"][-1][2]
        assert asked["ids"] == [t["key"]] and asked["by"] == "alex"


def test_the_hub_asks_which_tasks_someone_cant_open_and_shares_them(tmp_path, monkeypatch):
    seen: list = []
    with TestClient(_app(tmp_path, monkeypatch, seen)) as c:
        alex = sign_in(c, "alex", "admin")
        sign_in(c, "kim")
        t = c.post("/api/tasks", headers=alex, json={"title": "Plan", "project": "ME"}).json()
        r = c.post("/api/links/can-see", headers=alex, json={"ids": [t["key"]], "person": "kim"})
        assert r.json()["items"] == [
            {
                "id": t["key"],
                "title": f"{t['key']} Plan",
                "kind": "task",
                "can_share": True,
                "person_sees": False,
            }
        ]
        assert c.post(
            "/api/links/share", headers=alex, json={"ids": [t["key"]], "person": "kim"}
        ).json() == {"shared": 1}
        kim = sign_in(c, "kim")
        assert c.get(f"/api/tasks/{t['key']}", headers=kim).status_code == 200


def test_alone_nothing_is_sent(client):
    t = client.post("/api/tasks", headers=AUTH, json={"title": "Plan", "project": "ME"}).json()
    r = client.get(f"/api/links/from/{t['key']}", headers=AUTH)
    assert r.json() == {"managed": False, "items": []}


def test_someone_who_cant_open_a_task_asks_its_owner(tmp_path, monkeypatch):
    seen: list = []
    with TestClient(_app(tmp_path, monkeypatch, seen)) as c:
        alex = sign_in(c, "alex", "admin")
        kim = sign_in(c, "kim")
        t = c.post("/api/tasks", headers=alex, json={"title": "Plan", "project": "ME"}).json()
        assert c.get(f"/api/tasks/{t['key']}", headers=kim).status_code == 404
        assert c.post(f"/api/links/ask/{t['key']}", headers=kim).json() == {"asked": "alex"}
        inbox = c.get("/api/inbox", headers=alex).json()["notices"]
        assert inbox[0]["kind"] == "access" and inbox[0]["link"] == f"/browse/{t['key']}"
        assert c.post("/api/links/ask/NOPE-1", headers=kim).status_code == 404
