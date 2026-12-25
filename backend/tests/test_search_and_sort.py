"""AMY-212: Home's search reaches tasks and notes through the shared search API, and the
notes list sorts like Home's Files page (pinned notes still on top)."""

import json
from pathlib import Path

from tests.conftest import AUTH


def test_the_manifest_declares_search():
    manifest = json.loads((Path(__file__).parents[2] / "amy-app.json").read_text("utf-8"))
    assert manifest["search"] == "/api/search/items"


def test_search_finds_tasks_and_notes(client):
    client.post("/api/projects", json={"key": "WEB", "name": "Website"}, headers=AUTH)
    client.post("/api/tasks", json={"project": "WEB", "title": "Launch the pricing page"},
                headers=AUTH)  # fmt: skip
    client.post("/api/notes", json={"title": "Pricing ideas", "body": "Three tiers"}, headers=AUTH)
    got = client.get("/api/search/items?q=pricing", headers=AUTH).json()["items"]
    kinds = {i["kind"]: i for i in got}
    assert kinds["task"]["title"] == "Launch the pricing page"
    assert kinds["task"]["open"] == f"/browse/{kinds['task']['id']}"
    assert kinds["note"]["title"] == "Pricing ideas" and kinds["note"]["snippet"] == "Three tiers"
    assert kinds["note"]["open"].startswith("/notes/")
    assert client.get("/api/search/items?q=nothing-like-this", headers=AUTH).json()["items"] == []


def test_notes_sort_like_home_with_pinned_on_top(client, mcp):
    ids = {}
    for title in ("banana", "Apple", "cherry"):
        ids[title] = client.post("/api/notes", json={"title": title}, headers=AUTH).json()["id"]

    def titles(q):
        return [n["title"] for n in client.get(f"/api/notes?{q}", headers=AUTH).json()]

    assert titles("sort=name") == ["Apple", "banana", "cherry"]
    assert titles("sort=name&dir=desc") == ["cherry", "banana", "Apple"]
    client.patch(f"/api/notes/{ids['cherry']}", json={"pinned": True}, headers=AUTH)
    assert titles("sort=name") == ["cherry", "Apple", "banana"]
    assert client.get("/api/notes?sort=colour", headers=AUTH).status_code == 400
    text, err = mcp.call("list_notes", sort="name")
    assert not err and text.index('"Apple"') < text.index('"banana"')
    _, err = mcp.call("list_notes", sort="colour")
    assert err
