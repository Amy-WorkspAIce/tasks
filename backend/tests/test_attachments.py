"""Files attached to tasks (AMY-61)."""

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH
from tests.test_accounts import app_client, sign_in  # noqa: F401 - fixture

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
        assert list((tmp_path / "attachments").iterdir()) == []  # nothing half-written left


def test_purging_a_task_removes_its_files(client, tmp_path):
    key = new_task(client)
    a = client.post(f"/api/tasks/{key}/attachments", headers=AUTH,
                    files={"file": ("log.txt", b"hello", "text/plain")}).json()  # fmt: skip
    tid = client.get(f"/api/tasks/{key}", headers=AUTH).json()["id"]
    client.delete(f"/api/tasks/{key}", headers=AUTH)
    assert (tmp_path / "attachments" / a["id"]).is_file()  # still restorable from the trash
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
