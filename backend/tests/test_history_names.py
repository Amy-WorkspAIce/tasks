from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

from .conftest import AUTH


def test_claim_turns_old_you_and_me_into_the_owner(client):
    tid = client.post("/api/tasks", json={"project": "ME", "title": "Old work", "assignee": "me"},
                      headers=AUTH).json()["key"]  # fmt: skip
    client.post(f"/api/tasks/{tid}/comments", json={"body": "note"}, headers=AUTH)
    db = client.app.state.tracker.db
    with db.connect() as conn:
        conn.execute("UPDATE comments SET author = 'you'")
        conn.execute("UPDATE activity SET author = 'you'")
        conn.execute("UPDATE tasks SET created_by = 'you', updated_by = 'me', assignee = 'me'")
    access = client.app.state.access
    access.claim("alex")
    with db.connect() as conn:
        left = conn.execute(
            "SELECT (SELECT COUNT(*) FROM comments WHERE author IN ('you','me'))"
            " + (SELECT COUNT(*) FROM activity WHERE author IN ('you','me'))"
            " + (SELECT COUNT(*) FROM tasks WHERE created_by IN ('you','me')"
            "    OR updated_by IN ('you','me') OR assignee = 'me')"
        ).fetchone()[0]
        task = conn.execute(
            "SELECT created_by, assignee FROM tasks WHERE title = 'Old work'"
        ).fetchone()
    assert left == 0
    assert tuple(task) == ("alex", "alex")
    assert access.name_old_history() == 0


def test_it_runs_at_startup_for_an_owner_set_before(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "no-static")
    with TestClient(create_app(settings)) as c:
        c.post("/api/tasks", json={"project": "ME", "title": "Before"}, headers=AUTH)
        db = c.app.state.tracker.db
        with db.connect() as conn:
            conn.execute("UPDATE tasks SET created_by = 'you'")
        c.app.state.access.id.set_meta("owner", "sam")
    with TestClient(create_app(settings)) as c:
        with c.app.state.tracker.db.connect() as conn:
            assert (
                conn.execute("SELECT created_by FROM tasks WHERE title = 'Before'").fetchone()[0]
                == "sam"
            )
