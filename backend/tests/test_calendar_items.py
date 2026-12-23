"""Each person's Tasks as live calendar items, for the Calendar app (AMY-215)."""

import datetime as dt

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH
from tests.test_accounts import SECRET, sign_in

TODAY = dt.date.today()
TOMORROW = TODAY + dt.timedelta(days=1)
RANGE = f"start={TODAY - dt.timedelta(days=7)}&end={TODAY + dt.timedelta(days=30)}"


def app(tmp_path) -> TestClient:
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    return TestClient(create_app(settings))


def items(c: TestClient, headers: dict, show: str = "assigned") -> dict:
    r = c.get(f"/api/me/calendar-items?{RANGE}&show={show}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_dated_tasks_with_progress_and_blocks(client):
    c = client
    epic = c.post("/api/tasks", json={"project": "ME", "title": "Launch",
                                      "start": str(TODAY), "due": str(TOMORROW)},
                  headers=AUTH).json()  # fmt: skip
    for i, title in enumerate(("Copy", "Pictures", "Send")):
        sub = c.post("/api/tasks", json={"project": "ME", "title": title, "parent_id": epic["key"]},
                     headers=AUTH).json()  # fmt: skip
        if i == 0:
            c.post(f"/api/tasks/{sub['key']}/complete", headers=AUTH)
    late = c.post("/api/tasks", json={"project": "ME", "title": "Old bill",
                                      "due": str(TODAY - dt.timedelta(days=2))},
                  headers=AUTH).json()  # fmt: skip
    c.post("/api/tasks", json={"project": "ME", "title": "No date"}, headers=AUTH)
    c.post("/api/planner/blocks", json={"task": epic["key"], "start": "09:00", "day": "tomorrow"},
           headers=AUTH)  # fmt: skip

    got = items(c, AUTH)
    by = {i["title"]: i for i in got["items"]}
    assert set(by) == {"Launch", "Old bill"}
    assert by["Launch"]["start"] == str(TODAY) and by["Launch"]["end"] == str(TOMORROW)
    assert by["Launch"]["progress"] == {"done": 1, "total": 3}
    assert by["Old bill"]["overdue"] and not by["Old bill"]["done"]
    assert by["Old bill"]["path"] == f"/?task={late['key']}"
    assert [b["title"] for b in got["blocks"]] == ["Launch"]
    assert got["blocks"][0]["start"] == "09:00"

    c.post(f"/api/tasks/{late['key']}/complete", headers=AUTH)
    again = {i["title"]: i for i in items(c, AUTH)["items"]}
    assert again["Old bill"]["done"] and not again["Old bill"]["overdue"]


def test_bad_ranges_are_refused(client):
    for q in ("start=nope&end=2026-01-01", "start=2026-02-01&end=2026-01-01",
              "start=2026-01-01&end=2028-01-01"):  # fmt: skip
        assert client.get(f"/api/me/calendar-items?{q}", headers=AUTH).status_code == 400


def test_the_key_works_as_one_person_and_sees_only_theirs(tmp_path):
    with app(tmp_path) as c:
        alex, sam = sign_in(c, "alex", "admin"), sign_in(c, "sam")
        c.post("/api/quick", json={"text": f"Alex's own due {TOMORROW}"}, headers=alex)
        c.post("/api/quick", json={"text": f"Sam's secret due {TOMORROW}"}, headers=sam)
        p = c.post("/api/projects", json={"key": "WEB", "name": "Website"}, headers=alex).json()
        c.put(f"/api/shares/project/{p['key']}", json={"username": "sam", "role": "editor"},
              headers=alex)  # fmt: skip
        mine = c.post("/api/tasks", json={"project": "WEB", "title": "Fix login",
                                          "due": str(TOMORROW), "assignee": "sam"},
                      headers=alex).json()  # fmt: skip
        c.post("/api/tasks", json={"project": "WEB", "title": "Alex's page",
                                   "due": str(TOMORROW), "assignee": "alex"},
               headers=alex)  # fmt: skip

        as_sam = AUTH | {"X-Amy-As": "sam"}
        titles = {i["title"] for i in items(c, as_sam)["items"]}
        assert titles == {"Sam's secret", "Fix login"}
        everything = {i["title"] for i in items(c, as_sam, "assigned,projects")["items"]}
        assert everything == {"Sam's secret", "Fix login", "Alex's page"}
        as_alex = {i["title"] for i in items(c, AUTH | {"X-Amy-As": "alex"})["items"]}
        assert "Sam's secret" not in as_alex and "Alex's own" in as_alex
        feed = c.post("/api/me/calendar-feed", headers=alex).json()
        text = c.get(feed["path"]).text
        assert "Alex's own" in text and "Sam's secret" not in text

        c.post("/api/watches", json={"target": mine["key"]}, headers=alex)
        watching = {i["title"]: i["why"] for i in items(c, alex, "watching")["items"]}
        assert watching == {"Fix login": "watching"}

        stranger = items(c, AUTH | {"X-Amy-As": "kim"})["items"]
        assert stranger == []
        assert c.get(f"/api/me/calendar-items?{RANGE}",
                     headers=AUTH | {"X-Amy-As": "no spaces"}).status_code == 400  # fmt: skip
        assert c.get(f"/api/me/calendar-items?{RANGE}",
                     headers=sam | {"X-Amy-As": "alex"}).json()["items"] != items(
            c, AUTH | {"X-Amy-As": "alex"})["items"]  # fmt: skip
