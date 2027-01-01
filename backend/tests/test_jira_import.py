"""Import from Jira (AMY-57): a CSV export and Jira Cloud's API (faked), into Tasks."""

import json
import time

import httpx
import pytest
from amy_common.fetch import SafeTransport

from app.jira_import import JiraError
from app.jira_text import adf_to_md, wiki_to_md
from tests.conftest import AUTH

SITE = "https://team.atlassian.net"


def _wait(client, job_id: str) -> dict:
    for _ in range(200):
        job = client.get(f"/api/import/jira/{job_id}", headers=AUTH).json()
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("the import didn't finish")


def test_adf_to_markdown():
    doc = {"type": "doc", "content": [
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Plan"}]},
        {"type": "paragraph", "content": [
            {"type": "text", "text": "Ship ", "marks": []},
            {"type": "text", "text": "fast", "marks": [{"type": "strong"}]},
            {"type": "text", "text": " see "},
            {"type": "text", "text": "PH-1", "marks": [
                {"type": "link", "attrs": {"href": f"{SITE}/browse/PH-1"}}]},
            {"type": "hardBreak"},
            {"type": "mention", "attrs": {"text": "@Alex"}},
        ]},
        {"type": "bulletList", "content": [
            {"type": "listItem", "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "one"}]},
                {"type": "bulletList", "content": [{"type": "listItem", "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": "nested"}]}]}]},
            ]},
        ]},
        {"type": "codeBlock", "attrs": {"language": "py"}, "content": [{"type": "text", "text": "x = 1"}]},
        {"type": "mediaSingle", "content": [
            {"type": "media", "attrs": {"type": "file", "id": "m1", "alt": "shot.png"}}]},
        {"type": "taskList", "content": [
            {"type": "taskItem", "attrs": {"state": "DONE"}, "content": [{"type": "text", "text": "a"}]}]},
    ]}  # fmt: skip
    md = adf_to_md(doc, {"shot.png": "0123456789ab"}, SITE)
    assert "## Plan" in md
    assert "Ship **fast** see [PH-1](/browse/PH-1)  \n@Alex" in md
    assert "- one\n  - nested" in md
    assert "```py\nx = 1\n```" in md
    assert "![shot.png](attachment:0123456789ab)" in md
    assert "- [x] a" in md


def test_wiki_to_markdown():
    text = (
        "h1. Title\n*bold* and _it_ and {{code}}\n* one\n** two\n# first\n"
        "[Docs|https://example.com] [PH-1|https://team.atlassian.net/browse/PH-1]\n"
        "{code:java}\nint x;\n{code}\n!pic.png|thumbnail!\n||a||b||\n|1|2|"
    )
    md = wiki_to_md(text, {"pic.png": "0123456789ab"}, SITE)
    assert "# Title" in md
    assert "**bold** and *it* and `code`" in md
    assert "- one\n   - two\n1. first" in md
    assert "[Docs](https://example.com) [PH-1](/browse/PH-1)" in md
    assert "```java\nint x;\n```" in md
    assert "![pic.png](attachment:0123456789ab)" in md
    assert "| a | b |\n| --- | --- |\n| 1 | 2 |" in md


HEAD = [
    "Summary", "Issue key", "Issue id", "Issue Type", "Status", "Status Category", "Project key",
    "Project name", "Priority", "Assignee", "Assignee Id", "Reporter", "Reporter Id", "Created",
    "Updated", "Resolved", "Due date", "Labels", "Labels", "Description", "Comment", "Comment",
    "Parent", "Sprint", "Sprint", "Custom field (Story point estimate)",
    "Outward issue link (Blocks)", "Inward issue link (Relates)",
]  # fmt: skip


def _csv() -> bytes:
    import csv
    import io

    rows = [
        ["Launch", "PH-1", "1001", "Epic", "In Progress", "In Progress", "PH", "ProjectzHub",
         "High", "Alex Doe", "a1", "Sam", "s1", "02/Jan/24 3:04 PM", "03/Jan/24 9:00 AM", "",
         "2024-02-01", "launch", "", "h2. Goal\nShip *it*", "", "", "", "", "", "", "", ""],
        ["Sign-up page", "PH-2", "1002", "Story", "Done", "Done", "PH", "ProjectzHub",
         "Medium", "", "", "Sam", "s1", "04/Jan/24 10:00 AM", "05/Jan/24 10:00 AM",
         "05/Jan/24 10:00 AM", "", "web", "ui", "Form with email",
         "04/Jan/24 11:00 AM;a1;Looks *good*", "04/Jan/24 12:00 PM;s1;Thanks", "1001",
         "Sprint 1", "Sprint 2", "3", "", "PH-5"],
        ["Crash on submit", "PH-5", "1005", "Bug", "To Do", "To Do", "PH", "ProjectzHub",
         "Highest", "Alex Doe", "a1", "Sam", "s1", "06/Jan/24 10:00 AM", "06/Jan/24 10:00 AM",
         "", "", "", "", "", "", "", "1001", "Sprint 2", "", "", "PH-2", ""],
        ["Research", "PH-6", "1006", "Spike", "Blocked", "In Progress", "PH", "ProjectzHub",
         "", "", "", "Sam", "s1", "07/Jan/24 10:00 AM", "07/Jan/24 10:00 AM", "", "", "", "",
         "", "", "", "", "", "", "", "", ""],
    ]  # fmt: skip
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HEAD)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def _import_csv(client, key="PH"):
    r = client.post("/api/import/jira/csv", headers=AUTH,
                    files={"file": ("jira.csv", _csv(), "text/csv")})  # fmt: skip
    assert r.status_code == 200, r.text
    staged = r.json()
    r = client.post("/api/import/jira", headers=AUTH, json={
        "file": staged["file"], "projects": [{"jira": "PH", "key": key}],
    })  # fmt: skip
    assert r.status_code == 202, r.text
    return staged, _wait(client, r.json()["id"])


def test_csv_import(client):
    staged, job = _import_csv(client)
    assert staged["projects"][0]["key"] == "PH"
    assert staged["projects"][0]["suggested"] == "PH"
    assert staged["projects"][0]["issues"] == 4
    assert job["state"] == "done", job
    assert job["projects"] == [{"jira": "PH", "key": "PH", "name": "ProjectzHub",
                                "imported": 4, "skipped": 0}]  # fmt: skip

    p = client.get("/api/projects/PH", headers=AUTH).json()
    names = [s["name"] for s in p["statuses"]]
    assert names[0] == "To Do" and names[-1] == "Done" and "Blocked" in names

    epic = client.get("/api/tasks/PH-1", headers=AUTH).json()
    assert epic["type"] == "epic" and epic["priority"] == "high"
    assert epic["assignee"] == "Alex Doe"
    assert epic["description"] == "## Goal\nShip **it**"
    assert epic["due"] == "2024-02-01"
    assert {c["key"] for c in epic["children"]} == {"PH-2", "PH-5"}

    story = client.get("/api/tasks/PH-2", headers=AUTH).json()
    assert story["status"] == "done" and story["estimate"] == 3
    assert story["labels"] == ["web", "ui"]
    assert [c["body"] for c in story["comments"]] == ["Looks **good**", "Thanks"]
    assert story["comments"][0]["author"] == "Alex Doe"
    rel = {(r["relation"], r["task"]["key"]) for r in story["relations"]}
    assert rel == {("blocked by", "PH-5"), ("relates to", "PH-5")}
    assert story["sprint"]["name"] == "Sprint 2"
    assert story["aliases"] == ["PH-2"]

    spike = client.get("/api/tasks/PH-6", headers=AUTH).json()
    assert spike["type"] == "task" and "spike" in spike["labels"]

    new = client.post("/api/tasks", headers=AUTH, json={"project": "PH", "title": "Next"})
    assert new.json()["key"] == "PH-7"

    _, again = _import_csv(client)
    assert again["state"] == "done"
    assert again["projects"][0]["imported"] == 0 and again["projects"][0]["skipped"] == 4
    tasks = client.get("/api/tasks", params={"project": "PH"}, headers=AUTH).json()
    assert len(tasks) == 5


def test_csv_import_under_another_key_keeps_jira_keys(client):
    client.post("/api/projects", headers=AUTH, json={"key": "PH", "name": "Taken"})
    r = client.post("/api/import/jira/csv", headers=AUTH,
                    files={"file": ("jira.csv", _csv(), "text/csv")})  # fmt: skip
    assert r.json()["projects"][0]["suggested"] == "PH2"
    bad = client.post("/api/import/jira", headers=AUTH, json={
        "file": r.json()["file"], "projects": [{"jira": "PH", "key": "PH"}]})  # fmt: skip
    assert bad.status_code == 400 and "already a project" in bad.json()["detail"]
    _, job = _import_csv(client, key="OLD")
    assert job["state"] == "done", job
    t = client.get("/api/tasks/PH-5", headers=AUTH)
    assert t.status_code == 200 and t.json()["key"] == "OLD-5"


def test_csv_import_refuses_other_files(client):
    r = client.post("/api/import/jira/csv", headers=AUTH,
                    files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")})  # fmt: skip
    assert r.status_code == 400 and "Jira CSV export" in r.json()["detail"]
    r = client.post("/api/import/jira", headers=AUTH,
                    json={"file": "nope", "projects": [{"jira": "PH"}]})  # fmt: skip
    assert r.status_code == 400 and "expired" in r.json()["detail"]


def _adf(text: str, extra: list | None = None) -> dict:
    return {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": text}]}, *(extra or [])]}  # fmt: skip


ISSUES = [
    {"id": "10", "key": "WEB-1", "fields": {
        "summary": "Site", "issuetype": {"name": "Epic"},
        "status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
        "priority": {"name": "Medium"}, "assignee": {"displayName": "Alex Doe"},
        "reporter": {"displayName": "Sam"}, "labels": [], "components": [{"name": "Front"}],
        "created": "2024-01-02T03:04:05.000+0000", "updated": "2024-01-03T03:04:05.000+0000",
        "description": _adf("The site", [{"type": "mediaSingle", "content": [
            {"type": "media", "attrs": {"type": "file", "id": "m", "alt": "plan.png"}}]}]),
        "attachment": [{"filename": "plan.png", "mimeType": "image/png", "size": 4,
                        "content": f"{SITE}/rest/api/3/attachment/content/1"}],
        "comment": {"comments": [], "total": 0},
        "customfield_10020": [{"name": "Sprint 3", "state": "active",
                               "startDate": "2024-01-01T00:00:00.000Z", "goal": "Go"}],
    }},
    {"id": "11", "key": "WEB-2", "fields": {
        "summary": "Header", "issuetype": {"name": "Story"},
        "status": {"name": "Done", "statusCategory": {"key": "done"}},
        "priority": {"name": "Lowest"}, "parent": {"key": "WEB-1"},
        "resolutiondate": "2024-01-04T00:00:00.000+0000",
        "created": "2024-01-02T03:04:05.000+0000", "description": None,
        "customfield_10016": 5,
        "issuelinks": [{"type": {"name": "Duplicate"}, "outwardIssue": {"key": "WEB-3"}}],
        "comment": {"comments": [{"author": {"displayName": "Sam"}, "body": _adf("first"),
                                  "created": "2024-01-02T05:00:00.000+0000"}], "total": 2},
    }},
    {"id": "12", "key": "WEB-3", "fields": {
        "summary": "Old header", "issuetype": {"name": "Sub-task"},
        "status": {"name": "To Do", "statusCategory": {"key": "new"}},
        "parent": {"key": "WEB-2"}, "created": "2024-01-02T03:04:05.000+0000",
        "issuelinks": [{"type": {"name": "Duplicate"}, "inwardIssue": {"key": "WEB-2"}}],
    }},
]  # fmt: skip


def _fake_jira(seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if request.headers["host"] == "api.media.atlassian.com":
            return httpx.Response(200, content=b"\x89PNG")
        if request.headers.get("authorization") is None:
            return httpx.Response(401)
        if path == "/rest/api/3/project/search":
            return httpx.Response(200, json={"values": [{"key": "WEB", "name": "Website"}],
                                             "isLast": True})  # fmt: skip
        if path == "/rest/api/3/project/WEB":
            return httpx.Response(200, json={"key": "WEB", "name": "Website"})
        if path == "/rest/api/3/project/WEB/statuses":
            return httpx.Response(200, json=[{"name": "Story", "statuses": [
                {"name": "Done", "statusCategory": {"key": "done"}},
                {"name": "To Do", "statusCategory": {"key": "new"}},
                {"name": "In Progress", "statusCategory": {"key": "indeterminate"}}]}])  # fmt: skip
        if path == "/rest/api/3/field":
            return httpx.Response(200, json=[
                {"id": "customfield_10020", "name": "Sprint",
                 "schema": {"custom": "com.pyxis.greenhopper.jira:gh-sprint"}},
                {"id": "customfield_10016", "name": "Story point estimate", "schema": {}}])  # fmt: skip
        if path == "/rest/api/3/search/approximate-count":
            return httpx.Response(200, json={"count": 3})
        if path == "/rest/api/3/search/jql":
            body = json.loads(request.content)
            if body["maxResults"] == 1:
                return httpx.Response(200, json={"issues": [ISSUES[-1]]})
            if body.get("nextPageToken") == "p2":
                return httpx.Response(200, json={"issues": ISSUES[2:], "isLast": True})
            return httpx.Response(200, json={"issues": ISSUES[:2], "nextPageToken": "p2"})
        if path == "/rest/api/3/issue/WEB-2/comment":
            return httpx.Response(200, json={"total": 2, "comments": [
                {"author": {"displayName": "Sam"}, "body": _adf("first"),
                 "created": "2024-01-02T05:00:00.000+0000"},
                {"author": {"displayName": "Alex Doe"}, "body": _adf("second"),
                 "created": "2024-01-02T06:00:00.000+0000"}]})  # fmt: skip
        if path == "/rest/api/3/attachment/content/1":
            return httpx.Response(302, headers={
                "location": "https://api.media.atlassian.com/file/1/binary?token=t"})  # fmt: skip
        return httpx.Response(404)

    return SafeTransport(resolver=_public, transport=httpx.MockTransport(handler))


async def _public(host: str, port: int) -> list[str]:
    return ["104.192.141.1"]


def test_cloud_import(client):
    seen: list = []
    jira = client.app.state.jira
    transport = _fake_jira(seen)
    cloud = {"site": "team.atlassian.net", "email": "a@b.c", "token": "tok"}

    async def preview():
        return await jira.preview_cloud(cloud["site"], cloud["email"], cloud["token"], transport)

    found = client.portal.call(preview)
    assert found["projects"] == [
        {"key": "WEB", "name": "Website", "suggested": "WEB", "resume": False}
    ]

    async def start():
        return jira.start("you", [{"jira": "WEB", "key": "WEB"}], cloud=cloud,
                          transport=transport).id  # fmt: skip

    job = _wait(client, client.portal.call(start))
    assert job["state"] == "done", job
    assert job["projects"][0]["imported"] == 3

    epic = client.get("/api/tasks/WEB-1", headers=AUTH).json()
    att = epic["attachments"][0]
    assert att["name"] == "plan.png" and att["size"] == 4
    assert epic["description"] == f"The site\n\n![plan.png](attachment:{att['id']})"
    assert epic["labels"] == ["front"] and epic["sprint"]["state"] == "active"
    media = [r for r in seen if r.headers["host"] == "api.media.atlassian.com"]
    assert media and "authorization" not in media[0].headers

    story = client.get("/api/tasks/WEB-2", headers=AUTH).json()
    assert story["parent"]["key"] == "WEB-1" and story["priority"] == "low"
    assert story["estimate"] == 5 and story["status"] == "done"
    assert [c["body"] for c in story["comments"]] == ["first", "second"]
    assert [(r["relation"], r["task"]["key"]) for r in story["relations"]] == [
        ("duplicates", "WEB-3")
    ]
    sub = client.get("/api/tasks/WEB-3", headers=AUTH).json()
    assert sub["parent"]["key"] == "WEB-2"


def test_cloud_only_for_atlassian_sites(client):
    r = client.post("/api/import/jira/projects", headers=AUTH,
                    json={"site": "http://192.168.1.5", "email": "a@b.c", "token": "t"})  # fmt: skip
    assert r.status_code == 400 and "atlassian.net" in r.json()["detail"]


def test_cloud_import_never_reaches_a_rebound_address(client):
    seen: list = []
    answers = iter([["104.192.141.1"]] + [["192.168.50.132"]] * 20)

    async def rebinding(host: str, port: int) -> list[str]:
        return next(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(200, json={"values": [], "isLast": True})

    transport = SafeTransport(resolver=rebinding, transport=httpx.MockTransport(handler))
    jira = client.app.state.jira
    cloud = {"site": "acme.atlassian.net", "email": "a@b.c", "token": "t"}

    async def preview():
        return await jira.preview_cloud(cloud["site"], cloud["email"], cloud["token"], transport)

    assert client.portal.call(preview)["projects"] == []
    with pytest.raises(JiraError, match="inside your network"):
        client.portal.call(preview)
    assert "192.168.50.132" not in seen
