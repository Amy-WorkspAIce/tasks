"""Amy's tools over MCP."""

import datetime as dt

from tests.conftest import AUTH


def test_protocol(client, mcp):
    init = mcp.rpc("initialize", {"protocolVersion": "2025-06-18"}).json()
    assert init["result"]["serverInfo"]["name"] == "Tasks"
    tools = {t["name"]: t for t in mcp.rpc("tools/list").json()["result"]["tools"]}
    assert set(tools) == {"my_day", "list_projects", "create_project", "update_project", "list_automations", "create_automation", "list_tasks", "list_timeline", "flow_stats", "save_baseline", "push_dependents", "reorder_task", "update_tasks", "arrange_sidebar", "list_sections", "edit_sections", "triage_inbox", "list_forms", "form_requests", "habits", "skip_habit", "project_overview", "post_status_update", "portfolio", "get_task", "smart_view", "find_tasks", "save_filter", "plan_task", "plan_my_day", "list_blocks", "add_block", "week_review", "my_progress", "uncheck_list", "list_list_templates", "save_list_template",
                          "create_tasks", "update_task", "complete_task", "add_comment", "attach_file", "list_attachments", "delete_task",
                          "list_sprints", "create_sprint", "update_sprint", "list_notes", "read_note",
                          "create_note", "edit_note", "delete_note", "link_tasks", "unlink_tasks",
                          "log_time", "start_timer", "stop_timer", "sprint_report",
                          "recent_activity", "watch", "unwatch", "notifications",
                          "list_webhooks", "create_webhook", "delete_webhook", "share"}  # fmt: skip
    destructive = {n for n, t in tools.items() if t["annotations"]["destructiveHint"]}
    assert destructive == {"delete_task", "delete_note", "delete_webhook"}
    assert tools["my_day"]["annotations"]["readOnlyHint"] is True
    assert mcp.rpc("ping", headers={"Origin": "http://evil.example"}).status_code == 403


def test_amy_plans_a_project(client, mcp):
    text, err = mcp.call("create_project", key="LAUNCH", name="Product launch")
    assert not err and "LAUNCH" in text
    today = dt.date.today().isoformat()
    text, err = mcp.call("create_tasks", project="LAUNCH", tasks=[
        {"title": "Launch plan", "type": "epic"},
        {"title": "Write press release", "parent": "LAUNCH-1", "assignee": "amy", "priority": "high",
         "due": today, "labels": ["pr"]},
        {"title": "Book venue", "assignee": "me", "due": today},
        {"title": "Buy cake", "project": "ME"},
    ])  # fmt: skip
    assert not err, text
    assert "LAUNCH-2 [To do] !high Write press release — @amy, due" in text and "ME-1" in text

    text, _ = mcp.call("my_day")
    assert "Due today:" in text and "LAUNCH-3" in text and "LAUNCH-2" not in text
    text, _ = mcp.call("my_day", assignee="amy")
    assert "LAUNCH-2" in text

    text, err = mcp.call("update_task", task="LAUNCH-2", status="In progress",
                         add_checklist_items=["Draft", "Quotes"], check_items=[1])  # fmt: skip
    assert not err and "[In progress]" in text and "checklist 1/2" in text
    text, err = mcp.call("update_task", task="LAUNCH-2", check_items=[5])
    assert err and "numbered 1-2" in text

    mcp.call("add_comment", task="LAUNCH-2", text="First draft is in the doc.")
    text, _ = mcp.call("get_task", task="launch-2")
    assert "Under: LAUNCH-1 Launch plan" in text and "1. [x] Draft" in text and "Amy" in text
    text, _ = mcp.call("get_task", task="LAUNCH-1")
    assert "Subtasks:\n- LAUNCH-2 Write press release" in text

    text, err = mcp.call("complete_task", task="LAUNCH-3")
    assert not err and text.startswith("Done:")
    text, _ = mcp.call("list_tasks", project="LAUNCH")
    assert "LAUNCH-3" not in text and "2 task(s)" in text
    text, _ = mcp.call("list_tasks", project="LAUNCH", include_done=True, label="pr")
    assert "1 task(s)" in text

    act = client.get("/api/tasks/LAUNCH-2", headers=AUTH).json()["activity"]
    assert {a["author"] for a in act} == {"amy"}


def test_amy_runs_sprints(client, mcp):
    mcp.call("create_project", key="APP", name="App")
    mcp.call(
        "create_tasks",
        project="APP",
        tasks=[{"title": "Login", "estimate": 3}, {"title": "Signup", "estimate": 5}],
    )
    text, err = mcp.call("create_sprint", project="APP", name="Sprint 1", goal="Accounts")
    assert not err
    for key in ("APP-1", "APP-2"):
        _, err = mcp.call("update_task", task=key, sprint="Sprint 1")
        assert not err
    text, err = mcp.call("update_sprint", project="APP", sprint="Sprint 1", action="start")
    assert not err and "active" in text
    mcp.call("complete_task", task="APP-1")
    text, _ = mcp.call("list_sprints", project="APP")
    assert "Sprint 1 [active]" in text and "1/2 done, 8 points" in text and "goal: Accounts" in text
    text, err = mcp.call("update_sprint", project="APP", sprint="Sprint 1", action="complete")
    assert not err and "closed" in text
    text, _ = mcp.call("list_tasks", project="APP", sprint="backlog")
    assert "APP-2" in text


def test_amy_keeps_notes(client, mcp):
    text, err = mcp.call(
        "create_note", title="Meeting 11/27", body="- Agreed on LAUNCH date", project="ME"
    )
    assert not err
    _, err = mcp.call("edit_note", note="Meeting 11/27", append="- Next: venue")
    assert not err
    _, err = mcp.call("edit_note", note="meeting", find="LAUNCH date", replace="launch on Dec 5")
    assert not err
    text, _ = mcp.call("read_note", note="Meeting 11/27")
    assert "- Agreed on launch on Dec 5\n\n- Next: venue" in text and "version 3" in text
    text, _ = mcp.call("list_notes", query="venue")
    assert '"Meeting 11/27"' in text
    text, err = mcp.call("edit_note", note="Meeting 11/27", find="nope")
    assert err and "isn't in the note" in text
    text, err = mcp.call("delete_note", note="Meeting 11/27")
    assert not err and "trash" in text


def test_mistakes_come_back_as_advice(client, mcp):
    cases = [
        ("get_task", {"task": "NOPE-1"}, "No task"),
        ("create_tasks", {"tasks": [{"title": "x", "project": "ZZ"}]}, "No project"),
        (
            "create_tasks",
            {"tasks": [{"title": "ok"}, {"title": "x", "status": "Blocked"}]},
            "Nothing was created",
        ),
        ("create_tasks", {"tasks": [{"title": "x", "due": "tomorrow"}]}, "YYYY-MM-DD"),
        ("update_task", {"task": "ME-1"}, "Say what to change"),
        ("create_project", {"key": "ME", "name": "dup"}, "already a project"),
        ("list_tasks", {"status": "To do"}, "needs a project"),
        ("update_sprint", {"project": "ME", "sprint": "S9"}, "No sprint"),
    ]
    _, err = mcp.call("create_tasks", tasks=[{"title": "ok"}])
    assert not err
    for tool, args, advice in cases:
        text, err = mcp.call(tool, **args)
        assert err and advice in text, (tool, args, text)


def _list_keys(c, parent_key=None):
    ts = c.get("/api/tasks?project=GROC", headers=AUTH).json()
    pid = next(t["id"] for t in ts if t["key"] == parent_key) if parent_key else None
    return [t["key"] for t in ts if t["parent_id"] == pid]


def test_amy_reorders_a_list(client, mcp):
    c = client
    c.post("/api/projects", json={"key": "GROC", "name": "Groceries", "kind": "list"}, headers=AUTH)
    milk, eggs, bread = (
        c.post("/api/tasks", json={"project": "GROC", "title": t}, headers=AUTH).json()["key"]
        for t in ("Milk", "Eggs", "Bread")
    )
    c.post(f"/api/tasks/{milk}/reorder", json={"last": True}, headers=AUTH)

    text, err = mcp.call("reorder_task", task=milk, position="first")
    assert (
        not err and text.startswith(f"Moved {milk} at the top level") and _list_keys(c)[0] == milk
    )
    text, err = mcp.call("reorder_task", task=milk, after=bread)
    assert not err
    order = _list_keys(c)
    assert order.index(milk) == order.index(bread) + 1
    text, err = mcp.call("reorder_task", task=eggs, position="last")
    assert not err and _list_keys(c)[-1] == eggs
    text, err = mcp.call("reorder_task", task=bread, parent=milk)
    assert not err and f"under {milk}" in text and _list_keys(c, milk) == [bread]

    text, _ = mcp.call("list_tasks", project="GROC")
    assert "in list order" in text and f"\n  - {bread} " in text and f"under {milk}" in text

    text, err = mcp.call("reorder_task", task=eggs, after="GROC-99")
    assert err
