"""Backup, restore and export (AMY-63)."""

import csv
import io
import zipfile

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH
from tests.test_attachments import PNG


def test_export_is_readable_and_has_no_secrets(client):
    client.post("/api/projects", headers=AUTH, json={"key": "WEB", "name": "Website"})
    t = client.post("/api/tasks", headers=AUTH, json={
        "project": "WEB", "title": "Fix login", "description": "It **fails**.", "priority": "high",
        "labels": ["auth"], "checklist": [{"text": "Repro", "done": True}]}).json()  # fmt: skip
    client.post(f"/api/tasks/{t['key']}/comments", headers=AUTH, json={"body": "On it."})
    client.post(f"/api/tasks/{t['key']}/attachments", headers=AUTH,
                files={"file": ("shot.png", PNG, "image/png")})  # fmt: skip
    client.post(
        "/api/notes", headers=AUTH, json={"title": "Plan: Q1", "body": "Ship it.", "project": "WEB"}
    )
    client.post("/api/service-keys", headers=AUTH, json={"name": "ci", "role": "editor"})

    r = client.get("/api/export", headers=AUTH)
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    rows = list(csv.DictReader(io.StringIO(z.read("projects/WEB - Website/tasks.csv").decode())))
    assert (
        rows[0]["key"] == "WEB-1" and rows[0]["status"] == "To do" and rows[0]["labels"] == "auth"
    )
    page = z.read("projects/WEB - Website/WEB-1 - Fix login.md").decode()
    assert "# WEB-1: Fix login" in page and "It **fails**." in page and "- [x] Repro" in page
    assert "On it." in page and "**Priority:** high" in page
    assert z.read("notes/WEB/Plan- Q1.md").decode().startswith("# Plan: Q1")
    assert z.read("attachments/WEB-1/shot.png") == PNG
    assert "database/tasks.json" in names and "database/service_keys.json" not in names
    assert "database/sessions.json" not in names
    everything = b"".join(z.read(n) for n in names)
    assert b"test-key" not in everything and b"key_hash" not in everything

    # Only the app's own key: not people or service keys.
    assert client.get("/api/export").status_code == 401


def test_backup_and_restore(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "x")
    with TestClient(create_app(settings)) as c:
        c.post("/api/projects", headers=AUTH, json={"key": "WEB", "name": "Website"})
        assert c.post(
            "/api/tasks", headers=AUTH, json={"project": "WEB", "title": "Keep me"}
        ).is_success
        backup = c.get("/api/backup", headers=AUTH)
        assert backup.status_code == 200
        c.post(
            "/api/tasks", headers=AUTH, json={"project": "WEB", "title": "Made after the backup"}
        )
        staged = c.post("/api/backup/restore", headers=AUTH, content=backup.content)
        assert staged.status_code == 200 and staged.json()["backup"]["app"] == "tasks"
    # The restart (the hub does it) swaps the backup in.
    with TestClient(create_app(settings)) as c:
        r = c.get("/api/tasks", headers=AUTH)
        titles = [t["title"] for t in r.json()]
        assert "Keep me" in titles and "Made after the backup" not in titles
    assert (tmp_path / ".restore-previous" / "tasks.db").is_file()  # the old data is kept
