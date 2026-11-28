"""v0.2: recurring tasks, reminders and ntfy, time tracking, relations, custom fields,
sprint reports, links, and the AI helpers."""

import asyncio
import datetime as dt
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import quick, recur
from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH, Mcp

D = dt.date


def post(c, path, body=None):
    return c.post(path, headers=AUTH, json=body or {})


def patch(c, path, body):
    return c.patch(path, headers=AUTH, json=body)


def get(c, path):
    return c.get(path, headers=AUTH)


# ---- recurrence ----


@pytest.mark.parametrize(
    ("rule", "base", "expected"),
    [
        ({"unit": "day", "every": 3}, D(2026, 11, 27), D(2026, 11, 30)),
        ({"unit": "week", "every": 1}, D(2026, 11, 27), D(2026, 12, 4)),
        (
            {"unit": "week", "every": 1, "days": [0, 4]},
            D(2026, 11, 23),
            D(2026, 11, 27),
        ),  # Mon -> Fri
        (
            {"unit": "week", "every": 1, "days": [0, 4]},
            D(2026, 11, 27),
            D(2026, 11, 30),
        ),  # Fri -> Mon
        ({"unit": "week", "every": 2, "days": [0]}, D(2026, 11, 23), D(2026, 12, 7)),
        ({"unit": "week", "every": 1, "days": [0, 1, 2, 3, 4]}, D(2026, 11, 27), D(2026, 11, 30)),
        ({"unit": "month", "every": 1, "monthday": 31}, D(2026, 1, 31), D(2026, 2, 28)),
        ({"unit": "month", "every": 1, "monthday": 31}, D(2026, 2, 28), D(2026, 3, 31)),
        ({"unit": "month", "every": 1}, D(2026, 1, 31), D(2026, 2, 28)),
        ({"unit": "month", "every": 3, "monthday": 1}, D(2026, 11, 1), D(2027, 2, 1)),
        ({"unit": "year", "every": 1}, D(2028, 2, 29), D(2029, 2, 28)),
    ],
)
def test_recurrence_steps(rule, base, expected):
    assert recur.step(recur.normalize(rule), base) == expected


def test_recurrence_schedule_and_words():
    weekly = recur.normalize("every monday")
    # On schedule: a late finish skips to the next Monday after today.
    assert recur.next_due(weekly, D(2026, 11, 2), D(2026, 11, 27), D(2026, 11, 27)) == D(
        2026, 11, 30
    )
    after = recur.normalize("every 3 days after done")
    assert recur.next_due(after, D(2026, 11, 2), D(2026, 11, 27), D(2026, 11, 27)) == D(
        2026, 11, 30
    )
    assert recur.describe(recur.normalize("weekdays")) == "every weekday"
    assert (
        recur.describe(recur.normalize("every month on the last day"))
        == "every month on the last day"
    )
    assert recur.describe(recur.normalize("every 2 weeks")) == "every 2 weeks"
    assert recur.describe(recur.normalize("every tue and thu")) == "every Tuesday and Thursday"
    assert recur.normalize("") is None
    with pytest.raises(recur.RepeatError):
        recur.normalize("whenever")
    with pytest.raises(recur.RepeatError):
        recur.normalize({"unit": "fortnight"})


def test_quick_add_repeat_and_reminders():
    now = dt.datetime(2026, 11, 27, 10, 0)  # a Friday morning
    q = quick.parse("Gym every monday and thursday at 7am #health", now=now)
    assert q["repeat"]["days"] == [0, 3] and q["due"] == "2026-11-30" and q["labels"] == ["health"]
    assert q["remind_at"] == "2026-11-30T07:00" and q["title"] == "Gym"
    q = quick.parse("Pay rent every month on the 1st remind 9am", now=now)
    assert q["due"] == "2026-12-01" and q["remind_at"] == "2026-12-01T09:00"
    assert (
        quick.parse("Call mom remind 8am", now=now)["remind_at"] == "2026-11-28T08:00"
    )  # passed: tomorrow
    assert quick.parse("Call mom remind 5pm", now=now)["remind_at"] == "2026-11-27T17:00"
    assert quick.parse("Standup daily at 9:30", now=now)["repeat"] == {
        "unit": "day",
        "every": 1,
        "from": "due",
    }
    q = quick.parse("Meet at the cafe", now=now)  # "at" without a time isn't a reminder
    assert "remind_at" not in q and q["title"] == "Meet at the cafe"


def test_completing_a_recurring_task_schedules_the_next(client):
    today = dt.date.today()
    t = post(client, "/api/tasks", {"project": "ME", "title": "Water plants", "repeat": "every 3 days after done",
                                    "checklist": ["Kitchen", "Balcony"], "labels": ["home"],
                                    "remind_at": f"{today.isoformat()}T08:00"}).json()  # fmt: skip
    assert t["due"] == today.isoformat() and t["repeat"]["every"] == 3
    patch(
        client,
        "/api/tasks/ME-1",
        {"checklist": [{"text": "Kitchen", "done": True}, {"text": "Balcony", "done": True}]},
    )
    done = post(client, "/api/tasks/ME-1/complete").json()
    assert done["next_id"]
    nxt = get(client, "/api/tasks/ME-2").json()
    assert nxt["title"] == "Water plants" and nxt["labels"] == ["home"] and nxt["done_at"] is None
    assert nxt["due"] == (today + dt.timedelta(days=3)).isoformat()
    assert nxt["remind_at"] == f"{(today + dt.timedelta(days=3)).isoformat()}T08:00"
    assert all(not c["done"] for c in nxt["checklist"]) and nxt["series_id"] == t["id"]
    assert nxt["repeat_text"] == "every 3 days after done"
    # Reopening and finishing again doesn't make another.
    post(client, "/api/tasks/ME-1/complete?done=false")
    post(client, "/api/tasks/ME-1/complete")
    assert get(client, "/api/tasks/ME-3").status_code == 404
    # Stopping the repeat.
    assert patch(client, "/api/tasks/ME-2", {"repeat": None}).json()["repeat"] is None
    assert patch(client, "/api/tasks/ME-2", {"repeat": "sometimes"}).status_code == 400

    q = post(client, "/api/quick", {"text": "Report every friday"}).json()
    assert q["repeat"]["days"] == [4]


# ---- reminders ----


@pytest.fixture
def wired(tmp_path):
    """An app whose outgoing HTTP (ntfy, the AI Platform) goes to a fake."""
    sent: list[httpx.Request] = []
    ai = {"replies": [], "models": ["ollama/small", "ollama/big"], "requests": []}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.url.host == "ai":
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": m} for m in ai["models"]]})
            ai["requests"].append(json.loads(request.content))
            reply = ai["replies"].pop(0) if ai["replies"] else "ok"
            chunks = [reply[i : i + 7] for i in range(0, len(reply), 7)]
            body = "".join(
                f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in chunks
            )
            return httpx.Response(
                200, text=body + "data: [DONE]\n\n", headers={"content-type": "text/event-stream"}
            )
        if request.url.host == "ntfy.bad":
            return httpx.Response(403, text="forbidden")
        return httpx.Response(200, json={"id": "x"})

    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "none",
                        ai_url="http://ai", ai_key="k")  # fmt: skip
    app = create_app(settings, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with TestClient(app) as c:
        c.sent, c.ai = sent, ai
        yield c


def test_reminders_and_ntfy(wired):
    c = wired
    notifier = c.app.state.notifier
    post(
        c,
        "/api/tasks",
        {
            "project": "ME",
            "title": "Call the bank",
            "remind_at": "2026-11-27T09:00",
            "due": "2026-11-27",
        },
    )
    post(c, "/api/tasks", {"project": "ME", "title": "Later", "remind_at": "2026-11-27T15:00"})

    # Before the time: nothing; at the time: once, as an event (no ntfy set yet).
    assert asyncio.run(notifier.tick(dt.datetime(2026, 11, 27, 8, 59)))["reminders"] == []
    assert asyncio.run(notifier.tick(dt.datetime(2026, 11, 27, 9, 0)))["reminders"] == ["ME-1"]
    assert asyncio.run(notifier.tick(dt.datetime(2026, 11, 27, 9, 1)))["reminders"] == []
    assert not [r for r in c.sent if r.url.host == "ntfy.example"]
    # Done tasks don't remind.
    post(c, "/api/tasks/ME-2/complete")
    assert asyncio.run(notifier.tick(dt.datetime(2026, 11, 27, 16, 0)))["reminders"] == []

    # Settings: ntfy topic and token (write-only), test push, bad addresses.
    s = c.put("/api/settings", headers=AUTH, json={"ntfy_url": "https://ntfy.example/my-tasks", "ntfy_token": "tk_secret",
                                                   "app_url": "http://nas:8530"}).json()  # fmt: skip
    assert s["ntfy_token_set"] and "ntfy_token" not in s
    assert post(c, "/api/settings/ntfy/test").json() == {"sent": True}
    assert c.sent[-1].headers["authorization"] == "Bearer tk_secret"
    assert c.put("/api/settings", headers=AUTH, json={"ntfy_url": "ftp://x"}).status_code == 400

    # Snooze puts it back in the queue; the push carries the title and a link back.
    post(c, "/api/tasks/ME-1/snooze", {"minutes": 10})
    remind = get(c, "/api/tasks/ME-1").json()["remind_at"]
    at = dt.datetime.fromisoformat(remind)
    assert asyncio.run(notifier.tick(at))["reminders"] == ["ME-1"]
    push = c.sent[-1]
    assert push.url.host == "ntfy.example" and push.headers["title"] == "ME-1: Call the bank"
    assert push.headers["click"] == "http://nas:8530/?task=ME-1"
    tomorrow = post(c, "/api/tasks/ME-1/snooze", {"until": "tomorrow"}).json()
    assert tomorrow["remind_at"].endswith("T09:00") and not tomorrow["reminded"]

    # A failing ntfy doesn't stop reminders.
    c.put("/api/settings", headers=AUTH, json={"ntfy_url": "https://ntfy.bad/t"})
    assert post(c, "/api/settings/ntfy/test").status_code == 502


def test_daily_digest(wired):
    c = wired
    notifier = c.app.state.notifier
    today = dt.date.today()
    post(
        c,
        "/api/tasks",
        {
            "project": "ME",
            "title": "Late thing",
            "due": (today - dt.timedelta(days=1)).isoformat(),
            "assignee": "me",
        },
    )
    post(
        c,
        "/api/tasks",
        {"project": "ME", "title": "Amy's thing", "due": today.isoformat(), "assignee": "amy"},
    )
    c.put(
        "/api/settings",
        headers=AUTH,
        json={"ntfy_url": "https://ntfy.example/t", "digest_enabled": True, "digest_time": "08:00"},
    )
    morning = dt.datetime.combine(today, dt.time(7, 59))
    assert asyncio.run(notifier.tick(morning))["digest"] is None
    out = asyncio.run(notifier.tick(morning + dt.timedelta(minutes=1)))["digest"]
    assert "Overdue (1)" in out and "Late thing" in out and "Amy's thing" not in out
    assert (
        asyncio.run(notifier.tick(morning + dt.timedelta(minutes=5)))["digest"] is None
    )  # once a day


# ---- time ----


def test_timers_and_time_logs(client):
    post(client, "/api/tasks", {"project": "ME", "title": "Write report"})
    post(client, "/api/tasks", {"project": "ME", "title": "Review"})
    started = post(client, "/api/tasks/ME-1/timer").json()
    assert started["key"] == "ME-1" and get(client, "/api/timer").json()["running"]["key"] == "ME-1"
    # Make it look like it ran for half an hour.
    with client.app.state.tracker.db.connect() as db:
        db.execute(
            "UPDATE time_entries SET start = ? WHERE id = ?", (time.time() - 1800, started["id"])
        )
    switched = post(client, "/api/tasks/ME-2/timer").json()
    assert switched["stopped"]["task_id"] == started["task_id"]  # one timer at a time
    stopped = post(client, "/api/timer/stop").json()["stopped"]
    assert stopped["key"] == "ME-2" and get(client, "/api/timer").json()["running"] is None
    assert post(client, "/api/timer/stop").json()["stopped"] is None

    post(client, "/api/tasks/ME-1/time", {"minutes": 45, "note": "draft", "day": "2026-11-20"})
    detail = get(client, "/api/tasks/ME-1").json()
    assert round(detail["minutes"]) == 75 and len(detail["time_entries"]) == 2
    assert round(get(client, "/api/time?project=ME").json()["minutes"]) == 75
    assert post(client, "/api/tasks/ME-1/time", {"minutes": 0}).status_code == 400
    eid = detail["time_entries"][0]["id"]
    assert client.delete(f"/api/tasks/ME-1/time/{eid}", headers=AUTH).status_code == 204


# ---- relations ----


def test_relations_and_blocked(client):
    for title in ("Design", "Build", "Build again"):
        post(client, "/api/tasks", {"project": "ME", "title": title})
    d = post(
        client, "/api/tasks/ME-2/relations", {"relation": "blocked_by", "other": "ME-1"}
    ).json()
    assert (
        d["relations"][0]["relation"] == "blocked by" and d["relations"][0]["task"]["key"] == "ME-1"
    )
    assert get(client, "/api/tasks/ME-1").json()["relations"][0]["relation"] == "blocks"
    assert get(client, "/api/tasks/ME-2").json()["blocked"] is True
    assert [t["key"] for t in get(client, "/api/tasks?blocked=true").json()] == ["ME-2"]
    post(client, "/api/tasks/ME-3/relations", {"relation": "duplicates", "other": "ME-2"})
    assert get(client, "/api/tasks/ME-2").json()["relations"][1]["relation"] == "duplicated by"
    # The blocker finished: no longer blocked.
    post(client, "/api/tasks/ME-1/complete")
    assert get(client, "/api/tasks/ME-2").json()["blocked"] is False
    assert (
        post(
            client, "/api/tasks/ME-1/relations", {"relation": "blocks", "other": "ME-1"}
        ).status_code
        == 400
    )
    assert (
        post(
            client, "/api/tasks/ME-1/relations", {"relation": "parent", "other": "ME-2"}
        ).status_code
        == 400
    )
    rid = get(client, "/api/tasks/ME-2").json()["relations"][0]["id"]
    assert client.delete(f"/api/tasks/ME-2/relations/{rid}", headers=AUTH).status_code == 204
    assert len(get(client, "/api/tasks/ME-1").json()["relations"]) == 0


# ---- custom fields and links ----


def test_custom_fields_and_links(client):
    post(client, "/api/projects", {"key": "CRM"})
    p = patch(client, "/api/projects/CRM", {"fields": [
        {"name": "Customer", "type": "text", "card": True},
        {"name": "Deal size", "type": "number"},
        {"name": "Stage", "type": "select", "options": ["Lead", "Won", "Lost"]},
        {"name": "Signed", "type": "checkbox"},
        {"name": "Close date", "type": "date"},
    ]}).json()  # fmt: skip
    assert [f["id"] for f in p["fields"]] == [
        "customer",
        "deal-size",
        "stage",
        "signed",
        "close-date",
    ]
    assert (
        patch(
            client, "/api/projects/CRM", {"fields": [{"name": "S", "type": "select"}]}
        ).status_code
        == 400
    )

    t = post(client, "/api/tasks", {"project": "CRM", "title": "Acme renewal",
                                    "custom": {"Customer": "Acme", "deal size": "1200", "stage": "lead",
                                               "Signed": "yes", "close-date": "2026-12-15"}}).json()  # fmt: skip
    assert t["custom"] == {"customer": "Acme", "deal-size": 1200, "stage": "Lead", "signed": True,
                           "close-date": "2026-12-15"}  # fmt: skip
    post(client, "/api/tasks", {"project": "CRM", "title": "Beta deal", "custom": {"Stage": "Won"}})
    assert [x["title"] for x in get(client, "/api/tasks?project=CRM&field.stage=lead").json()] == [
        "Acme renewal"
    ]
    assert [x["title"] for x in get(client, "/api/tasks?project=CRM&field.Stage=Won").json()] == [
        "Beta deal"
    ]
    for bad in ({"Stage": "Maybe"}, {"Deal size": "lots"}, {"Nope": 1}, {"Close date": "soon"}):
        assert patch(client, "/api/tasks/CRM-1", {"custom": bad}).status_code in (400, 404), bad
    cleared = patch(client, "/api/tasks/CRM-1", {"custom": {"Customer": ""}}).json()
    assert "customer" not in cleared["custom"] and cleared["custom"]["stage"] == "Lead"
    assert (
        post(client, "/api/tasks", {"project": "ME", "title": "x", "custom": {"a": 1}}).status_code
        == 400
    )

    links = patch(client, "/api/tasks/CRM-1", {"links": [
        "http://nas:8500/d/abc123", {"url": "http://nas:8510/w/def", "title": "Pricing"},
        "http://nas:8520/d/xyz", "https://example.com/spec",
    ]}).json()["links"]  # fmt: skip
    assert [(x["kind"], x["title"]) for x in links] == [
        ("docs", "Document"), ("sheets", "Pricing"), ("slides", "Presentation"),
        ("link", "https://example.com/spec")]  # fmt: skip
    assert patch(client, "/api/tasks/CRM-1", {"links": ["javascript:alert(1)"]}).status_code == 400


# ---- sprint reports ----


def test_sprint_report_burndown(client):
    db = client.app.state.tracker.db
    today = dt.date.today()
    start = today - dt.timedelta(days=4)
    post(client, "/api/projects", {"key": "APP"})
    s = post(client, "/api/projects/APP/sprints", {"name": "S1", "start": start.isoformat(),
                                                    "end": (today + dt.timedelta(days=5)).isoformat()}).json()  # fmt: skip
    for title, pts in (("A", 3), ("B", 5), ("C", 2)):
        post(
            client,
            "/api/tasks",
            {"project": "APP", "title": title, "estimate": pts, "sprint_id": s["id"]},
        )
    patch(client, f"/api/sprints/{s['id']}", {"state": "active"})
    post(client, "/api/tasks/APP-1/complete")
    # Rewrite history: A, B, C existed before the start; A was done two days ago; C was
    # added after the start (yesterday); D joins today.
    at = lambda d: time.mktime(d.timetuple())  # noqa: E731
    with db.connect() as conn:
        conn.execute("UPDATE tasks SET created_at = ?", (at(start - dt.timedelta(days=1)),))
        conn.execute(
            "UPDATE tasks SET done_at = ? WHERE number = 1", (at(today - dt.timedelta(days=2)),)
        )
        conn.execute(
            "UPDATE tasks SET created_at = ? WHERE number = 3", (at(today - dt.timedelta(days=1)),)
        )
    post(client, "/api/tasks", {"project": "APP", "title": "D", "estimate": 1})
    patch(client, "/api/tasks/APP-4", {"sprint_id": s["id"]})

    r = get(client, f"/api/sprints/{s['id']}/report").json()
    assert r["unit"] == "points" and r["committed"] == 8
    rem = {d["date"]: d["remaining"] for d in r["days"]}
    day = lambda n: (today + dt.timedelta(days=n)).isoformat()  # noqa: E731
    assert rem[day(-4)] == 8 and rem[day(-2)] == 5 and rem[day(-1)] == 7 and rem[day(0)] == 8
    assert rem[day(1)] is None  # the future isn't drawn
    assert r["days"][0]["ideal"] == 8 and r["days"][-1]["ideal"] == 0
    assert [t["key"] for t in r["done"]] == ["APP-1"]
    assert sorted(t["key"] for t in r["added"]) == ["APP-3", "APP-4"]


# ---- MCP tools for v0.2 ----


def test_mcp_v2_tools(client):
    mcp = Mcp(client)
    text, err = mcp.call("create_tasks", tasks=[
        {"title": "Standup", "repeat": "weekdays", "remind_at": "2030-01-01T09:00"},
        {"title": "Spec", "links": [{"url": "http://nas:8500/d/abc", "title": "Spec doc"}]},
    ])  # fmt: skip
    assert not err and "repeats every weekday" in text and "reminder 2030-01-01 09:00" in text
    _, err = mcp.call("link_tasks", task="ME-1", relation="blocked_by", other="ME-2")
    assert not err
    text, _ = mcp.call("list_tasks", blocked=True)
    assert "ME-1" in text and "BLOCKED" in text
    text, err = mcp.call("log_time", task="ME-2", minutes=90, note="drafting")
    assert not err and "1h 30m" in text
    text, _ = mcp.call("start_timer", task="ME-1")
    assert "Timer running on ME-1" in text
    text, _ = mcp.call("stop_timer")
    assert text.startswith("Stopped the timer on ME-1")
    text, _ = mcp.call("get_task", task="ME-2")
    assert (
        "Pages: Spec doc (docs)" in text and "Time logged: 1h 30m" in text and "blocks ME-1" in text
    )
    text, _ = mcp.call("get_task", task="ME-1")
    assert "Repeats every weekday" in text and "blocked by ME-2" in text
    text, err = mcp.call("unlink_tasks", task="ME-1", other="ME-2")
    assert not err
    text, err = mcp.call("update_task", task="ME-1", repeat="every few days")
    assert err and "isn't a repeat rule" in text
    mcp.call("create_project", key="APP", name="App")
    mcp.call("create_sprint", project="APP", name="S1")
    text, err = mcp.call("sprint_report", project="APP")
    assert err and "no active sprint" in text
    mcp.call("update_sprint", project="APP", sprint="S1", action="start")
    text, err = mcp.call("sprint_report", project="APP")
    assert not err and text.startswith("Sprint S1 [active]")


# ---- AI ----


def test_ai_helpers(wired):
    c = wired
    assert get(c, "/api/ai/models").json() == {
        "configured": True,
        "models": ["ollama/small", "ollama/big"],
        "selected": None,
    }
    c.put("/api/settings", headers=AUTH, json={"ai_model": "ollama/big"})
    assert get(c, "/api/ai/models").json()["selected"] == "ollama/big"
    post(
        c,
        "/api/tasks",
        {
            "project": "ME",
            "title": "Plan the offsite",
            "due": dt.date.today().isoformat(),
            "assignee": "me",
        },
    )

    c.ai["replies"] = [
        'Sure! ```json\n[{"title": "Pick a date", "description": "Poll the team"}, {"title": "Book venue"}]\n```'
    ]
    subs = post(c, "/api/ai/breakdown", {"task": "ME-1"}).json()["subtasks"]
    assert [s["title"] for s in subs] == ["Pick a date", "Book venue"]
    assert (
        c.ai["requests"][-1]["model"] == "ollama/big"
        and "Plan the offsite" in c.ai["requests"][-1]["messages"][1]["content"]
    )

    c.ai["replies"] = ["Not JSON at all"]
    bad = post(c, "/api/ai/breakdown", {"task": "ME-1"})
    assert bad.status_code == 502 and "expected format" in bad.json()["detail"]

    c.ai["replies"] = ["We need an offsite.\n\n- [ ] Venue booked"]
    assert "Venue booked" in post(c, "/api/ai/describe", {"task": "ME-1"}).json()["description"]

    c.ai["replies"] = ["1. ME-1 first."]
    assert post(c, "/api/ai/plan-day").json()["plan"] == "1. ME-1 first."
    assert "ME-1 Plan the offsite" in c.ai["requests"][-1]["messages"][1]["content"]

    n = post(
        c,
        "/api/notes",
        {"title": "Sync", "body": "- Ann to send slides by 2026-12-02\n- [x] done thing"},
    ).json()
    c.ai["replies"] = [
        '[{"title": "Send slides", "due": "2026-12-02", "assignee": "Ann", "priority": "weird"}, {"nope": 1}]'
    ]
    tasks = post(c, "/api/ai/note-tasks", {"note": n["id"]}).json()["tasks"]
    assert tasks == [{"title": "Send slides", "due": "2026-12-02", "assignee": "Ann"}]

    post(c, "/api/projects", {"key": "APP"})
    sp = post(c, "/api/projects/APP/sprints", {"name": "S1"}).json()
    c.ai["replies"] = ["It went fine."]
    assert (
        post(c, "/api/ai/sprint-summary", {"sprint": sp["id"]}).json()["summary"] == "It went fine."
    )
    assert post(c, "/api/ai/breakdown", {"task": "ME-99"}).status_code == 404


def test_ai_not_connected(client):
    assert get(client, "/api/ai/models").json()["configured"] is False
    post(client, "/api/tasks", {"project": "ME", "title": "x"})
    r = post(client, "/api/ai/breakdown", {"task": "ME-1"})
    assert r.status_code == 502 and "No AI Platform" in r.json()["detail"]
