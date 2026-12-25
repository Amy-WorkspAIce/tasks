"""Files attached to tasks (AMY-61)."""

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH
from tests.test_accounts import app_client, sign_in  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


def new_task(c, headers=AUTH, project=None):
    if project:
        c.post("/api/projects", json={"key": project, "name": project}, headers=headers)
    body = {"title": "Crash on start", **({"project": project} if project else {})}
    if not project:
        body["project"] = c.get("/api/projects", headers=headers).json()[0]["key"]
    return c.post("/api/tasks", json=body, headers=headers).json()["key"]


def test_attach_view_download_and_remove(client, tmp_path):
    key = new_task(client)
    r = client.post(f"/api/tasks/{key}/attachments", headers=AUTH,
                    files={"file": ("../../shot.png", PNG, "image/png")})  # fmt: skip
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["name"] == "shot.png" and a["size"] == len(PNG) and a["mime"] == "image/png"

    task = client.get(f"/api/tasks/{key}", headers=AUTH).json()
    assert [x["id"] for x in task["attachments"]] == [a["id"]]
    assert task["activity"][0]["field"] == "attachment" and task["activity"][0]["new"] == "shot.png"

    got = client.get(f"/api/tasks/{key}/attachments/{a['id']}", headers=AUTH)
    assert got.content == PNG and got.headers["content-type"] == "image/png"
    assert got.headers["content-disposition"].startswith("inline")
    assert got.headers["x-content-type-options"] == "nosniff"
    down = client.get(f"/api/tasks/{key}/attachments/{a['id']}?download=true", headers=AUTH)
    assert down.headers["content-disposition"].startswith("attachment")

    assert (tmp_path / "attachments" / a["id"]).is_file()
    assert client.delete(f"/api/tasks/{key}/attachments/{a['id']}", headers=AUTH).status_code == 204
    assert not (tmp_path / "attachments" / a["id"]).exists()
    assert client.get(f"/api/tasks/{key}", headers=AUTH).json()["attachments"] == []


def test_html_and_svg_are_never_served_as_pages(client):
    key = new_task(client)
    for name, mime in (("x.html", "text/html"), ("x.svg", "image/svg+xml")):
        a = client.post(f"/api/tasks/{key}/attachments", headers=AUTH,
                        files={"file": (name, b"<script>alert(1)</script>", mime)}).json()  # fmt: skip
        got = client.get(f"/api/tasks/{key}/attachments/{a['id']}", headers=AUTH)
        assert got.headers["content-type"] == "application/octet-stream"
        assert got.headers["content-disposition"].startswith("attachment")
        assert got.headers["content-security-policy"] == "sandbox"


def test_size_limit(tmp_path):
    from fastapi.testclient import TestClient

    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "x",
                        max_upload_mb=1)  # fmt: skip
    with TestClient(create_app(settings)) as c:
        key = new_task(c)
        r = c.post(f"/api/tasks/{key}/attachments", headers=AUTH,
                   files={"file": ("big.bin", b"x" * ((1 << 20) + 1), "application/x-big")})  # fmt: skip
        assert r.status_code == 413 and "1 MB" in r.json()["detail"]
        assert list((tmp_path / "attachments").iterdir()) == []


def test_purging_a_task_removes_its_files(client, tmp_path):
    key = new_task(client)
    a = client.post(f"/api/tasks/{key}/attachments", headers=AUTH,
                    files={"file": ("log.txt", b"hello", "text/plain")}).json()  # fmt: skip
    tid = client.get(f"/api/tasks/{key}", headers=AUTH).json()["id"]
    client.delete(f"/api/tasks/{key}", headers=AUTH)
    assert (tmp_path / "attachments" / a["id"]).is_file()
    assert client.delete(f"/api/tasks/{tid}?forever=true", headers=AUTH).status_code == 204
    assert not (tmp_path / "attachments" / a["id"]).exists()


def test_viewers_can_open_but_not_add(app_client):  # noqa: F811
    c = app_client
    alex, carol = sign_in(c, "alex", "admin"), sign_in(c, "carol")
    key = new_task(c, alex, "WEB")
    a = c.post(f"/api/tasks/{key}/attachments", headers=alex,
               files={"file": ("a.txt", b"hi", "text/plain")}).json()  # fmt: skip
    assert c.get(f"/api/tasks/{key}/attachments/{a['id']}", headers=carol).status_code == 404
    c.put(f"/api/shares/task/{key}", json={"username": "carol", "role": "viewer"}, headers=alex)
    assert c.get(f"/api/tasks/{key}/attachments/{a['id']}", headers=carol).content == b"hi"
    r = c.post(f"/api/tasks/{key}/attachments", headers=carol,
               files={"file": ("b.txt", b"no", "text/plain")})  # fmt: skip
    assert r.status_code in (403, 404)
    assert c.delete(f"/api/tasks/{key}/attachments/{a['id']}", headers=carol).status_code in (
        403,
        404,
    )


def test_amy_sees_attachments_in_get_task(client, mcp):
    key = new_task(client)
    client.post(f"/api/tasks/{key}/attachments", headers=AUTH,
                files={"file": ("crash.log", b"boom" * 600, "text/plain")})  # fmt: skip
    text, err = mcp.call("get_task", task=key)
    assert not err and "Attachments: crash.log (text/plain, 2 KB" in text


def test_amy_attaches_files(client, mcp):
    """AMY-114: Amy (and scripts) can put pictures and files on a task, and show them inline."""
    import base64

    key = new_task(client)
    text, err = mcp.call("attach_file", task=key, name="shot.png",
                         content_base64=base64.b64encode(PNG).decode())  # fmt: skip
    assert not err, text
    assert f"to {key}" in text and "![shot.png](attachment:" in text
    aid = text.rsplit("attachment:", 1)[1].rstrip(")")
    got = client.get(f"/api/tasks/{key}/attachments/{aid}", headers=AUTH)
    assert got.content == PNG and got.headers["content-type"] == "image/png"

    text, err = mcp.call("attach_file", task=key, text="line 1\nline 2", name="log.txt")
    assert not err and "text/plain" in text and "[log.txt](attachment:" in text
    assert not text.split("write ", 1)[1].startswith("!")

    task = client.get(f"/api/tasks/{key}", headers=AUTH).json()
    assert [a["author"] for a in task["attachments"]] == ["amy", "amy"]
    text, _ = mcp.call("list_attachments", task=key)
    assert "2 attachment(s)" in text and f"![shot.png](attachment:{aid})" in text
    text, _ = mcp.call("get_task", task=key)
    assert f"id {aid}" in text

    text, err = mcp.call("attach_file", task=key, name="x.png", content_base64="not base64!")
    assert err and "base64" in text
    text, err = mcp.call("attach_file", task=key, content_base64=base64.b64encode(b"x").decode())
    assert err and "name" in text
    text, err = mcp.call("attach_file", task=key, text="a", url="https://example.com/a.png")
    assert err and "exactly one" in text
    for url in ("http://127.0.0.1:8530/api/tasks", "http://localhost/x.png",
                "http://192.168.1.10/x.png", "file:///etc/passwd"):  # fmt: skip
        text, err = mcp.call("attach_file", task=key, url=url)
        assert err and ("inside your network" in text or "starts with" in text), (url, text)
    assert len(client.get(f"/api/tasks/{key}", headers=AUTH).json()["attachments"]) == 2


def test_a_link_that_rebinds_to_the_network_is_never_fetched(monkeypatch, tmp_path):
    import asyncio

    import httpx
    import pytest

    from app.attachments import AttachmentError, Attachments
    from app.db import Database

    answers = iter([["93.184.215.14"]] + [["192.168.50.132"]] * 5)

    async def resolve(self, host, port, **kw):
        return [(2, 1, 6, "", (a, port)) for a in next(answers)]

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", resolve)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://files.example/b.png"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        "httpx.AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler))
    )
    store = Attachments(Database(tmp_path / "t.db"), tmp_path / "files", 1 << 20)
    with pytest.raises(AttachmentError, match="inside your network"):
        asyncio.run(store.fetch("https://files.example/a.png"))
    assert seen == ["93.184.215.14"]
