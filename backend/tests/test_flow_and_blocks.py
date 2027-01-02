"""How long things have been blocked (AMY-166), pushing what a task blocks and the critical
path (AMY-167), timeline baselines (AMY-168) and flow stats (AMY-169)."""

import datetime as dt
import time

from app.notify import Notifier
from tests.conftest import AUTH

TODAY = dt.date.today()
DAY = 86400


def day(n: int) -> str:
    return (TODAY + dt.timedelta(days=n)).isoformat()


def new(c, project: str, title: str, **fields) -> dict:
    r = c.post("/api/tasks", json={"project": project, "title": title, **fields}, headers=AUTH)
    assert r.status_code in (200, 201), r.text
    return r.json()


def blocks(c, a: dict, b: dict) -> None:
    r = c.post(f"/api/tasks/{a['key']}/relations", json={"relation": "blocks", "other": b["key"]},
               headers=AUTH)  # fmt: skip
    assert r.status_code < 300, r.text


def age(c, sql: str, params: tuple) -> None:
    with c.app.state.tracker.db.connect() as conn:
        conn.execute(sql, params)


def test_blocked_since_today_review_filters_and_digest(client, mcp):
    c = client
    c.post("/api/projects", json={"key": "OPS", "name": "Ops"}, headers=AUTH)
    vendor = new(c, "OPS", "Waiting on vendor", assignee="me")
    r = c.patch(f"/api/tasks/{vendor['key']}", json={"blocked_reason": "Quote from Acme"},
                headers=AUTH).json()  # fmt: skip
    assert r["blocked"] and abs(r["blocked_since"] - time.time()) < 60
    age(c, "UPDATE activity SET at = at - ? WHERE task_id = ? AND field = 'blocked_reason'",
        (5 * DAY, vendor["id"]))  # fmt: skip

    first = new(c, "OPS", "Order parts")
    second = new(c, "OPS", "Fit parts", assignee="me")
    blocks(c, first, second)
    age(c, "UPDATE relations SET created_at = created_at - ? WHERE other_id = ?",
        (DAY, second["id"]))  # fmt: skip
    free = new(c, "OPS", "Not blocked", assignee="me")
    assert c.get(f"/api/tasks/{free['key']}", headers=AUTH).json()["blocked_since"] is None

    today = c.get("/api/views/today", headers=AUTH).json()
    group = next(g for g in today["groups"] if g["id"] == "blocked")
    assert [t["title"] for t in group["tasks"]] == ["Waiting on vendor", "Fit parts"]

    stuck = c.get("/api/find", params={"q": "stuck"}, headers=AUTH).json()
    assert [t["title"] for t in stuck["tasks"]] == ["Waiting on vendor"]
    some = c.get("/api/find", params={"q": "blocked > 0d", "sort": "blocked"}, headers=AUTH).json()
    assert [t["title"] for t in some["tasks"]] == ["Waiting on vendor", "Fit parts"]

    review = c.get("/api/review", headers=AUTH).json()
    step = next(s for s in review["steps"] if s["id"] == "blocked")
    assert [i["title"] for i in step["items"]] == ["Waiting on vendor", "Fit parts"]

    text, err = mcp.call("list_tasks", project="OPS")
    assert not err and "BLOCKED for 5 days (Quote from Acme)" in text

    notifier = Notifier(c.app.state.tracker, lambda: None)
    digest = notifier.digest(TODAY)
    assert "Blocked 3+ days (1):" in digest and "5 days, waiting on Quote from Acme" in digest

    c.post(f"/api/tasks/{first['key']}/complete", headers=AUTH)
    after = c.get(f"/api/tasks/{second['key']}", headers=AUTH).json()
    assert after["blocked"] is False and after["blocked_since"] is None


def test_push_dependents_and_critical_path(client, mcp):
    c = client
    c.post("/api/projects", json={"key": "WEB", "name": "Web"}, headers=AUTH)
    design = new(c, "WEB", "Design", start=day(0), due=day(4))
    build = new(c, "WEB", "Build", start=day(5), due=day(9))
    test = new(c, "WEB", "Test", start=day(10), due=day(11))
    docs = new(c, "WEB", "Docs", start=day(30), due=day(31))
    launch = new(c, "WEB", "Launch", type="milestone", due=day(12))
    side = new(c, "WEB", "Side quest", start=day(1), due=day(2))
    blocks(c, design, build)
    blocks(c, build, test)
    blocks(c, build, docs)
    blocks(c, test, launch)
    blocks(c, side, launch)

    tl = c.get("/api/projects/WEB/timeline", headers=AUTH).json()
    keys = {i["id"]: i["key"] for i in tl["items"]}
    assert [keys[k] for k in tl["critical"]][:4] == [docs["key"], build["key"], design["key"],
                                                    launch["key"]]  # fmt: skip
    assert set(tl["critical"]) == {docs["id"], build["id"], design["id"], launch["id"], test["id"]}

    r = c.patch(f"/api/tasks/{design['key']}", json={"due": day(7)}, headers=AUTH).json()
    would = {m["key"]: m for m in r["would_push"]}
    assert set(would) == {build["key"], test["key"], launch["key"]}
    assert would[build["key"]]["start"] == day(8) and would[build["key"]]["due"] == day(12)
    assert would[test["key"]]["start"] == day(13) and would[test["key"]]["days"] == 3
    assert would[launch["key"]]["due"] == day(15)
    assert c.get(f"/api/tasks/{build['key']}", headers=AUTH).json()["start"] == day(5)

    r = c.post(f"/api/tasks/{design['key']}/push-dependents", json={}, headers=AUTH).json()
    assert r["applied"] and len(r["moves"]) == 3 and r["locked"] == []
    got = c.get(f"/api/tasks/{build['key']}", headers=AUTH).json()
    assert (got["start"], got["due"]) == (day(8), day(12))
    assert c.get(f"/api/tasks/{docs['key']}", headers=AUTH).json()["start"] == day(30)
    assert c.get(f"/api/tasks/{side['key']}", headers=AUTH).json()["due"] == day(2)

    r = c.patch(f"/api/tasks/{side['key']}", json={"due": day(3)}, headers=AUTH).json()
    assert r["would_push"] == []

    text, err = mcp.call("update_task", task=design["key"], due=day(9))
    assert not err and "now overlaps tasks it blocks" in text and build["key"] in text
    text, err = mcp.call("push_dependents", task=design["key"], dry_run=True)
    assert not err and "Would move" in text and f"{build['key']} Build" in text
    text, err = mcp.call("list_timeline", project="WEB")
    assert not err and "Critical path" in text


def test_baselines(client, mcp):
    c = client
    c.post("/api/projects", json={"key": "BAS", "name": "Base"}, headers=AUTH)
    a = new(c, "BAS", "Alpha", start=day(0), due=day(3))
    b = new(c, "BAS", "Beta", due=day(5))
    new(c, "BAS", "Undated")
    assert c.get("/api/projects/BAS/baselines", headers=AUTH).json() == []

    saved = c.post("/api/projects/BAS/baselines", json={"name": "Kickoff"}, headers=AUTH).json()
    assert saved["name"] == "Kickoff" and saved["tasks"] == 2
    c.patch(f"/api/tasks/{a['key']}", json={"start": day(2), "due": day(7)}, headers=AUTH)
    c.patch(f"/api/tasks/{b['key']}", json={"due": day(4)}, headers=AUTH)
    late = new(c, "BAS", "Gamma", due=day(9))

    tl = c.get(f"/api/projects/BAS/timeline?baseline={saved['id']}", headers=AUTH).json()
    base = tl["baseline"]
    assert base["dates"][a["id"]] == [day(0), day(3)]
    assert [(s["key"], s["days"]) for s in base["slipped"]] == [(a["key"], 4)]
    assert [(s["key"], s["days"]) for s in base["early"]] == [(b["key"], -1)]
    assert [x["key"] for x in base["added"]] == [late["key"]]
    assert base["finish_then"] == day(5) and base["finish_now"] == day(7)
    assert c.get("/api/projects/BAS/timeline", headers=AUTH).json()["baseline"] is None
    assert c.get("/api/projects/BAS/timeline?baseline=nope", headers=AUTH).status_code == 404

    text, err = mcp.call("list_timeline", project="BAS")
    assert not err and 'Slipped since baseline "Kickoff"' in text and f"{a['key']} +4d" in text
    text, err = mcp.call("save_baseline", project="BAS")
    assert not err and "with 3 dated task(s)" in text
    listed = c.get("/api/projects/BAS/baselines", headers=AUTH).json()
    assert [x["name"] for x in listed][1] == "Kickoff" and listed[0]["created_by"] == "amy"

    assert c.delete(f"/api/projects/BAS/baselines/{saved['id']}", headers=AUTH).status_code == 204
    assert len(c.get("/api/projects/BAS/baselines", headers=AUTH).json()) == 1


def test_flow_stats(client, mcp):
    c = client
    c.post("/api/projects", json={"key": "FLO", "name": "Flow"}, headers=AUTH)
    now = time.time()
    made = []
    for n, (kind, wait, work) in enumerate([("bug", 2, 1), ("bug", 4, 3), ("task", 1, 10)]):
        t = new(c, "FLO", f"T{n}", type=kind)
        c.patch(f"/api/tasks/{t['key']}", json={"status": "In progress"}, headers=AUTH)
        c.post(f"/api/tasks/{t['key']}/complete", headers=AUTH)
        created, started = now - (wait + work) * DAY, now - work * DAY
        age(c, "UPDATE tasks SET created_at = ?, done_at = ? WHERE id = ?",
            (created, now - 60, t["id"]))  # fmt: skip
        with c.app.state.tracker.db.connect() as conn:
            rows = conn.execute("SELECT id, new FROM activity WHERE task_id = ? AND field = "
                                "'status' ORDER BY id", (t["id"],)).fetchall()  # fmt: skip
            conn.execute("UPDATE activity SET at = ? WHERE id = ?", (started, rows[0][0]))
            conn.execute("UPDATE activity SET at = ? WHERE id = ?", (now - 60, rows[-1][0]))
        made.append(t)
    waiting = new(c, "FLO", "Still open")
    age(c, "UPDATE tasks SET created_at = ? WHERE id = ?", (now - 20 * DAY, waiting["id"]))

    f = c.get("/api/projects/FLO/flow?days=30", headers=AUTH).json()
    assert f["finished"] == 3 and f["in_progress"] == 0
    assert f["cycle"]["count"] == 3 and f["cycle"]["median"] == 3.0 and f["cycle"]["p85"] == 10.0
    assert f["lead"]["p85"] == 11.0
    bugs = next(x for x in f["by_type"] if x["type"] == "bug")
    assert bugs["count"] == 2 and bugs["avg"] == 2.0
    names = {x["name"]: x for x in f["in_status"]}
    assert set(names) == {"To do", "In progress"} and names["In progress"]["avg_days"] == 4.7
    assert len(f["cfd"]) == 30 and len(f["throughput"]) == 5
    assert f["throughput"][-1]["done"] == 3
    todo = next(s["id"] for s in f["project"]["statuses"] if s["name"] == "To do")
    assert f["cfd"][-1]["counts"][todo] == 1 and f["cfd"][-15]["counts"][todo] == 1

    only = c.get("/api/projects/FLO/flow?type=bug", headers=AUTH).json()
    assert only["finished"] == 2 and only["filter"]["type"] == "bug"

    text, err = mcp.call("flow_stats", project="FLO", type="bug")
    assert not err and "2 finished" in text and "Cycle time (started → done): average 2.0d" in text
    assert c.get("/api/projects/ME/flow", headers=AUTH).status_code == 400


def test_opened_vs_closed_and_status_ring(client, mcp):
    c = client
    c.post("/api/projects", json={"key": "KUP", "name": "Keep up"}, headers=AUTH)
    epic = new(c, "KUP", "Launch", type="epic")
    a = new(c, "KUP", "A", parent_id=epic["id"], assignee="kim")
    b = new(c, "KUP", "B", parent_id=epic["id"])
    new(c, "KUP", "C")
    c.post(f"/api/tasks/{a['key']}/complete", headers=AUTH)
    c.post(f"/api/tasks/{b['key']}/complete", headers=AUTH)
    c.patch(f"/api/tasks/{b['key']}", json={"status": "To do"}, headers=AUTH)
    c.post(f"/api/tasks/{b['key']}/complete", headers=AUTH)

    k = c.get("/api/projects/KUP/flow?days=14", headers=AUTH).json()["keeping_up"]
    assert k["opened"] == 4 and k["closed"] == 3 and k["net"] == -1
    assert k["weeks"][-1] == {"week": k["weeks"][-1]["week"], "opened": 4, "closed": 3, "net": -1}
    assert k["close_rate"] == 0.75 and k["open_now"] == 1

    under = c.get(f"/api/projects/KUP/flow?days=14&epic={epic['key']}", headers=AUTH).json()
    assert under["keeping_up"]["opened"] == 3 and under["keeping_up"]["closed"] == 3
    kim = c.get("/api/projects/KUP/flow?days=14&assignee=kim", headers=AUTH).json()
    assert kim["keeping_up"]["opened"] == 1 and kim["filter"]["assignee"] == "kim"
    nobody = c.get("/api/projects/KUP/flow?days=14&assignee=nobody", headers=AUTH).json()
    assert nobody["keeping_up"]["opened"] == 3

    text, err = mcp.call("flow_stats", project="KUP", days=14)
    assert not err and "Falling behind: open work grew by 1" in text and "4/3" in text

    o = c.get("/api/projects/KUP/overview", headers=AUTH).json()
    ring = {s["name"]: s["count"] for s in o["by_status"]}
    assert ring["Done"] == 2 and ring["To do"] == 1 and sum(ring.values()) == 3
    assert [s["status"] for s in o["by_status"]] == [s["id"] for s in
                                                     c.get("/api/projects/KUP", headers=AUTH).json()["statuses"]]  # fmt: skip
