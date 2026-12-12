"""The web API (``/api``), live change events, and the MCP endpoint (``/mcp``)."""

import asyncio
import datetime as dt
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app import __version__, quick
from app.assist import AssistError
from app.notify import NotifyError
from app.push import EVENT_TYPES, Push, PushError, clean_patterns, matches
from app.security import require_api_key
from app.service import ALL, Tracker, TrackerError

public = APIRouter()
router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])
mcp = APIRouter(dependencies=[Depends(require_api_key)])


def _t(request: Request) -> Tracker:
    return request.app.state.tracker


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except TrackerError as exc:
        status = 404 if str(exc).startswith("No ") else 400
        raise HTTPException(status, str(exc)) from exc


@public.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__}


@router.get("/system")
async def system(request: Request) -> dict:
    s = request.app.state.settings
    now = dt.datetime.now().astimezone()
    return {"version": __version__, "ai": bool(s.ai_url and s.ai_key), "trash_days": s.trash_days,
            "today": now.date().isoformat(), "now": now.strftime("%Y-%m-%dT%H:%M"),
            "timezone": now.tzname()}  # fmt: skip


# ---- projects ----


class NewProject(BaseModel):
    key: str = Field(max_length=10)
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=5000)
    statuses: list[dict | str] | None = None


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=5000)
    statuses: list[dict | str] | None = None
    fields: list[dict | str] | None = None  # custom field definitions
    archived: bool | None = None


@router.get("/projects")
async def projects(request: Request, archived: bool = False) -> list[dict]:
    return _t(request).db.projects(archived)


@router.post("/projects", status_code=201)
async def create_project(request: Request, body: NewProject) -> dict:
    return _run(_t(request).create_project, body.key, body.name, body.description, body.statuses)


@router.get("/projects/{ref}")
async def get_project(request: Request, ref: str) -> dict:
    t = _t(request)
    p = _run(t.project, ref)
    watchers = [
        w["watcher"] for w in _push(request).watches(target_type="project", target_id=p["id"])
    ]
    return {
        **p,
        "sprints": t.db.sprints(p["id"]),
        "watchers": watchers,
        "watching": "me" in watchers,
    }


@router.patch("/projects/{ref}")
async def update_project(request: Request, ref: str, body: ProjectPatch) -> dict:
    return _run(_t(request).update_project, ref, body.model_dump(exclude_none=True))


# ---- sprints ----


class NewSprint(BaseModel):
    name: str = Field(default="", max_length=80)
    goal: str = Field(default="", max_length=1000)
    start: str | None = None
    end: str | None = None


class SprintPatch(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    goal: str | None = Field(default=None, max_length=1000)
    start: str | None = None
    end: str | None = None
    state: str | None = None  # active (start it) or closed (complete it)
    move_open_to: str | None = (
        None  # where unfinished tasks go when it closes: sprint id or backlog
    )


@router.get("/projects/{ref}/sprints")
async def sprints(request: Request, ref: str, closed: bool = False) -> list[dict]:
    t = _t(request)
    return t.db.sprints(_run(t.project, ref)["id"], include_closed=closed)


@router.post("/projects/{ref}/sprints", status_code=201)
async def create_sprint(request: Request, ref: str, body: NewSprint) -> dict:
    return _run(_t(request).create_sprint, ref, body.name, body.goal, body.start, body.end)


@router.patch("/sprints/{sid}")
async def update_sprint(request: Request, sid: str, body: SprintPatch) -> dict:
    return _run(_t(request).update_sprint, sid, body.model_dump(exclude_unset=True))


# ---- tasks ----


class TaskFields(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=50_000)
    type: str | None = None
    status: str | None = None
    priority: str | None = None
    assignee: str | None = Field(default=None, max_length=60)
    labels: list[str] | None = None
    due: str | None = None
    estimate: float | None = None
    sprint_id: str | None = None
    parent_id: str | None = None
    checklist: list[dict | str] | None = None
    repeat: str | dict | None = None  # words ("every monday") or a rule; null stops it
    remind_at: str | None = None  # YYYY-MM-DDTHH:MM, local time
    custom: dict | None = None  # custom field values, by field id or name
    links: list[dict | str] | None = None


class NewTask(TaskFields):
    project: str
    title: str = Field(max_length=300)


class Move(BaseModel):
    status: str
    after: str | None = None  # the task it goes after; none puts it at the top


class Quick(BaseModel):
    text: str = Field(max_length=1000)
    project: str | None = None
    client: str | None = None


class NewComment(BaseModel):
    body: str = Field(max_length=20_000)


def _client(request: Request) -> str | None:
    return request.headers.get("x-client")


@router.get("/tasks")
async def list_tasks(
    request: Request,
    project: str | None = None,
    status: str | None = None,
    assignee: str | None = None,
    sprint: str | None = None,
    q: str = Query("", max_length=200),
    due: str | None = None,
    label: str | None = None,
    priority: str | None = None,
    parent: str | None = None,
    include_done: bool = True,
    blocked: bool | None = None,
    limit: int = Query(2000, le=5000),
) -> list[dict]:
    # Custom fields filter as field.<name or id>=value.
    custom = {k[6:]: v for k, v in request.query_params.items() if k.startswith("field.")}
    return _run(_t(request).list_tasks, project=project, status=status, assignee=assignee,
                sprint=sprint, query=q, due=due, label=label, priority=priority, parent=parent,
                include_done=include_done, custom=custom or None, blocked=blocked, limit=limit)  # fmt: skip


@router.post("/tasks", status_code=201)
async def create_task(request: Request, body: NewTask) -> dict:
    fields = body.model_dump(exclude_none=True, exclude={"project"})
    return _run(_t(request).create_task, body.project, fields, "you", _client(request))


@router.post("/quick", status_code=201)
async def quick_add(request: Request, body: Quick) -> dict:
    """One line like "Pay rent friday !high #home" becomes a task."""
    t = _t(request)
    parts = quick.parse(body.text)
    project = parts.pop("project", None) or body.project
    if not project:  # the personal list, or the first project if that's gone
        ps = t.db.projects()
        project = "ME" if any(p["key"] == "ME" for p in ps) else (ps[0]["key"] if ps else "ME")
    parts.setdefault("assignee", "me")
    if not parts["labels"]:
        parts.pop("labels")
    return _run(t.create_task, project, parts, "you", body.client or _client(request))


@router.get("/tasks/{ref}")
async def get_task(request: Request, ref: str) -> dict:
    t = _t(request)
    task = _run(t.task, ref)
    out = t.detail(task)
    watches = _push(request).watches(target_type="task", target_id=task["id"])
    out["watchers"] = [w["watcher"] for w in watches]
    out["watching"] = "me" in out["watchers"]
    return out


@router.patch("/tasks/{ref}")
async def update_task(request: Request, ref: str, body: TaskFields) -> dict:
    t = _t(request)
    fields = body.model_dump(exclude_unset=True)
    return t.detail(_run(t.update_task, ref, fields, "you", _client(request)))


@router.post("/tasks/{ref}/move")
async def move_task(request: Request, ref: str, body: Move) -> dict:
    return _run(_t(request).move_task, ref, body.status, body.after, "you", _client(request))


@router.post("/tasks/{ref}/complete")
async def complete_task(request: Request, ref: str, done: bool = True) -> dict:
    return _run(_t(request).complete, ref, done, "you", _client(request))


@router.post("/tasks/{ref}/comments", status_code=201)
async def add_comment(request: Request, ref: str, body: NewComment) -> dict:
    return _run(_t(request).comment, ref, body.body, "you", _client(request))


@router.delete("/tasks/{ref}/comments/{cid}", status_code=204)
async def delete_comment(request: Request, ref: str, cid: str) -> Response:
    t = _t(request)
    if not t.db.delete_comment(_run(t.task, ref)["id"], cid):
        raise HTTPException(404, "No such comment")
    return Response(status_code=204)


@router.delete("/tasks/{ref}", status_code=204)
async def delete_task(request: Request, ref: str, forever: bool = False) -> Response:
    t = _t(request)
    if forever:
        if not t.db.purge_task(ref):
            raise HTTPException(404, "No such task in the trash")
    else:
        _run(t.delete_task, ref)
    return Response(status_code=204)


@router.post("/tasks/{tid}/restore")
async def restore_task(request: Request, tid: str) -> dict:
    t = _t(request)
    if not t.restore_task(tid):
        raise HTTPException(404, "No such task in the trash")
    return t.db.task(tid)


class Snooze(BaseModel):
    minutes: int | None = Field(default=None, ge=1, le=7 * 24 * 60)
    until: str | None = None  # "tomorrow" (9:00)


class Relation(BaseModel):
    relation: str  # blocks, blocked_by, duplicates, duplicated_by, relates
    other: str


class TimeLog(BaseModel):
    minutes: float
    note: str = Field(default="", max_length=500)
    day: str | None = None


@router.post("/tasks/{ref}/snooze")
async def snooze(request: Request, ref: str, body: Snooze) -> dict:
    return _run(_t(request).snooze, ref, body.minutes, body.until)


@router.post("/tasks/{ref}/relations", status_code=201)
async def add_relation(request: Request, ref: str, body: Relation) -> dict:
    t = _t(request)
    return t.detail(_run(t.link, ref, body.relation, body.other, "you", _client(request)))


@router.delete("/tasks/{ref}/relations/{rid}", status_code=204)
async def delete_relation(request: Request, ref: str, rid: str) -> Response:
    t = _t(request)
    task = _run(t.task, ref)
    if not t.db.delete_relation(task["id"], rid):
        raise HTTPException(404, "No such link")
    t.events.publish(
        {
            "kind": "task",
            "type": "changed",
            "id": task["id"],
            "by": "you",
            "client": _client(request),
        }
    )
    return Response(status_code=204)


@router.get("/timer")
async def timer(request: Request) -> dict:
    """The running timer, if any: {running: {task_id, key, title, start} | null, now}."""
    return {"running": _t(request).db.running_timer(), "now": time.time()}


@router.post("/tasks/{ref}/timer")
async def start_timer(request: Request, ref: str) -> dict:
    return _run(_t(request).start_timer, ref)


@router.post("/timer/stop")
async def stop_timer(request: Request) -> dict:
    return {"stopped": _t(request).stop_timer()}


@router.post("/tasks/{ref}/time", status_code=201)
async def log_time(request: Request, ref: str, body: TimeLog) -> dict:
    return _run(_t(request).log_time, ref, body.minutes, body.note, body.day)


@router.delete("/tasks/{ref}/time/{eid}", status_code=204)
async def delete_time(request: Request, ref: str, eid: str) -> Response:
    t = _t(request)
    if not t.db.delete_time(_run(t.task, ref)["id"], eid):
        raise HTTPException(404, "No such time entry")
    return Response(status_code=204)


@router.get("/time")
async def time_total(
    request: Request, project: str | None = None, sprint: str | None = None
) -> dict:
    t = _t(request)
    p = _run(t.project, project) if project else None
    s = _run(t.sprint, sprint) if sprint else None
    return {"minutes": t.time_totals(project=p, sprint=s)}


@router.get("/sprints/{sid}/report")
async def sprint_report(request: Request, sid: str) -> dict:
    return _run(_t(request).sprint_report, sid)


# ---- settings ----


class SettingsPatch(BaseModel):
    ntfy_url: str | None = Field(default=None, max_length=500)
    ntfy_token: str | None = Field(default=None, max_length=500)
    digest_enabled: bool | None = None
    digest_time: str | None = None
    app_url: str | None = Field(default=None, max_length=500)
    ai_model: str | None = Field(default=None, max_length=200)
    watch_assigned: bool | None = None  # notify me about tasks assigned to me (default on)


def _settings_view(values: dict) -> dict:
    out = {k: v for k, v in values.items() if k not in ("ntfy_token", "digest_sent")}
    out["ntfy_token_set"] = bool(values.get("ntfy_token"))  # the token is write-only
    return out


@router.get("/settings")
async def get_settings(request: Request) -> dict:
    return _settings_view(_t(request).settings())


@router.put("/settings")
async def put_settings(request: Request, body: SettingsPatch) -> dict:
    return _settings_view(_run(_t(request).set_settings, body.model_dump(exclude_unset=True)))


@router.post("/settings/ntfy/test")
async def test_ntfy(request: Request) -> dict:
    try:
        sent = await request.app.state.notifier.push(
            "Tasks", "Notifications from Tasks work.", tags="white_check_mark"
        )
    except NotifyError as exc:
        raise HTTPException(502, str(exc)) from exc
    if not sent:
        raise HTTPException(400, "Set the ntfy topic address first.")
    return {"sent": True}


# ---- AI ----


class AiTask(BaseModel):
    task: str


class AiSprint(BaseModel):
    sprint: str


class AiNote(BaseModel):
    note: str


async def _assist(request: Request, fn, *args):
    try:
        return await fn(*args)
    except AssistError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("/ai/models")
async def ai_models(request: Request) -> dict:
    ai = request.app.state.ai
    if not ai.configured:
        return {"configured": False, "models": [], "selected": None}
    from app.ai import AIError

    try:
        models = [m.id for m in await ai.chat_models()]
    except AIError as exc:
        return {"configured": True, "models": [], "selected": None, "error": str(exc)}
    chosen = _t(request).settings().get("ai_model")
    return {"configured": True, "models": models, "selected": chosen if chosen in models else None}


@router.post("/ai/breakdown")
async def ai_breakdown(request: Request, body: AiTask) -> dict:
    task = _run(_t(request).task, body.task)
    return {"subtasks": await _assist(request, request.app.state.assistant.breakdown, task)}


@router.post("/ai/describe")
async def ai_describe(request: Request, body: AiTask) -> dict:
    task = _run(_t(request).task, body.task)
    return {"description": await _assist(request, request.app.state.assistant.describe, task)}


@router.post("/ai/sprint-summary")
async def ai_sprint_summary(request: Request, body: AiSprint) -> dict:
    report = _run(_t(request).sprint_report, body.sprint)
    return {"summary": await _assist(request, request.app.state.assistant.sprint_summary, report)}


@router.post("/ai/plan-day")
async def ai_plan_day(request: Request) -> dict:
    return {"plan": await _assist(request, request.app.state.assistant.plan_day, dt.date.today())}


@router.post("/ai/note-tasks")
async def ai_note_tasks(request: Request, body: AiNote) -> dict:
    note = _run(_t(request).note, body.note)
    return {
        "tasks": await _assist(
            request, request.app.state.assistant.note_tasks, note, dt.date.today()
        )
    }


# ---- notes ----


class NewNote(BaseModel):
    title: str = Field(default="Untitled", max_length=300)
    body: str = Field(default="", max_length=200_000)
    project: str | None = None


class NotePatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=200_000)
    pinned: bool | None = None
    project: str | None = None


@router.get("/notes")
async def list_notes(request: Request, project: str | None = None,
                     q: str = Query("", max_length=200), trash: bool = False) -> list[dict]:  # fmt: skip
    t = _t(request)
    pid = None if project is None else ("" if project == "none" else _run(t.project, project)["id"])
    return t.db.notes(pid, q, trash)


@router.post("/notes", status_code=201)
async def create_note(request: Request, body: NewNote) -> dict:
    return _run(
        _t(request).create_note, body.title, body.body, body.project, "you", _client(request)
    )


@router.get("/notes/{nid}")
async def get_note(request: Request, nid: str) -> dict:
    n = _t(request).db.note(nid)
    if n is None:
        raise HTTPException(404, "No such note")
    return n


@router.patch("/notes/{nid}")
async def update_note(request: Request, nid: str, body: NotePatch) -> dict:
    t = _t(request)
    if t.db.note(nid) is None:
        raise HTTPException(404, "No such note")
    return _run(t.update_note, nid, body.model_dump(exclude_unset=True), "you", _client(request))


@router.delete("/notes/{nid}", status_code=204)
async def delete_note(request: Request, nid: str, forever: bool = False) -> Response:
    t = _t(request)
    if forever:
        if not t.db.purge_note(nid):
            raise HTTPException(404, "No such note in the trash")
    else:
        if t.db.note(nid) is None:
            raise HTTPException(404, "No such note")
        t.delete_note(nid)
    return Response(status_code=204)


@router.post("/notes/{nid}/restore")
async def restore_note(request: Request, nid: str) -> dict:
    t = _t(request)
    if not t.db.set_deleted("notes", nid, False):
        raise HTTPException(404, "No such note in the trash")
    t.events.publish({"kind": "note", "type": "created", "id": nid, "by": "you"})
    return t.db.note(nid)


@router.get("/notes/{nid}/revisions")
async def note_revisions(request: Request, nid: str) -> list[dict]:
    return _t(request).db.note_revisions(nid)


@router.post("/notes/{nid}/revisions/{rid}/restore")
async def restore_note_revision(request: Request, nid: str, rid: str) -> dict:
    t = _t(request)
    rev = t.db.note_revision(nid, rid)
    if rev is None:
        raise HTTPException(404, "No such revision")
    return _run(t.update_note, nid, {"title": rev["title"], "body": rev["body"]}, "you",
                new_revision=True)  # fmt: skip


# ---- search and trash ----


@router.get("/search")
async def search(request: Request, q: str = Query(..., min_length=1, max_length=200)) -> dict:
    t = _t(request)
    return {"tasks": t.list_tasks(query=q, limit=30), "notes": t.db.notes(None, q, limit=20)}


@router.get("/trash")
async def trash(request: Request) -> dict:
    t = _t(request)
    return {"tasks": t.db.trashed_tasks(), "notes": t.db.notes(None, "", trash=True)}


# ---- live changes ----


@router.get("/events")
async def events(request: Request) -> StreamingResponse:
    """Server-sent events: {kind: task|note|project|sprint, type, id, project, by, client}."""
    hub = _t(request).events

    async def stream():
        q = hub.subscribe(ALL)
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(q.get(), 15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            hub.unsubscribe(ALL, q)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})  # fmt: skip


# ---- push: event log, stream, watches, notifications, webhooks ----


def _push(request: Request) -> Push:
    return request.app.state.push


def _target(t: Tracker, ref: str) -> tuple[str, dict]:
    """A watch or webhook target: a task key (WEB-12) or a project key (WEB)."""
    ref = (ref or "").strip()
    task = t.db.task(ref)
    if task:
        return "task", task
    project = t.db.project(ref)
    if project:
        return "project", project
    raise HTTPException(404, f'No task or project "{ref}"')


def _types(types: str | None) -> list[str] | None:
    if not types:
        return None
    try:
        return clean_patterns(types)
    except PushError as exc:
        raise HTTPException(400, str(exc)) from exc


def _scope(t: Tracker, project: str | None, task: str | None) -> tuple[str | None, str | None]:
    pid = _run(t.project, project)["id"] if project else None
    tid = _run(t.task, task)["id"] if task else None
    return pid, tid


@router.get("/event-types")
async def event_types() -> dict:
    """Every event type, with what it means. Subscriptions take these or patterns (task.*)."""
    return EVENT_TYPES


@router.get("/activity")
async def activity(
    request: Request,
    project: str | None = None,
    task: str | None = None,
    types: str | None = Query(
        None, description="Comma-separated types or patterns, e.g. task.*,sprint.started"
    ),
    after: int | None = Query(None, description="Only events after this id (oldest first)"),
    before: int | None = Query(None, description="Only events before this id (newest first)"),
    limit: int = Query(100, ge=1, le=500),
) -> dict:
    """The event log: what happened, by whom, with what changed. Page with after/before."""
    t = _t(request)
    pid, tid = _scope(t, project, task)
    events = _push(request).events(after=after, before=before, project_id=pid, task_id=tid,
                                   types=_types(types), limit=limit)  # fmt: skip
    return {"events": events, "last_id": _push(request).last_id()}


@router.get("/stream")
async def stream(
    request: Request,
    project: str | None = None,
    task: str | None = None,
    types: str | None = None,
    after: int | None = None,
    notifications: str | None = Query(
        None, description="Also send this watcher's notifications (me, amy...)"
    ),
) -> StreamingResponse:
    """Server-sent events for integrations: each event's full payload, with its id and type.
    Reconnecting with Last-Event-ID (or ?after=) first sends what was missed (30 days kept)."""
    t = _t(request)
    pid, tid = _scope(t, project, task)
    patterns = _types(types)
    push = _push(request)
    hub = t.events
    last = request.headers.get("last-event-id")
    start = int(last) if last and last.isdigit() else after

    def wanted(e: dict) -> bool:
        if e.get("kind") == "notification":
            return bool(notifications) and e.get("watcher") == notifications
        if pid and (e.get("project") or {}).get("id") != pid:
            return False
        if tid and (e.get("task") or {}).get("id") != tid:
            return False
        return not patterns or matches(patterns, e.get("types") or [e.get("type")])

    def frame(e: dict) -> str:
        if e.get("kind") == "notification":
            return f"event: notification\ndata: {json.dumps(e)}\n\n"
        return f"id: {e['id']}\nevent: {e['type']}\ndata: {json.dumps(e)}\n\n"

    async def gen():
        q = hub.subscribe("stream")  # subscribe first, so nothing falls between replay and live
        sent = 0
        try:
            yield "retry: 3000\n\n"
            if start is not None:
                cursor = start
                while True:
                    page = push.events(
                        after=cursor, project_id=pid, task_id=tid, types=patterns, limit=500
                    )
                    for e in page:
                        yield frame(e)
                        sent = max(sent, e["id"])
                    if len(page) < 500:
                        break
                    cursor = page[-1]["id"]
                # Everything up to here was sent or filtered out: skip it if it comes again live.
                sent = max(sent, push.last_id())
            while not await request.is_disconnected():
                try:
                    e = await asyncio.wait_for(q.get(), 15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if e.get("kind") != "notification" and e.get("id", 0) <= sent:
                    continue
                if wanted(e):
                    yield frame(e)
        finally:
            hub.unsubscribe("stream", q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})  # fmt: skip


class WatchIn(BaseModel):
    target: str = Field(description="A task key (WEB-12) or a project key (WEB)")
    watcher: str = Field(default="me", max_length=60)
    events: list[str] | None = None


@router.get("/watches")
async def list_watches(
    request: Request, watcher: str | None = None, target: str | None = None
) -> list[dict]:
    t = _t(request)
    ttype, item = _target(t, target) if target else (None, None)
    out = _push(request).watches(watcher, ttype, item["id"] if item else None)
    for w in out:
        if w["target_type"] == "task":
            x = t.db.task(w["target_id"], deleted=True)
            w["target"] = {"key": x["key"], "title": x["title"]} if x else None
        else:
            x = t.db.project(w["target_id"])
            w["target"] = {"key": x["key"], "name": x["name"]} if x else None
    return out


@router.post("/watches", status_code=201)
async def add_watch(request: Request, body: WatchIn) -> dict:
    ttype, item = _target(_t(request), body.target)
    try:
        return _push(request).watch(body.watcher.strip() or "me", ttype, item["id"], body.events)
    except PushError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/watches", status_code=204)
async def remove_watch(request: Request, target: str, watcher: str = "me") -> Response:
    ttype, item = _target(_t(request), target)
    if not _push(request).unwatch(watcher, ttype, item["id"]):
        raise HTTPException(404, "Not watching that")
    return Response(status_code=204)


@router.get("/notifications")
async def notifications(request: Request, watcher: str = "me", unread: bool = False,
                        limit: int = Query(50, le=200)) -> dict:  # fmt: skip
    p = _push(request)
    return {"notifications": p.notifications(watcher, unread, limit), "unread": p.unread(watcher)}


class ReadIn(BaseModel):
    watcher: str = "me"
    ids: list[int] | None = None  # none: all of them


@router.post("/notifications/read")
async def read_notifications(request: Request, body: ReadIn) -> dict:
    p = _push(request)
    p.mark_read(body.watcher, body.ids)
    return {"unread": p.unread(body.watcher)}


class WebhookIn(BaseModel):
    name: str = Field(default="", max_length=80)
    url: str = Field(max_length=2000)
    events: list[str] | None = None
    project: str | None = None  # only events of this project (key)
    task: str | None = None  # only events of this task (key)


class WebhookPatch(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    url: str | None = Field(default=None, max_length=2000)
    events: list[str] | None = None
    project: str | None = None
    task: str | None = None
    active: bool | None = None
    rotate_secret: bool | None = None


def _hook_scope(t: Tracker, body) -> dict:
    out = {}
    fields = body.model_fields_set
    if "project" in fields:
        out["project_id"] = _run(t.project, body.project)["id"] if body.project else None
    if "task" in fields:
        out["task_id"] = _run(t.task, body.task)["id"] if body.task else None
    return out


@router.get("/webhooks")
async def list_webhooks(request: Request) -> list[dict]:
    return _push(request).webhooks()


@router.post("/webhooks", status_code=201)
async def create_webhook(request: Request, body: WebhookIn) -> dict:
    """Returns the secret once; it signs every delivery (X-Amy-Signature)."""
    scope = _hook_scope(_t(request), body)
    try:
        return _push(request).create_webhook(body.name, body.url, body.events, **scope)
    except PushError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/webhooks/{hid}")
async def get_webhook(request: Request, hid: str, reveal: bool = False) -> dict:
    hook = _push(request).webhook(hid, reveal)
    if hook is None:
        raise HTTPException(404, "No such webhook")
    return {**hook, "deliveries": _push(request).deliveries(hid)}


@router.patch("/webhooks/{hid}")
async def update_webhook(request: Request, hid: str, body: WebhookPatch) -> dict:
    fields = body.model_dump(exclude_unset=True, exclude={"project", "task"})
    fields |= _hook_scope(_t(request), body)
    try:
        return _push(request).update_webhook(hid, fields)
    except KeyError:
        raise HTTPException(404, "No such webhook") from None
    except PushError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/webhooks/{hid}", status_code=204)
async def delete_webhook(request: Request, hid: str) -> Response:
    if not _push(request).delete_webhook(hid):
        raise HTTPException(404, "No such webhook")
    return Response(status_code=204)


@router.post("/webhooks/{hid}/test")
async def test_webhook(request: Request, hid: str) -> dict:
    """Send a ping now and report how it went."""
    push = _push(request)
    try:
        d = push.ping(hid)
    except KeyError:
        raise HTTPException(404, "No such webhook") from None
    await push.deliver_due(request.app.state.http)
    return push.db.one("SELECT * FROM deliveries WHERE id = ?", (d["id"],))


@router.post("/deliveries/{did}/redeliver")
async def redeliver(request: Request, did: str) -> dict:
    try:
        return _push(request).redeliver(did)
    except KeyError:
        raise HTTPException(404, "No such delivery") from None


# ---- MCP ----


@mcp.post("/mcp")
async def mcp_post(request: Request) -> Response:
    return await request.app.state.mcp.handle(request)


@public.get("/mcp")
async def mcp_get() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
