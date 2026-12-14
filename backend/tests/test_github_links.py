"""GitHub links on tasks (AMY-60), against a stand-in GitHub API."""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.github import clean_sources, mentions
from app.main import create_app
from tests.conftest import AUTH


def fake_github(calls: list):
    def handle(req: httpx.Request) -> httpx.Response:
        calls.append((req.url.path, dict(req.url.params), req.headers.get("authorization")))
        path = req.url.path
        if path == "/user":
            if req.headers.get("authorization") != "Bearer ghp_good":
                return httpx.Response(401, json={"message": "Bad credentials"})
            return httpx.Response(200, json={"login": "alex"})
        if path == "/search/issues":
            return httpx.Response(200, json={"items": [
                {"repository_url": "https://api.github.com/repos/o/web", "number": 5,
                 "title": "WEB-1: fix the crash", "body": "", "state": "closed", "draft": False,
                 "pull_request": {"merged_at": "2026-12-01T00:00:00Z"}, "user": {"login": "sam"},
                 "html_url": "https://github.com/o/web/pull/5", "updated_at": "2026-12-01"},
                {"repository_url": "https://api.github.com/repos/o/web", "number": 6,
                 "title": "Unrelated", "body": "mentions WEB-10 only", "state": "open",
                 "pull_request": {}, "user": {"login": "sam"},
                 "html_url": "https://github.com/o/web/pull/6"},
            ]})  # fmt: skip
        if path == "/search/commits":
            return httpx.Response(200, json={"items": [
                {"sha": "abcdef1234", "commit": {"message": "Fix crash (web-1)\n\nmore",
                 "author": {"name": "Sam"}, "committer": {"date": "2026-12-01"}},
                 "author": {"login": "sam"}, "repository": {"full_name": "o/web"},
                 "html_url": "https://github.com/o/web/commit/abcdef1234"},
            ]})  # fmt: skip
        if path == "/repos/o/web/branches":
            return httpx.Response(200, json=[{"name": "main"}, {"name": "web-1-crash"},
                                             {"name": "WEB-11-other"}])  # fmt: skip
        return httpx.Response(404, json={"message": "Not Found"})

    return handle


@pytest.fixture
def gh_client(tmp_path):
    calls: list = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake_github(calls)))
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "x")
    with TestClient(create_app(settings, http=http)) as c:
        c.calls = calls
        yield c


def test_sources_and_mentions():
    assert clean_sources("https://github.com/o/web, o2 https://github.com/orgs/Amy-WorkspAIce") == [
        "o/web", "o2", "Amy-WorkspAIce"]  # fmt: skip
    with pytest.raises(ValueError):
        clean_sources(["not a repo!"])
    word = mentions("WEB-1")
    assert word.search("fix web-1") and word.search("WEB_1 branch") and word.search("(WEB-1)")
    assert not word.search("WEB-10") and not word.search("XWEB-1")


def test_links_on_a_task(gh_client, tmp_path):
    c = gh_client
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=AUTH)
    key = c.post("/api/tasks", json={"project": "WEB", "title": "Crash"}, headers=AUTH).json()[
        "key"
    ]
    # No places to look yet: nothing asked of GitHub.
    assert c.get(f"/api/tasks/{key}/github", headers=AUTH).json()["sources"] == []
    r = c.patch("/api/projects/WEB", json={"github": ["https://github.com/o/web"]}, headers=AUTH)
    assert r.json()["github"] == ["o/web"]
    # Without a token, public repos still work (the stand-in answers without one too).
    assert c.get(f"/api/tasks/{key}/github", headers=AUTH).json()["pulls"][0]["number"] == 5
    assert c.calls[-1][2] is None
    c.app.state.github._cache.clear()

    assert c.put("/api/github", json={"token": "ghp_bad_one"}, headers=AUTH).status_code == 400
    status = c.put("/api/github", json={"token": "ghp_good"}, headers=AUTH).json()
    assert status == {"token_set": True, "login": "alex", "source": "ui"}
    assert "ghp_good" not in c.get("/api/github", headers=AUTH).text
    assert (tmp_path / "secrets" / "github.json").is_file()

    links = c.get(f"/api/tasks/{key}/github", headers=AUTH).json()
    assert [(p["number"], p["state"]) for p in links["pulls"]] == [(5, "merged")]
    assert [x["sha"] for x in links["commits"]] == ["abcdef1"]
    assert [b["name"] for b in links["branches"]] == ["web-1-crash"]
    search = [p for p in c.calls if p[0] == "/search/issues"][-1]
    assert search[1]["q"] == '"WEB-1" is:pr repo:o/web' and search[2] == "Bearer ghp_good"

    n = len(c.calls)
    c.get(f"/api/tasks/{key}/github", headers=AUTH)
    assert len(c.calls) == n  # cached

    assert c.delete("/api/github", headers=AUTH).json()["token_set"] is False


def test_bad_sources_are_refused(gh_client):
    c = gh_client
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=AUTH)
    r = c.patch("/api/projects/WEB", json={"github": ["o/web", "bad repo name!"]}, headers=AUTH)
    assert r.status_code == 400 and "isn't a GitHub repo" in r.json()["detail"]
