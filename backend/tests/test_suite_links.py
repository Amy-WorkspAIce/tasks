"""Linked documents' real titles from Docs, Sheets and Slides (AMY-45)."""

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH


def fake_apps(calls: list):
    def handle(req: httpx.Request) -> httpx.Response:
        calls.append((req.url.host, req.url.path, req.headers.get("authorization")))
        if req.url.path == "/api/documents/abc123":
            return httpx.Response(200, json={"id": "abc123", "title": "Q3 plan (final)"})
        if req.url.path == "/api/workbooks/wb1":
            return httpx.Response(200, json={"id": "wb1", "title": "Budget"})
        return httpx.Response(404, json={"detail": "Not found"})

    return handle


def test_links_show_their_live_titles(tmp_path):
    calls: list = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake_apps(calls)))
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "x",
                        docs_url="http://docs:8500", docs_key="docs-key",
                        sheets_url="http://sheets:8510", sheets_key="sheets-key")  # fmt: skip
    with TestClient(create_app(settings, http=http)) as c:
        assert c.get("/api/system", headers=AUTH).json()["suite_apps"] == ["docs", "sheets"]
        project = c.get("/api/projects", headers=AUTH).json()[0]["key"]
        key = c.post("/api/tasks", json={"project": project, "title": "Plan"}, headers=AUTH).json()[
            "key"
        ]
        links = [
            {"url": "http://192.168.50.132:8500/d/abc123"},  # default title "Document"
            {"url": "http://192.168.50.132:8510/w/wb1", "title": "My budget"},
            {"url": "http://192.168.50.132:8500/d/gone99"},
            {"url": "http://192.168.50.132:8520/d/deck1"},  # Slides isn't connected
            {"url": "https://example.com/spec"},
        ]
        out = c.patch(f"/api/tasks/{key}", json={"links": links}, headers=AUTH).json()["links"]
        assert out[0]["title"] == "Document" and out[0]["live_title"] == "Q3 plan (final)"
        assert out[1]["title"] == "My budget" and out[1]["live_title"] == "Budget"
        assert out[2].get("missing") is True
        assert "live_title" not in out[3] and "live_title" not in out[4]
        assert ("docs", "/api/documents/abc123", "Bearer docs-key") in calls
        assert all(h != "example.com" for h, *_ in calls)

        n = len(calls)
        assert c.get(f"/api/tasks/{key}", headers=AUTH).json()["links"][0]["live_title"]
        assert len(calls) == n  # cached
        # Stored links keep what was typed; live titles are only added when shown.
        assert "live_title" not in c.app.state.tracker.task(key)["links"][0]


def test_without_the_apps_nothing_is_asked(client):
    project = client.get("/api/projects", headers=AUTH).json()[0]["key"]
    key = client.post("/api/tasks", json={"project": project, "title": "x"}, headers=AUTH).json()[
        "key"
    ]
    out = client.patch(f"/api/tasks/{key}", json={"links": ["http://h:8500/d/abc"]},
                       headers=AUTH).json()["links"]  # fmt: skip
    assert out == [{"url": "http://h:8500/d/abc", "title": "Document", "kind": "docs"}]
