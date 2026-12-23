"""Several reminders per task, relative ones that move with the dates (AMY-105)."""

import asyncio
import datetime as dt

from app import quick
from tests.conftest import AUTH


def test_relative_reminders_fire_once_and_move_with_the_due_date(client):
    c = client
    r = c.post("/api/tasks", headers=AUTH, json={
        "project": "ME", "title": "Pay rent", "due": "2027-04-10",
        "reminders": [{"before": 1440, "of": "due"}, {"before": 0, "of": "due"},
                      {"at": "2027-04-01T18:30"}]})  # fmt: skip
    assert r.status_code == 201, r.text
    assert len(r.json()["reminders"]) == 3
    n = c.app.state.notifier

    def tick(when: str) -> list[str]:
        return asyncio.run(n.tick(dt.datetime.fromisoformat(when)))["reminders"]

    assert tick("2027-04-01T18:29") == []
    assert tick("2027-04-01T18:30") == ["ME-1"]
    assert tick("2027-04-09T08:59") == []
    assert tick("2027-04-09T09:00") == ["ME-1"]
    assert tick("2027-04-09T09:05") == []
    c.patch("/api/tasks/ME-1", headers=AUTH, json={"due": "2027-04-12"})
    assert tick("2027-04-10T09:00") == []
    assert tick("2027-04-11T09:00") == ["ME-1"]
    assert tick("2027-04-12T09:00") == ["ME-1"]


def test_bad_reminders_are_refused_and_lists_are_kept_small(client):
    bad = [{"before": 10, "of": "lunch"}]
    r = client.post(
        "/api/tasks", headers=AUTH, json={"project": "ME", "title": "x", "reminders": bad}
    )
    assert r.status_code == 400
    r = client.post("/api/tasks", headers=AUTH,
                    json={"project": "ME", "title": "x", "reminders": "soon"})  # fmt: skip
    assert r.status_code in (400, 422)


def test_quick_add_understands_relative_reminders():
    today = dt.date(2027, 4, 5)
    p = quick.parse("Dentist friday remind 1h before", today)
    assert p["reminders"] == [{"before": 60, "of": "due"}] and "remind_at" not in p
    assert p["title"] == "Dentist"
    p = quick.parse("Trip start monday remind 2 days before start", today)
    assert p["reminders"] == [{"before": 2880, "of": "start"}]
    p = quick.parse("Kickoff start monday remind me at start", today)
    assert p["reminders"] == [{"before": 0, "of": "start"}]
    assert "remind_at" in quick.parse("Call mom remind 9am", today)


def test_repeating_tasks_carry_their_reminders(client):
    c = client
    c.post("/api/tasks", headers=AUTH, json={
        "project": "ME", "title": "Water plants", "due": dt.date.today().isoformat(),
        "repeat": "weekly", "reminders": [{"before": 60, "of": "due"}]})  # fmt: skip
    nxt = c.post("/api/tasks/ME-1/complete", headers=AUTH).json()
    follow = c.get("/api/tasks/ME-2", headers=AUTH).json()
    assert follow["reminders"] == [{"before": 60, "of": "due"}], nxt
