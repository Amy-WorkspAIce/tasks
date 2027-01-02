"""The web API (``/api``), live change events, and the MCP endpoint (``/mcp``)."""

import asyncio
import datetime as dt
import json
import re
import time

import httpx
from amy_common.create import CreateIn, created
from amy_common.files import FileError, sort_rows
from amy_common.identity import SERVICE, use
from amy_common.search import search_item
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app import __version__, batch, flow, quick, stats, timeline
from app.access import ITEM_TYPES, Access, AccessError, Actor
from app.assist import AssistError
from app.attachments import AttachmentError
from app.file_api import pinned_first
from app.github import GitHubError
from app.jira_import import MAX_CSV_BYTES, JiraError
from app.notify import NotifyError
from app.planner import Planner
from app.push import EVENT_TYPES, Push, PushError, clean_patterns, matches
from app.review import Review, week_of
from app.scopes import SCOPES
from app.security import require_api_key
from app.service import ALL, Tracker, TrackerError
from app.templates import Templates

public = APIRouter()
router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])
mcp = APIRouter(dependencies=[Depends(require_api_key)])


def _t(request: Request) -> Tracker:
    return request.app.state.tracker


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except AccessError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except TrackerError as exc:
        status = 404 if str(exc).startswith("No ") else 400
        raise HTTPException(status, str(exc)) from exc


def _actor(request: Request) -> Actor:
    return request.state.actor


def _access(request: Request) -> Access:
    return request.app.state.access


def _by(request: Request) -> str:
    """Who a change is by: the signed-in person; for the API key its owner (or "you" before
    anyone signed in)."""
    actor = _actor(request)
    if actor.service:
        return _access(request).owner() or "you"
    return actor.username


def _admin(request: Request) -> None:
    if not _actor(request).admin:
        raise HTTPException(403, "Only hub admins can change this.")


def _me(request: Request) -> str:
    return _access(request).me(_actor(request))


@public.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__}


class HubSignIn(BaseModel):
    token: str = Field(max_length=4000)


@public.post("/api/auth/hub")
async def sign_in(request: Request, body: HubSignIn) -> dict:
    """Exchange the hub's sign-in token (from its Open button) for a Tasks session."""
    access = _access(request)
    session, actor, claimed = _run(access.sign_in, body.token)
    _t(request).ensure_personal(actor.username)
    return {"session": session, "user": {"username": actor.username, "role": actor.role},
            "claimed": claimed}  # fmt: skip


@router.post("/auth/sign-out")
async def sign_out(request: Request) -> dict:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer tks_"):
        _access(request).sign_out(auth[7:])
    return {"signed_out": True}


@router.get("/me")
async def me(request: Request) -> dict:
    """Who you are here: an account from the hub, or the API key (sees everything)."""
    actor, access = _actor(request), _access(request)
    personal = access.personal_project(_me(request))
    return {"username": _me(request), "role": actor.role, "service": actor.service,
            "owner": access.owner(), "accounts": access.accounts,
            "personal_project": personal["key"] if personal else None}  # fmt: skip


class ServiceKeyScope(BaseModel):
    projects: list[str] = Field(min_length=1, max_length=200)
    role: str = "editor"
    scopes: list[str] | None = Field(default=None, max_length=100)


class NewServiceKey(ServiceKeyScope):
    name: str = Field(min_length=2, max_length=32)


def _scope_projects(request: Request, refs: list[str]) -> list[dict]:
    return [_run(_t(request).project, ref, "viewer") for ref in refs]


@router.get("/service-keys")
async def service_keys(request: Request) -> list[dict]:
    """Keys for scripts and agents, each acting as a named bot on chosen projects."""
    _admin(request)
    return _access(request).service_keys()


@router.post("/service-keys", status_code=201)
async def create_service_key(request: Request, body: NewServiceKey) -> dict:
    """Create a bot and its key (returned once: store it, it can't be shown again)."""
    _admin(request)
    projects = _scope_projects(request, body.projects)
    key, info = _run(_access(request).create_service_key, body.name, projects, body.role,
                     _actor(request), body.scopes)  # fmt: skip
    return {**info, "key": key}


@router.put("/service-keys/{key_id}")
async def set_service_key_scope(request: Request, key_id: str, body: ServiceKeyScope) -> dict:
    _admin(request)
    projects = _scope_projects(request, body.projects)
    return _run(_access(request).set_service_scope, key_id, projects, body.role, _actor(request),
                body.scopes)  # fmt: skip


@router.post("/service-keys/{key_id}/rotate")
async def rotate_service_key(request: Request, key_id: str) -> dict:
    """Replace the key (the old one stops working); the bot and its access stay."""
    _admin(request)
    return {"key": _run(_access(request).rotate_service_key, key_id)}


@router.delete("/service-keys/{key_id}", status_code=204)
async def revoke_service_key(request: Request, key_id: str) -> Response:
    _admin(request)
    _run(_access(request).revoke_service_key, key_id)
    return Response(status_code=204)


class HubAccount(BaseModel):
    name: str = Field(min_length=2, max_length=32)
    key_hash: str = Field(min_length=64, max_length=64)
    grants: dict = {}
    sponsor: str | None = Field(default=None, max_length=60)


def _hub_only(request: Request) -> None:
    if not _actor(request).service:
        raise HTTPException(403, "Only the hub (with this app's API key) manages these.")


@router.put("/service-keys/hub/{account_id}")
async def put_hub_account(request: Request, account_id: str, body: HubAccount) -> dict:
    """The hub adds or updates one of its service accounts (only the key's hash is sent).
    ``grants`` ``{"projects": ["AMY"], "role": "editor"}`` sets which projects it can use."""
    _hub_only(request)
    notes = _run(_access(request).put_hub_account, account_id, body.name, body.key_hash,
                 body.grants, body.sponsor)  # fmt: skip
    return {"ok": True, "notes": notes}


@router.delete("/service-keys/hub/{account_id}", status_code=204)
async def remove_hub_account(request: Request, account_id: str) -> Response:
    _hub_only(request)
    _run(_access(request).remove_hub_account, account_id)
    return Response(status_code=204)


@router.get("/scopes")
async def scopes() -> list[dict]:
    """Everything a service account can be given, by area (also in the app's manifest)."""
    return SCOPES.manifest()


@router.get("/service-accounts/me")
async def service_account_me(request: Request) -> dict:
    """Who this key is and what it may do: ``scopes`` is null when nothing limits it (people,
    the API key). Any key can ask this."""
    actor = _actor(request)
    projects = None
    if actor.bot:
        keys = [k for k in _access(request).service_keys() if k["name"] == actor.username]
        projects = [p["key"] for k in keys for p in k["projects"]]
    scopes = sorted(actor.scopes) if actor.scopes is not None else None
    return {"username": actor.username, "role": actor.role, "app": "tasks", "scopes": scopes,
            "projects": projects}  # fmt: skip


@router.get("/users")
async def users(request: Request) -> list[dict]:
    """People who have signed in to Tasks (to share with or assign to)."""
    return _access(request).users()


@router.get("/shared")
async def shared_with_me(request: Request) -> dict:
    """Projects, tasks and notes other people shared with you."""
    return _access(request).shared_with_me(_actor(request))


def _item(request: Request, item_type: str, ref: str) -> dict:
    t = _t(request)
    if item_type == "project":
        return _run(t.project, ref)
    if item_type == "task":
        return _run(t.task, ref)
    if item_type == "note":
        return _note(request, ref)
    raise HTTPException(400, f"You can share a {', a '.join(ITEM_TYPES)}.")


class ShareIn(BaseModel):
    username: str = Field(max_length=40, description="A hub username, or everyone")
    role: str | None = Field(default="viewer", description="viewer or editor; null stops sharing")


class TransferIn(BaseModel):
    username: str = Field(max_length=40)


@router.get("/shares/{item_type}/{ref}")
async def get_shares(request: Request, item_type: str, ref: str) -> dict:
    item = _item(request, item_type, ref)
    access = _access(request)
    owner = item.get("owner")
    if item_type == "task":
        owner = (_t(request).db.project(item["project_id"]) or {}).get("owner")
    return {"owner": owner, "role": access.role(item_type, item, _actor(request)),
            "can_share": access.can_share(item_type, item, _actor(request)),
            "shares": access.shares(item_type, item["id"])}  # fmt: skip


@router.put("/shares/{item_type}/{ref}")
async def put_share(request: Request, item_type: str, ref: str, body: ShareIn) -> dict:
    """Share with someone (or everyone) as viewer or editor; role null stops sharing."""
    item = _item(request, item_type, ref)
    shares = _run(
        _access(request).share, item_type, item, body.username, body.role, _actor(request)
    )
    _t(request).events.publish({"kind": "share", "type": "changed", "id": item["id"],
                                "item_type": item_type, "by": _by(request)})  # fmt: skip
    return {"shares": shares}


@router.delete("/shares/{item_type}/{ref}")
async def delete_share(request: Request, item_type: str, ref: str, username: str) -> dict:
    item = _item(request, item_type, ref)
    shares = _run(_access(request).share, item_type, item, username, None, _actor(request))
    _t(request).events.publish({"kind": "share", "type": "changed", "id": item["id"],
                                "item_type": item_type, "by": _by(request)})  # fmt: skip
    return {"shares": shares}


@router.post("/shares/{item_type}/{ref}/transfer")
async def transfer(request: Request, item_type: str, ref: str, body: TransferIn) -> dict:
    """Give a project or note to someone else; you keep editor access."""
    item = _item(request, item_type, ref)
    _run(_access(request).transfer, item_type, item, body.username.strip(), _actor(request))
    return {"owner": body.username.strip()}


@router.get("/system")
async def system(request: Request) -> dict:
    s = request.app.state.settings
    now = dt.datetime.now().astimezone()
    return {"version": __version__, "ai": bool(s.ai_url and s.ai_key),
            "suite_apps": request.app.state.titles.connected(), "trash_days": s.trash_days,
            "today": now.date().isoformat(), "now": now.strftime("%Y-%m-%dT%H:%M"),
            "timezone": now.tzname()}  # fmt: skip


class NewProject(BaseModel):
    key: str = Field(default="", max_length=10)
    kind: str = "project"
    template: str | None = None
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=5000)
    statuses: list[dict | str] | None = None


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=5000)
    statuses: list[dict | str] | None = None
    fields: list[dict | str] | None = None
    github: list[str] | str | None = None
    archived: bool | None = None
    board: dict | None = None
    kind: str | None = None


class BoardSettingsIn(BaseModel):
    settings: dict | None = None
    which: str = "mine"


@router.get("/projects/{ref}/board-settings")
async def board_settings(request: Request, ref: str) -> dict:
    """Your view of the project's board: ``default`` (the project's), ``mine`` (yours, or
    null) and ``effective`` (what the board shows)."""
    return _run(_t(request).board_settings, ref)


@router.put("/projects/{ref}/board-settings")
async def set_board_settings(request: Request, ref: str, body: BoardSettingsIn) -> dict:
    return _run(_t(request).set_board_settings, ref, body.settings, body.which, _by(request))


@router.get("/projects")
async def projects(request: Request, archived: bool = False) -> list[dict]:
    """The projects you can see, in your own sidebar order (``order``, ``area``: AMY-181),
    each with your role (owner, editor or viewer)."""
    t, access, actor = _t(request), _access(request), _actor(request)
    return [{**p, "role": access.project_role(p, actor)}
            for p in t.organize.ordered(t.projects(archived))]  # fmt: skip


@router.get("/sidebar")
async def sidebar(request: Request) -> dict:
    """Your areas and where each list and project sits: your own arrangement (AMY-97)."""
    return _t(request).organize.sidebar()


class ProjectOrder(BaseModel):
    ids: list[str] = Field(max_length=2000)


@router.put("/me/project-order")
async def set_project_order(request: Request, body: ProjectOrder) -> dict:
    """Your whole sidebar order at once (keys or ids); areas stay as they are."""
    o = _t(request).organize
    _run(o.set_order, body.ids)
    return o.sidebar()


class ProjectMove(BaseModel):
    project: str = Field(max_length=80)
    after: str | None = Field(default=None, max_length=80)
    before: str | None = Field(default=None, max_length=80)
    position: str | None = Field(default=None, pattern="^(first|last)$")
    area: str | None = Field(default=None, max_length=80)


@router.post("/me/project-order/move")
async def move_project(request: Request, body: ProjectMove) -> dict:
    """Put one list or project after / before another, first or last, or into an area
    (``area``: its id or name, null for none; leave it out to keep it)."""
    o = _t(request).organize
    area = body.area if "area" in body.model_fields_set else ...
    _run(o.move_project, body.project, body.after, body.before, body.position, area)
    return o.sidebar()


@router.delete("/me/project-order")
async def reset_project_order(request: Request) -> dict:
    """Back to A to Z (inside each area)."""
    o = _t(request).organize
    o.reset_order()
    return o.sidebar()


class AreaIn(BaseModel):
    name: str | None = Field(default=None, max_length=60)
    collapsed: bool | None = None
    after: str | None = Field(default=None, max_length=80)
    position: str | None = Field(default=None, pattern="^(first|last)$")


@router.get("/areas")
async def list_areas(request: Request) -> list[dict]:
    return _t(request).organize.areas()


@router.post("/areas", status_code=201)
async def create_area(request: Request, body: AreaIn) -> dict:
    return _run(_t(request).organize.create_area, body.name or "")


class AreaOrder(BaseModel):
    ids: list[str] = Field(max_length=200)


@router.put("/areas/order")
async def order_areas(request: Request, body: AreaOrder) -> list[dict]:
    return _t(request).organize.order_areas(body.ids)


@router.patch("/areas/{ref}")
async def update_area(request: Request, ref: str, body: AreaIn) -> dict:
    return _run(_t(request).organize.update_area, ref, body.model_dump(exclude_unset=True))


@router.delete("/areas/{ref}", status_code=204)
async def delete_area(request: Request, ref: str) -> None:
    """The area goes; its lists and projects stay, outside any area."""
    _run(_t(request).organize.delete_area, ref)


@router.get("/counts")
async def counts(request: Request) -> dict:
    """The numbers next to Inbox and Today in the sidebar: what still waits in your Inbox (no
    date, not someday, not in your Today), and what Today shows (overdue, today, this evening)."""
    t = _t(request)
    inbox = t.default_project()
    n_inbox = len(_run(t.organize.waiting))
    groups = t.smart.view("today")["groups"]
    n_today = sum(len(g["tasks"]) for g in groups if g["id"] != "blocked")
    return {"inbox": n_inbox, "inbox_key": inbox, "today": n_today}


@router.get("/inbox/waiting")
async def inbox_waiting(request: Request) -> list[dict]:
    """The Inbox tasks still to triage, in list order: no date, not someday, not in your Today."""
    return sorted(_run(_t(request).organize.waiting), key=lambda x: x["rank"])


@router.get("/inbox/suggest")
async def inbox_suggest(request: Request, keys: str = Query("", max_length=8000)) -> list[dict]:
    """Where each of these tasks probably belongs (AMY-93): lists, projects and sections whose
    tasks use the same words. For Amy's own reading, use POST /api/ai/triage."""
    return _t(request).organize.suggest([k for k in keys.split(",") if k.strip()])


class SectionIn(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    archived: bool | None = None
    after: str | None = Field(default=None, max_length=80)
    position: str | None = Field(default=None, pattern="^(first|last)$")


@router.get("/projects/{ref}/sections")
async def list_sections(request: Request, ref: str, archived: bool = True) -> list[dict]:
    """A list's or project's sections (headings, AMY-92), in order, with their open tasks."""
    return _run(_t(request).organize.sections, ref, archived)


@router.post("/projects/{ref}/sections", status_code=201)
async def create_section(request: Request, ref: str, body: SectionIn) -> dict:
    """A new section, last (or right after ``after``; "" puts it first)."""
    return _run(_t(request).organize.create_section, ref, body.name or "", body.after,
                _by(request))  # fmt: skip


@router.patch("/sections/{sid}")
async def update_section(request: Request, sid: str, body: SectionIn) -> dict:
    """Rename, archive (``archived``) or move (``after`` another section, or ``position``)."""
    return _run(_t(request).organize.update_section, sid, body.model_dump(exclude_unset=True),
                _by(request))  # fmt: skip


@router.delete("/sections/{sid}", status_code=204)
async def delete_section(request: Request, sid: str) -> None:
    """The heading goes; its tasks stay, without a section."""
    _run(_t(request).organize.delete_section, sid, _by(request))


@router.get("/admin/projects")
async def every_project(request: Request) -> list[dict]:
    """Every project and list, with its owner and shares: for hub admins (AMY-119)."""
    _admin(request)
    return _access(request).every_project()


@router.post("/projects", status_code=201)
async def create_project(request: Request, body: NewProject) -> dict:
    t = _t(request)
    if body.template:
        _run(t.smart.template, body.template)
    p = _run(t.create_project, body.key, body.name, body.description, body.statuses,
             by=_by(request), kind=body.kind)  # fmt: skip
    if body.template:
        _run(t.smart.fill, p, body.template, _by(request))
    return p


@router.get("/projects/{ref}")
async def get_project(request: Request, ref: str) -> dict:
    t = _t(request)
    p = _run(t.project, ref)
    watchers = [
        w["watcher"] for w in _push(request).watches(target_type="project", target_id=p["id"])
    ]
    access, actor = _access(request), _actor(request)
    return {
        **p,
        "sprints": t.db.sprints(p["id"]),
        "watchers": watchers,
        "watching": _me(request) in watchers,
        "role": access.project_role(p, actor),
        "shared": bool(access.shares("project", p["id"])),
    }


@router.patch("/projects/{ref}")
async def update_project(request: Request, ref: str, body: ProjectPatch) -> dict:
    return _run(_t(request).update_project, ref, body.model_dump(exclude_none=True),
                _by(request))  # fmt: skip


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
    state: str | None = None
    move_open_to: str | None = None


@router.get("/projects/{ref}/sprints")
async def sprints(request: Request, ref: str, closed: bool = False) -> list[dict]:
    t = _t(request)
    return t.db.sprints(_run(t.project, ref, "viewer")["id"], include_closed=closed)


@router.post("/projects/{ref}/sprints", status_code=201)
async def create_sprint(request: Request, ref: str, body: NewSprint) -> dict:
    return _run(_t(request).create_sprint, ref, body.name, body.goal, body.start, body.end,
                _by(request))  # fmt: skip


@router.patch("/sprints/{sid}")
async def update_sprint(request: Request, sid: str, body: SprintPatch) -> dict:
    return _run(_t(request).update_sprint, sid, body.model_dump(exclude_unset=True), _by(request))


class TaskFields(BaseModel):
    habit: bool | None = None
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=50_000)
    type: str | None = None
    status: str | None = None
    priority: str | None = None
    assignee: str | None = Field(default=None, max_length=60)
    labels: list[str] | None = None
    due: str | None = None
    start: str | None = None
    someday: bool | None = None
    estimate: float | None = None
    sprint_id: str | None = None
    parent_id: str | None = None
    checklist: list[dict | str] | None = None
    repeat: str | dict | None = None
    remind_at: str | None = None
    reminders: list[dict] | None = Field(default=None, max_length=10)
    custom: dict | None = None
    links: list[dict | str] | None = None
    blocked_reason: str | None = Field(default=None, max_length=300)
    section_id: str | None = Field(default=None, max_length=80)
    section: str | None = Field(default=None, max_length=80)

    def fields(self, unset: bool = False) -> dict:
        """The fields to change; ``section`` (a name) is the same as ``section_id``."""
        out = self.model_dump(exclude_unset=unset, exclude_none=not unset,
                              exclude={"project"})  # fmt: skip
        if "section" in out:
            out["section_id"] = out.pop("section")
        return out


class NewTask(TaskFields):
    project: str
    title: str = Field(max_length=300)


class TaskPatch(TaskFields):
    project: str | None = Field(default=None, max_length=40)


class Move(BaseModel):
    status: str
    after: str | None = None


class Reorder(BaseModel):
    after: str | None = None
    before: str | None = None
    last: bool = False
    parent: str | None = None
    section: str | None = Field(default=None, max_length=80)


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
    available: bool | None = None,
    limit: int = Query(2000, le=5000),
) -> list[dict]:
    custom = {k[6:]: v for k, v in request.query_params.items() if k.startswith("field.")}
    return _run(_t(request).list_tasks, project=project, status=status, assignee=assignee,
                sprint=sprint, query=q, due=due, label=label, priority=priority, parent=parent,
                include_done=include_done, custom=custom or None, blocked=blocked,
                available=available, limit=limit)  # fmt: skip


@router.post("/tasks", status_code=201)
async def create_task(request: Request, body: NewTask) -> dict:
    return _run(_t(request).create_task, body.project, body.fields(), _by(request),
                _client(request))  # fmt: skip


class Quick(BaseModel):
    text: str = Field(max_length=1000)
    project: str | None = None
    section: str | None = Field(default=None, max_length=80)
    client: str | None = None


def _quick_parts(t: Tracker, body: Quick) -> tuple[str, dict]:
    parts = quick.parse(body.text)
    project = parts.pop("project", None) or body.project or t.default_project()
    section = parts.pop("section", None) or body.section
    if section:
        parts["section_id"] = section
    parts.setdefault("assignee", "me")
    if not parts["labels"]:
        parts.pop("labels")
    return project, parts


@router.post("/quick", status_code=201)
async def quick_add(request: Request, body: Quick) -> dict:
    """One line like "Pay rent friday !high #home +HOME /Bills" becomes a task (``/name`` puts
    it in a section, made if it isn't there yet)."""
    t = _t(request)
    project, parts = _quick_parts(t, body)
    return _run(t.create_task, project, parts, _by(request), body.client or _client(request))


CREATE_KINDS = ("task", "note")


@router.get("/create")
async def create_kinds() -> dict:
    """What Home's New menu can make here (AMY-267, ``amy_common.create``)."""
    return {"kinds": list(CREATE_KINDS)}


@router.post("/create/{kind}", status_code=201)
async def create_from_home(request: Request, kind: str, body: CreateIn) -> dict:
    """A task (its title read like quick add: "Pay rent friday !high") in your own list, or a
    note, made from Home's New menu, with where it opens."""
    t = _t(request)
    if kind == "task":
        project, parts = _quick_parts(t, Quick(text=body.title or "New task"))
        if body.text:
            parts["description"] = body.text
        if body.when:
            parts["due"] = body.when[:10]
        task = _run(t.create_task, project, parts, _by(request), "home")
        return created(
            {"id": task["key"], "title": task["title"], "open": f"/browse/{task['key']}"}
        )
    if kind == "note":
        n = _run(t.create_note, body.title, body.text, None, _by(request), "home")
        return created({"id": n["id"], "title": n["title"], "open": f"/notes/{n['id']}"})
    raise HTTPException(404, f"Tasks can't make a {kind} from Home.")


@router.post("/quick/preview")
async def quick_preview(request: Request, body: Quick) -> dict:
    """What a quick-add line would make, without making it (AMY-96): each part understood
    (``tokens``: the field, the words it came from, what it means) and where it goes."""
    t = _t(request)
    parts = quick.parse(body.text, with_tokens=True)
    tokens = parts.pop("tokens", [])
    project = parts.get("project") or body.project or t.default_project()
    out: dict = {"title": parts["title"], "tokens": tokens, "fields": parts, "project": None}
    try:
        p = t.project(project)
        out["project"] = {"key": p["key"], "name": p["name"], "kind": p["kind"]}
        section = parts.get("section") or body.section
        if section:
            try:
                sid = t.organize.find_section(p, section)
                out["section"] = {"name": t._section_name(sid), "new": False}
            except TrackerError:
                out["section"] = {"name": str(section).replace("_", " "), "new": True}
    except (TrackerError, AccessError):
        out["error"] = f'There\'s no list or project "{project}" you can add to.'
    return out


@router.get("/tasks/titles")
async def task_titles(request: Request, keys: str = Query("", max_length=2000)) -> list[dict]:
    """Titles for task keys (comma-separated), so references can show names; keys hidden on
    lists still work. Unknown or unseen keys are left out."""
    return _run(_t(request).titles, keys.split(","))


@router.get("/tasks/{ref}")
async def get_task(request: Request, ref: str) -> dict:
    t = _t(request)
    task = _run(t.task, ref)
    out = t.detail(task)
    watches = _push(request).watches(target_type="task", target_id=task["id"])
    out["watchers"] = [w["watcher"] for w in watches]
    out["watching"] = _me(request) in out["watchers"]
    out["role"] = _access(request).task_role(task, _actor(request))
    out["shared"] = bool(_access(request).shares("task", task["id"]))
    out["from_form"] = _tpl(request).origins([task["id"]]).get(task["id"])
    out["links"] = await request.app.state.titles.enrich(out["links"])
    return out


@router.get("/tasks/{ref}/history")
async def task_history(request: Request, ref: str) -> dict:
    """The task's story: created, started, each move, done, and time in each status."""
    return _run(timeline.history, _t(request), ref)


@router.get("/projects/{key}/timeline")
async def project_timeline(request: Request, key: str, include_done: bool = True,
                           baseline: str | None = None) -> dict:  # fmt: skip
    """Tasks laid out in time: start and due dates, when work started and finished,
    milestones, what blocks what (AMY-109) and the critical path (AMY-167). ``baseline`` adds a
    saved baseline's dates and what slipped since (AMY-168)."""
    return _run(timeline.timeline, _t(request), key, include_done, baseline)


@router.get("/projects/{key}/flow")
async def project_flow(request: Request, key: str, days: int = 90, type: str | None = None,
                       label: str | None = None, epic: str | None = None,
                       assignee: str | None = None) -> dict:  # fmt: skip
    """Flow stats (AMY-169): cycle and lead time, time per status, weekly throughput, opened
    vs closed per week (``keeping_up``) and a cumulative flow chart, over the last ``days``
    days, optionally for one type, label, epic (everything under it) or assignee ("nobody"
    for unassigned)."""
    return _run(flow.flow, _t(request), key, days, type, label, None, epic, assignee)


class BaselineIn(BaseModel):
    name: str = Field(default="", max_length=80)


@router.get("/projects/{key}/baselines")
async def project_baselines(request: Request, key: str) -> list[dict]:
    return _run(timeline.baselines, _t(request), key)


@router.post("/projects/{key}/baselines")
async def save_baseline(request: Request, key: str, body: BaselineIn) -> dict:
    """Keep every dated task's start and due as they are now (AMY-168)."""
    return _run(timeline.save_baseline, _t(request), key, body.name, _by(request))


@router.delete("/projects/{key}/baselines/{bid}", status_code=204)
async def delete_baseline(request: Request, key: str, bid: str) -> None:
    _run(timeline.delete_baseline, _t(request), key, bid)


@router.patch("/tasks/{ref}")
async def update_task(request: Request, ref: str, body: TaskPatch) -> dict:
    """Change a task's fields. ``project`` moves it (with its subtasks) to another list or
    project: it gets a new key there and the old one keeps finding it (AMY-100)."""
    t = _t(request)
    fields = body.fields(unset=True)
    if body.project:
        fields["project"] = body.project
    out = t.detail(_run(t.update_task, ref, fields, _by(request), _client(request)))
    out["links"] = await request.app.state.titles.enrich(out["links"])
    if "start" in fields or "due" in fields:
        out["would_push"] = _run(timeline.push_dependents, t, out["id"], dry_run=True)["moves"]
    return out


class PushDates(BaseModel):
    dry_run: bool = False


@router.get("/projects/{key}/overview")
async def project_overview(request: Request, key: str) -> dict:
    """A project's home: progress by epic, milestones, activity, status and workload."""
    return _run(_t(request).overview.overview, key)


class StatusUpdate(BaseModel):
    status: str
    body: str = Field(default="", max_length=10_000)


@router.get("/projects/{key}/updates")
async def project_updates(request: Request, key: str) -> list[dict]:
    return _run(_t(request).overview.updates, key)


@router.post("/projects/{key}/updates", status_code=201)
async def post_project_update(request: Request, key: str, body: StatusUpdate) -> dict:
    """Post a status update: on_track, at_risk or off_track, with a note."""
    return _run(_t(request).overview.post_update, key, body.status, body.body, _by(request))


@router.post("/projects/{key}/updates/draft")
async def draft_project_update(request: Request, key: str) -> dict:
    """Amy drafts a status update from the project's overview, for the person to post."""
    o = _run(_t(request).overview.overview, key)
    return await _assist(request, request.app.state.assistant.status_update, o)


@router.get("/portfolio")
async def portfolio(request: Request) -> list[dict]:
    """Every project you can see with its progress, latest status and next milestone."""
    return _run(_t(request).overview.portfolio)


@router.get("/habits")
async def habits(request: Request) -> list[dict]:
    """Your habits: streak, best streak and the last 12 weeks (AMY-103)."""
    return _run(_t(request).habits.all)


@router.post("/tasks/{ref}/skip")
async def skip_habit(request: Request, ref: str) -> dict:
    """Skip today's occurrence of a habit: the streak keeps going."""
    return _run(_t(request).habits.finish, ref, "skipped", _by(request))


@router.post("/tasks/{ref}/miss")
async def miss_habit(request: Request, ref: str) -> dict:
    """Mark today's occurrence of a habit missed: the streak starts over."""
    return _run(_t(request).habits.finish, ref, "missed", _by(request))


@router.post("/tasks/{ref}/push-dependents")
async def push_dependents(request: Request, ref: str, body: PushDates) -> dict:
    """Move the open tasks this one blocks (and theirs) just far enough to start after it
    ends, keeping their length (AMY-167). ``dry_run`` only says what would move."""
    return _run(timeline.push_dependents, _t(request), ref, _by(request), _client(request),
                body.dry_run)  # fmt: skip


@router.post("/tasks/{ref}/move")
async def move_task(request: Request, ref: str, body: Move) -> dict:
    return _run(_t(request).move_task, ref, body.status, body.after, _by(request), _client(request))


@router.post("/tasks/{ref}/reorder")
async def reorder_task(request: Request, ref: str, body: Reorder) -> dict:
    """Place a task in the list order: after a sibling (``after``), before one (``before``),
    first, or ``last``. ``parent`` (a task key, or null for the top level) moves it under another
    task in the same change; leave it out to keep the parent."""
    parent = body.parent if "parent" in body.model_fields_set else ...
    section = body.section if "section" in body.model_fields_set else ...
    return _run(_t(request).reorder_task, ref, body.after, body.last, _by(request),
                _client(request), parent, body.before, section)  # fmt: skip


class Bulk(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=500)
    action: str
    fields: TaskPatch | None = None


@router.post("/tasks/bulk")
async def bulk_tasks(request: Request, body: Bulk) -> dict:
    """One change to many tasks (AMY-100): ``update`` (fields; ``project`` moves them),
    ``move`` (to ``fields.project``), ``complete``, ``reopen``, ``delete`` or ``restore``. Each
    task is checked on its own: ``done``, ``failed`` (with why) and ``before`` (each task's old
    values, to undo)."""
    fields = body.fields.fields(unset=True) if body.fields else {}
    if body.fields and body.fields.project:
        fields["project"] = body.fields.project
    return _run(_t(request).bulk, body.keys, body.action, fields, _by(request), _client(request))


class Batch(BaseModel):
    tasks: list[dict] = Field(min_length=1)
    project: str | None = Field(default=None, max_length=40)
    dry_run: bool = False


@router.post("/tasks/batch")
async def batch_tasks(request: Request, body: Batch) -> JSONResponse:
    """Many new tasks in one call (AMY-250): epics with their stories and subtasks (``ref`` and
    ``parent``), sections and relations. Every problem is reported at once; nothing is saved
    unless all are fine (422 otherwise), and ``dry_run`` only checks. 201 when saved."""
    out = _run(batch.create_many, _t(request), body.tasks, _by(request), _client(request),
               body.dry_run, body.project)  # fmt: skip
    status = 422 if not out["ok"] else 201 if out["saved"] else 200
    return JSONResponse(out, status_code=status)


class Plan(BaseModel):
    day: str | None = None
    evening: bool = False
    after: str | None = Field(default=None, max_length=40)


class FilterIn(BaseModel):
    name: str | None = Field(default=None, max_length=60)
    query: str | None = Field(default=None, max_length=500)
    color: str | None = None
    pinned: bool | None = None
    sort: str | None = Field(default=None, max_length=20)
    group: str | None = Field(default=None, max_length=20)


class ListTemplateIn(BaseModel):
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=500)


@router.put("/tasks/{ref}/plan")
async def plan_task(request: Request, ref: str, body: Plan) -> dict:
    """Your own plan for a task: in Today (``day``), in This evening, or neither (null).
    ``after`` (a task key, "" for the top) puts it at that place in your own order."""
    return _run(_t(request).smart.plan, ref, body.day, body.evening, body.after)


@router.get("/views/{name}")
async def smart_view(request: Request, name: str, who: str = "me", days: int = 28) -> dict:
    """Today, Upcoming, Anytime, Someday or Logbook, across every list and project."""
    return _run(_t(request).smart.view, name, who, days)


@router.get("/find")
async def find(request: Request, q: str = "", sort: str = "", group: str = "") -> dict:
    """Tasks matching a filter (``due < next week & #home``), and how it was understood,
    sorted (``sort``: due, priority, created, updated, title) and grouped (``group``: list,
    due, assignee, priority)."""
    return _run(_t(request).smart.find, q, sort, group)


@router.get("/filters")
async def list_filters(request: Request) -> list[dict]:
    return _run(_t(request).smart.filters)


@router.post("/filters", status_code=201)
async def save_filter(request: Request, body: FilterIn) -> dict:
    return _run(_t(request).smart.save_filter, body.model_dump(exclude_none=True))


@router.patch("/filters/{fid}")
async def update_filter(request: Request, fid: str, body: FilterIn) -> dict:
    return _run(_t(request).smart.update_filter, fid, body.model_dump(exclude_none=True))


@router.delete("/filters/{fid}", status_code=204)
async def delete_filter(request: Request, fid: str) -> Response:
    _run(_t(request).smart.delete_filter, fid)
    return Response(status_code=204)


@router.post("/projects/{ref}/uncheck")
async def uncheck_all(request: Request, ref: str) -> dict:
    """Reopen every finished task in a list, to use it again."""
    return _run(_t(request).smart.uncheck_all, ref, _by(request), _client(request))


@router.post("/projects/{ref}/list-template", status_code=201)
async def save_list_template(request: Request, ref: str, body: ListTemplateIn) -> dict:
    return _run(_t(request).smart.save_list_template, ref, body.name, body.description)


@router.get("/list-templates")
async def list_templates(request: Request) -> list[dict]:
    return _run(_t(request).smart.list_templates)


@router.delete("/list-templates/{tid}", status_code=204)
async def delete_list_template(request: Request, tid: str) -> Response:
    _run(_t(request).smart.delete_list_template, tid)
    return Response(status_code=204)


@router.post("/tasks/{ref}/complete")
async def complete_task(request: Request, ref: str, done: bool = True) -> dict:
    return _run(_t(request).complete, ref, done, _by(request), _client(request))


@router.post("/tasks/{ref}/comments", status_code=201)
async def add_comment(request: Request, ref: str, body: NewComment) -> dict:
    return _run(_t(request).comment, ref, body.body, _by(request), _client(request))


@router.delete("/tasks/{ref}/comments/{cid}", status_code=204)
async def delete_comment(request: Request, ref: str, cid: str) -> Response:
    t = _t(request)
    if not t.db.delete_comment(_run(t.task, ref, "editor")["id"], cid):
        raise HTTPException(404, "No such comment")
    return Response(status_code=204)


class TemplateBody(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    intro: str | None = Field(default=None, max_length=5000)
    defaults: dict | None = None
    questions: list[dict] | None = None
    form: str | None = None
    new_link: bool = False


class FromTemplate(BaseModel):
    answers: dict = Field(default_factory=dict)
    fields: dict = Field(default_factory=dict)


class FormAnswers(BaseModel):
    answers: dict = Field(default_factory=dict)
    name: str = Field(default="", max_length=60)
    website: str = ""


def _tpl(request: Request) -> Templates:
    return request.app.state.templates


@router.get("/projects/{ref}/templates")
async def templates(request: Request, ref: str) -> list[dict]:
    return _run(_tpl(request).for_project, ref)


@router.post("/projects/{ref}/templates", status_code=201)
async def create_template(request: Request, ref: str, body: TemplateBody) -> dict:
    return _run(_tpl(request).create, ref, body.model_dump(exclude_none=True), _by(request))


@router.patch("/templates/{tid}")
async def update_template(request: Request, tid: str, body: TemplateBody) -> dict:
    return _run(_tpl(request).update, tid, body.model_dump(exclude_none=True))


@router.delete("/templates/{tid}", status_code=204)
async def delete_template(request: Request, tid: str) -> Response:
    _run(_tpl(request).delete, tid)
    return Response(status_code=204)


@router.post("/templates/{tid}/tasks", status_code=201)
async def task_from_template(request: Request, tid: str, body: FromTemplate) -> dict:
    """New from template: its defaults, optional answers to its questions, then overrides."""
    return _run(_tpl(request).make_task, tid, body.model_dump(), _by(request), _client(request))


@router.get("/forms")
async def every_form(request: Request) -> list[dict]:
    """Every form you can find: ones you can answer, and every form in projects you see."""
    return _run(_tpl(request).forms)


@router.get("/forms/menu")
async def forms_menu(request: Request) -> dict:
    """The forms you can fill in, for Home's Ask for something card (AMY-224), as search items."""
    items = [
        search_item({"id": f["id"], "title": f["name"], "kind": "form", "open": f["link"],
                     "snippet": f["intro"] or f"Goes to {f['project_name']}"})
        for f in _run(_tpl(request).forms) if f["link"]
    ]  # fmt: skip
    return {"app": "Tasks", "forms": items}


@router.get("/forms/{tid}/requests")
async def form_requests(request: Request, tid: str) -> dict:
    """The tasks a form made, newest first (AMY-179)."""
    return _run(_tpl(request).requests, tid)


@router.get("/forms/{token}")
async def member_form(request: Request, token: str) -> dict:
    """A form, for someone signed in (members-only and public forms)."""
    return _run(_tpl(request).form, token, True)


@router.post("/forms/{token}", status_code=201)
async def answer_member_form(request: Request, token: str, body: FormAnswers) -> dict:
    t = _tpl(request)
    return _run(t.submit, token, body.answers, t.who(), "signed-in")


@public.get("/api/public/forms/{token}")
async def public_form(request: Request, token: str) -> dict:
    """A public form (anyone with the link); members-only forms answer 404 here."""
    try:
        return _tpl(request).form(token, False)
    except TrackerError as exc:
        raise HTTPException(404, str(exc)) from None


@public.post("/api/public/forms/{token}", status_code=201)
async def answer_public_form(request: Request, token: str, body: FormAnswers) -> dict:
    if body.website:
        raise HTTPException(400, "Couldn't send the form.")
    client = request.client.host if request.client else "unknown"
    try:
        return _tpl(request).submit(token, body.answers, None, client, body.name)
    except TrackerError as exc:
        code = 404 if "isn't available" in str(exc) else 429 if "Too many" in str(exc) else 400
        raise HTTPException(code, str(exc)) from None


@public.get("/api/public/forms/{token}/status/{secret}")
async def form_status(request: Request, token: str, secret: str) -> dict:
    """Where a submitted request is now (for the link its submitter got)."""
    try:
        return _tpl(request).status(token, secret)
    except TrackerError as exc:
        raise HTTPException(404, str(exc)) from None


class GitHubToken(BaseModel):
    token: str = Field(min_length=8, max_length=500)


@router.get("/github")
async def github_status(request: Request) -> dict:
    """Whether a GitHub token is set (for GitHub links on tasks)."""
    return request.app.state.github.status()


@router.put("/github")
async def set_github_token(request: Request, body: GitHubToken) -> dict:
    _admin(request)
    try:
        return await request.app.state.github.set_token(body.token)
    except GitHubError as exc:
        raise HTTPException(400, str(exc)) from None


@router.delete("/github")
async def clear_github_token(request: Request) -> dict:
    _admin(request)
    try:
        return request.app.state.github.clear_token()
    except GitHubError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/tasks/{ref}/github")
async def task_github(request: Request, ref: str) -> dict:
    """Pull requests, commits and branches that name the task's key, in the places its
    project lists (cached for 5 minutes)."""
    t = _t(request)
    task = _run(t.task, ref)
    project = t.db.project(task["project_id"])
    gh = request.app.state.github
    sources = project.get("github") or []
    try:
        return await gh.links(task["key"], sources)
    except GitHubError as exc:
        error = str(exc)
        if not gh.status()["token_set"]:
            error += " (No GitHub token is set: an admin can add one in Settings.)"
        return {"sources": sources, "pulls": [], "commits": [], "branches": [], "error": error}


@router.post("/tasks/{ref}/attachments", status_code=201)
async def attach(request: Request, ref: str, file: UploadFile) -> dict:
    """Attach a file (multipart field "file"); the limit is AMY_MAX_UPLOAD_MB (25 MB)."""
    t = _t(request)
    task = _run(t.task, ref, "editor")
    by = _by(request)
    try:
        a = await t.attachments.add(task["id"], file.filename or "file", file.content_type,
                                    file.read, by)  # fmt: skip
    except AttachmentError as exc:
        code = 413 if "limit" in str(exc) else 400
        raise HTTPException(code, str(exc)) from None
    t._changed("task", "changed", task, by, _client(request), types=["task.attached"],
               extra={"attachment": {"id": a["id"], "name": a["name"], "size": a["size"]}})  # fmt: skip
    return a


class JiraSite(BaseModel):
    site: str = Field(max_length=300)
    email: str = Field(max_length=300)
    token: str = Field(max_length=2000)


class JiraPlanItem(BaseModel):
    jira: str = Field(max_length=40)
    key: str = Field(default="", max_length=10)
    name: str = Field(default="", max_length=120)


class JiraImport(BaseModel):
    cloud: JiraSite | None = None
    file: str | None = Field(default=None, max_length=40)
    projects: list[JiraPlanItem] = Field(max_length=100)
    attachments: bool = True
    people: dict[str, str] = Field(default_factory=dict)


def _jira(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except JiraError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/import/jira/projects")
async def jira_projects(request: Request, body: JiraSite) -> dict:
    """The projects on a Jira Cloud site, each with the Tasks key it would get. The token is
    used for this call only."""
    try:
        return await request.app.state.jira.preview_cloud(body.site, body.email, body.token)
    except JiraError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/import/jira/csv")
async def jira_csv(request: Request, file: UploadFile) -> dict:
    """Read a Jira CSV export (multipart field "file"): the projects in it. Import them with
    POST /api/import/jira and the returned "file" within an hour."""
    data = await file.read(MAX_CSV_BYTES + 1)
    return await asyncio.to_thread(_jira, request.app.state.jira.stage_csv, data, _by(request))


@router.post("/import/jira", status_code=202)
async def jira_import(request: Request, body: JiraImport) -> dict:
    """Start importing; follow it with GET /api/import/jira/{id}."""
    if (body.cloud is None) == (body.file is None):
        raise HTTPException(400, 'Give either "cloud" (site, email, token) or a CSV "file".')
    job = _jira(request.app.state.jira.start, _by(request),
                [p.model_dump() for p in body.projects],
                cloud=body.cloud.model_dump() if body.cloud else None, file=body.file,
                attachments=body.attachments, people=body.people)  # fmt: skip
    return job.public()


@router.get("/import/jira/{jid}")
async def jira_job(request: Request, jid: str) -> dict:
    job = request.app.state.jira.job(jid)
    if job is None or (job.by != _by(request) and not _actor(request).admin):
        raise HTTPException(404, "No such import.")
    return job.public()


@router.get("/tasks/{ref}/attachments/{aid}")
async def get_attachment(request: Request, ref: str, aid: str, download: bool = False):
    t = _t(request)
    task = _run(t.task, ref)
    a = t.attachments.get(task["id"], aid)
    if a is None or not t.attachments.file(aid).is_file():
        raise HTTPException(404, "No such attachment")
    media, inline = t.attachments.serve_as(a["mime"])
    return FileResponse(
        t.attachments.file(aid), media_type=media, filename=a["name"],
        content_disposition_type="inline" if inline and not download else "attachment",
        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
                 "Cache-Control": "private, max-age=3600"},
    )  # fmt: skip


@router.delete("/tasks/{ref}/attachments/{aid}", status_code=204)
async def delete_attachment(request: Request, ref: str, aid: str) -> Response:
    t = _t(request)
    task = _run(t.task, ref, "editor")
    if t.attachments.delete(task["id"], aid, _by(request)) is None:
        raise HTTPException(404, "No such attachment")
    t._changed("task", "changed", task, _by(request), _client(request))
    return Response(status_code=204)


@router.delete("/tasks/{ref}", status_code=204)
async def delete_task(request: Request, ref: str, forever: bool = False) -> Response:
    t = _t(request)
    if forever:
        gone = t.db.task(ref, deleted=True)
        if gone is not None:
            _run(_access(request).need, "task", gone, "editor", _actor(request))
        if gone is None or not t.db.purge_task(gone["id"]):
            raise HTTPException(404, "No such task in the trash")
        if t.attachments:
            t.attachments.sweep()
        _access(request).forget_item("task", gone["id"])
    else:
        _run(t.delete_task, ref, _by(request))
    return Response(status_code=204)


@router.post("/tasks/{tid}/restore")
async def restore_task(request: Request, tid: str) -> dict:
    t = _t(request)
    if not _run(t.restore_task, tid, _by(request)):
        raise HTTPException(404, "No such task in the trash")
    return t.db.task(tid)


class Snooze(BaseModel):
    minutes: int | None = Field(default=None, ge=1, le=7 * 24 * 60)
    until: str | None = None


class Relation(BaseModel):
    relation: str
    other: str


class TimeLog(BaseModel):
    minutes: float
    note: str = Field(default="", max_length=500)
    day: str | None = None


@router.post("/tasks/{ref}/snooze")
async def snooze(request: Request, ref: str, body: Snooze) -> dict:
    return _run(_t(request).snooze, ref, body.minutes, body.until, by=_by(request))


@router.post("/tasks/{ref}/relations", status_code=201)
async def add_relation(request: Request, ref: str, body: Relation) -> dict:
    t = _t(request)
    return t.detail(_run(t.link, ref, body.relation, body.other, _by(request), _client(request)))


@router.delete("/tasks/{ref}/relations/{rid}", status_code=204)
async def delete_relation(request: Request, ref: str, rid: str) -> Response:
    t = _t(request)
    task = _run(t.task, ref, "editor")
    if not t.db.delete_relation(task["id"], rid):
        raise HTTPException(404, "No such link")
    t.events.publish(
        {
            "kind": "task",
            "type": "changed",
            "id": task["id"],
            "by": _by(request),
            "client": _client(request),
        }
    )
    return Response(status_code=204)


@router.get("/timer")
async def timer(request: Request) -> dict:
    """The running timer, if any: {running: {task_id, key, title, start} | null, now}."""
    return {"running": _t(request).running_timer(_by(request)), "now": time.time()}


@router.post("/tasks/{ref}/timer")
async def start_timer(request: Request, ref: str) -> dict:
    return _run(_t(request).start_timer, ref, _by(request))


@router.post("/timer/stop")
async def stop_timer(request: Request) -> dict:
    return {"stopped": _t(request).stop_timer(_by(request))}


@router.post("/tasks/{ref}/time", status_code=201)
async def log_time(request: Request, ref: str, body: TimeLog) -> dict:
    return _run(_t(request).log_time, ref, body.minutes, body.note, body.day, _by(request))


@router.delete("/tasks/{ref}/time/{eid}", status_code=204)
async def delete_time(request: Request, ref: str, eid: str) -> Response:
    t = _t(request)
    if not t.db.delete_time(_run(t.task, ref, "editor")["id"], eid):
        raise HTTPException(404, "No such time entry")
    return Response(status_code=204)


@router.get("/time")
async def time_total(
    request: Request, project: str | None = None, sprint: str | None = None
) -> dict:
    t = _t(request)
    p = _run(t.project, project, "viewer") if project else None
    s = _run(t.sprint, sprint) if sprint else None
    if p is None and s is None and not _actor(request).service:
        raise HTTPException(400, "Ask for a project's or a sprint's time.")
    return {"minutes": t.time_totals(project=p, sprint=s)}


@router.get("/sprints/{sid}/report")
async def sprint_report(request: Request, sid: str) -> dict:
    return _run(_t(request).sprint_report, sid)


class SettingsPatch(BaseModel):
    ntfy_url: str | None = Field(default=None, max_length=500)
    ntfy_token: str | None = Field(default=None, max_length=500)
    digest_enabled: bool | None = None
    digest_time: str | None = None
    app_url: str | None = Field(default=None, max_length=500)
    ai_model: str | None = Field(default=None, max_length=200)
    watch_assigned: bool | None = None


def _settings_view(values: dict) -> dict:
    out = {k: v for k, v in values.items() if k not in ("ntfy_token", "digest_sent")}
    out["ntfy_token_set"] = bool(values.get("ntfy_token"))
    return out


@router.get("/settings")
async def get_settings(request: Request) -> dict:
    out = _settings_view(_t(request).settings())
    out["suite_notifications"] = request.app.state.notifier.managed
    if not _actor(request).admin:
        out.pop("ntfy_url", None)
    return out


class NotifyPrefs(BaseModel):
    ntfy_url: str | None = Field(default=None, max_length=500)
    ntfy_token: str | None = Field(default=None, max_length=500)
    digest_enabled: bool | None = None
    digest_time: str | None = None


@router.get("/me/notify")
async def my_notify(request: Request) -> dict:
    """Your own phone notifications: ntfy topic and daily digest (AMY-55)."""
    return request.app.state.notifier.view(_me(request))


@router.put("/me/notify")
async def put_my_notify(request: Request, body: NotifyPrefs) -> dict:
    n = request.app.state.notifier
    return _run(n.save_prefs, _me(request), body.model_dump(exclude_unset=True))


@router.post("/me/notify/test")
async def test_my_notify(request: Request) -> dict:
    try:
        sent = await request.app.state.notifier.push(
            "Tasks",
            "Notifications from Tasks work.",
            tags="white_check_mark",
            to=_me(request),
            own=True,
        )
    except NotifyError as exc:
        raise HTTPException(502, str(exc)) from exc
    if not sent:
        raise HTTPException(400, "Set your ntfy topic address first.")
    return {"sent": True}


@router.put("/settings", dependencies=[Depends(_admin)])
async def put_settings(request: Request, body: SettingsPatch) -> dict:
    return _settings_view(_run(_t(request).set_settings, body.model_dump(exclude_unset=True)))


@router.post("/settings/ntfy/test", dependencies=[Depends(_admin)])
async def test_ntfy(request: Request) -> dict:
    try:
        sent = await request.app.state.notifier.push(
            "Tasks", "Notifications from Tasks work.", tags="white_check_mark", own=True
        )
    except NotifyError as exc:
        raise HTTPException(502, str(exc)) from exc
    if not sent:
        raise HTTPException(400, "Set the ntfy topic address first.")
    return {"sent": True}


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
    """Installed models, the one picked here (``selected``, None = the suite default) and
    ``suite_default``: the suite's writing model, chosen once in the AI Platform (AMY-269)."""
    out = await request.app.state.ai.choices("writing", _t(request).settings().get("ai_model"))
    if not out["configured"]:
        return {"configured": False, "models": [], "selected": None}
    keep = ("configured", "models", "selected", "suite_default")
    return {k: out[k] for k in keep} | ({"error": out["error"]} if out["error"] else {})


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


class AiTriage(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=40)


@router.post("/ai/triage")
async def ai_triage(request: Request, body: AiTriage) -> dict:
    """Amy reads Inbox tasks and suggests a list or project (and section) for each, from the
    person's own (AMY-93). Nothing moves; the person picks."""
    t = _t(request)
    tasks = [_run(t.task, k) for k in body.keys]
    inbox = t.default_project().upper()
    places = [{"key": p["key"], "name": p["name"],
               "sections": [s["name"] for s in t.organize.sections(p["id"], archived=False)]}
              for p in t.organize.ordered(t.projects()) if p["key"].upper() != inbox]  # fmt: skip
    return {"suggestions": await _assist(request, request.app.state.assistant.triage, tasks,
                                         places)}  # fmt: skip


class Capture(BaseModel):
    title: str = Field(default="", max_length=500)
    text: str = Field(default="", max_length=5000)
    url: str = Field(default="", max_length=2000)


@router.post("/capture", status_code=201)
async def capture(request: Request, body: Capture) -> dict:
    """Something shared from a phone, a bookmarklet or another app lands in your Inbox
    (AMY-107): the title (or the text's first line), the rest as notes, the address as a link."""
    t = _t(request)
    text = body.text.strip()
    url = body.url.strip()
    if not url and re.fullmatch(r"https?://\S+", text):
        url, text = text, ""
    title = body.title.strip() or (text.splitlines()[0] if text else "") or url
    if not title:
        raise HTTPException(400, "Nothing to add: share some text or a link.")
    rest = text if body.title.strip() else "\n".join(text.splitlines()[1:])
    fields: dict = {"title": title[:300], "description": rest.strip()[:50_000]}
    if url.lower().startswith(("http://", "https://")):
        fields["links"] = [url]
    return _run(t.create_task, t.default_project(), fields, _by(request), "capture")


class BrainDump(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


@router.post("/ai/brain-dump")
async def ai_brain_dump(request: Request, body: BrainDump) -> dict:
    """Suggested tasks from a ramble, for the person to review before adding (AMY-107)."""
    places = [p["key"] for p in _t(request).projects()]
    found = await _assist(request, request.app.state.assistant.brain_dump, body.text,
                          dt.date.today(), places)  # fmt: skip
    return {"tasks": found}


@router.post("/transcribe")
async def transcribe(request: Request, file: UploadFile = File(...)) -> dict:
    """Speech to text through the AI Platform, for dictating tasks and brain dumps."""
    s = request.app.state.settings
    if not s.ai_url:
        raise HTTPException(400, "Dictation needs the AI Platform; install it from the hub.")
    audio = await file.read((25 << 20) + 1)
    if len(audio) > 25 << 20:
        raise HTTPException(413, "That recording is too long (25 MB at most).")
    files = {"file": (file.filename or "speech.webm", audio, file.content_type or "audio/webm")}
    try:
        resp = await request.app.state.http.post(
            f"{s.ai_url.rstrip('/')}/v1/audio/transcriptions", files=files,
            data={"model": "auto"}, headers={"Authorization": f"Bearer {s.ai_key or ''}"},
            timeout=120)  # fmt: skip
    except httpx.HTTPError as exc:
        raise HTTPException(
            502, f"Couldn't reach the AI Platform: {exc.__class__.__name__}"
        ) from exc
    if resp.status_code >= 400:
        raise HTTPException(502, f"The AI Platform couldn't transcribe it: {resp.text[:200]}")
    return {"text": (resp.json().get("text") or "").strip()}


@router.post("/ai/note-tasks")
async def ai_note_tasks(request: Request, body: AiNote) -> dict:
    note = _run(_t(request).note, body.note)
    return {
        "tasks": await _assist(
            request, request.app.state.assistant.note_tasks, note, dt.date.today()
        )
    }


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
                     q: str = Query("", max_length=200), trash: bool = False,
                     sort: str | None = None, dir: str | None = None) -> list[dict]:  # fmt: skip
    """Notes, pinned and newest first; with ``sort`` (updated, name, updated_by) and ``dir``
    (asc, desc) in Home's order, pinned notes still on top (AMY-212)."""
    t = _t(request)
    pid = (
        None
        if project is None
        else ("" if project == "none" else _run(t.project, project, "viewer")["id"])
    )
    found = t.db.notes(pid, q, trash, limit=5000 if sort else 500, visible=t.visible())
    try:
        return pinned_first(sort_rows(found, sort, dir))
    except FileError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/notes", status_code=201)
async def create_note(request: Request, body: NewNote) -> dict:
    return _run(
        _t(request).create_note, body.title, body.body, body.project, _by(request), _client(request)
    )


def _note(request: Request, nid: str, need: str = "viewer", deleted: bool = False) -> dict:
    n = _t(request).db.note(nid, deleted=deleted)
    if n is None:
        raise HTTPException(404, "No such note")
    try:
        _access(request).need("note", n, need, _actor(request))
    except AccessError as exc:
        raise HTTPException(exc.status, "No such note" if exc.status == 404 else str(exc)) from exc
    return n


@router.get("/notes/{nid}")
async def get_note(request: Request, nid: str) -> dict:
    n = _note(request, nid)
    access = _access(request)
    return {
        **n,
        "role": access.note_role(n, _actor(request)),
        "shared": bool(access.shares("note", n["id"])),
    }


@router.patch("/notes/{nid}")
async def update_note(request: Request, nid: str, body: NotePatch) -> dict:
    t = _t(request)
    _note(request, nid, "editor")
    return _run(
        t.update_note, nid, body.model_dump(exclude_unset=True), _by(request), _client(request)
    )


@router.delete("/notes/{nid}", status_code=204)
async def delete_note(request: Request, nid: str, forever: bool = False) -> Response:
    t = _t(request)
    if forever:
        _note(request, nid, "editor", deleted=True)
        if not t.db.purge_note(nid):
            raise HTTPException(404, "No such note in the trash")
        _access(request).forget_item("note", nid)
    else:
        _note(request, nid, "editor")
        _run(t.delete_note, nid, _by(request))
    return Response(status_code=204)


@router.post("/notes/{nid}/restore")
async def restore_note(request: Request, nid: str) -> dict:
    t = _t(request)
    _note(request, nid, "editor", deleted=True)
    if not t.db.set_deleted("notes", nid, False):
        raise HTTPException(404, "No such note in the trash")
    t.events.publish({"kind": "note", "type": "created", "id": nid, "by": _by(request)})
    return t.db.note(nid)


@router.get("/notes/{nid}/revisions")
async def note_revisions(request: Request, nid: str) -> list[dict]:
    _note(request, nid)
    return _t(request).db.note_revisions(nid)


@router.post("/notes/{nid}/revisions/{rid}/restore")
async def restore_note_revision(request: Request, nid: str, rid: str) -> dict:
    t = _t(request)
    _note(request, nid, "editor")
    rev = t.db.note_revision(nid, rid)
    if rev is None:
        raise HTTPException(404, "No such revision")
    return _run(t.update_note, nid, {"title": rev["title"], "body": rev["body"]}, "you",
                new_revision=True)  # fmt: skip


@router.get("/search")
async def search(request: Request, q: str = Query(..., min_length=1, max_length=200)) -> dict:
    t = _t(request)
    return {"tasks": t.list_tasks(query=q, limit=30),
            "notes": t.db.notes(None, q, limit=20, visible=t.visible())}  # fmt: skip


@router.get("/trash")
async def trash(request: Request) -> dict:
    t, access, actor = _t(request), _access(request), _actor(request)
    tasks = [x for x in t.db.trashed_tasks() if actor.service or
             access.task_role(x, actor) in ("editor", "owner")]  # fmt: skip
    return {"tasks": tasks, "notes": t.db.notes(None, "", trash=True, visible=t.visible())}


@router.get("/events")
async def events(request: Request) -> StreamingResponse:
    """Server-sent events: {kind: task|note|project|sprint, type, id, project, by, client}."""
    hub = _t(request).events
    access, actor = _access(request), _actor(request)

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
                if event.get("kind") == "share" or access.can_see_event(event, actor):
                    yield f"data: {json.dumps(event)}\n\n"
        finally:
            hub.unsubscribe(ALL, q)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})  # fmt: skip


def _push(request: Request) -> Push:
    return request.app.state.push


def _target(t: Tracker, ref: str) -> tuple[str, dict]:
    """A watch or webhook target you can see: a task key (WEB-12) or a project key (WEB)."""
    ref = (ref or "").strip()
    for kind, find in (("task", t.task), ("project", lambda r: t.project(r, "viewer"))):
        try:
            return kind, find(ref)
        except (TrackerError, AccessError):
            continue
    raise HTTPException(404, f'No task or project "{ref}"')


def _watcher(request: Request, asked: str | None) -> str:
    """Whose watches or notifications: people get only their own; the API key anyone's."""
    if not _actor(request).service or not asked or asked.strip() == "me":
        return _me(request)
    return asked.strip()


def _keep(request: Request):
    access, actor = _access(request), _actor(request)
    return None if actor.service else (lambda e: access.can_see_event(e, actor))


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
                                   types=_types(types), limit=limit, keep=_keep(request))  # fmt: skip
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
    keep = _keep(request)
    notifications = _watcher(request, notifications) if notifications else None

    def wanted(e: dict) -> bool:
        if e.get("kind") == "notification":
            return bool(notifications) and e.get("watcher") == notifications
        if keep and not keep(e):
            return False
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
        q = hub.subscribe("stream")
        sent = 0
        try:
            yield "retry: 3000\n\n"
            if start is not None:
                cursor = start
                while True:
                    page = push.events(after=cursor, project_id=pid, task_id=tid, types=patterns,
                                       limit=500, keep=keep)  # fmt: skip
                    for e in page:
                        yield frame(e)
                        sent = max(sent, e["id"])
                    if len(page) < 500:
                        break
                    cursor = page[-1]["id"]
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
    if not _actor(request).service:
        watcher = _me(request)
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
        return _push(request).watch(_watcher(request, body.watcher), ttype, item["id"], body.events)
    except PushError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/watches", status_code=204)
async def remove_watch(request: Request, target: str, watcher: str = "me") -> Response:
    ttype, item = _target(_t(request), target)
    if not _push(request).unwatch(_watcher(request, watcher), ttype, item["id"]):
        raise HTTPException(404, "Not watching that")
    return Response(status_code=204)


@router.get("/notifications")
async def notifications(request: Request, watcher: str = "me", unread: bool = False,
                        limit: int = Query(50, le=200)) -> dict:  # fmt: skip
    p = _push(request)
    watcher = _watcher(request, watcher)
    return {"notifications": p.notifications(watcher, unread, limit), "unread": p.unread(watcher)}


class ReadIn(BaseModel):
    watcher: str = "me"
    ids: list[int] | None = None


@router.post("/notifications/read")
async def read_notifications(request: Request, body: ReadIn) -> dict:
    p = _push(request)
    watcher = _watcher(request, body.watcher)
    p.mark_read(watcher, body.ids)
    return {"unread": p.unread(watcher)}


class WebhookIn(BaseModel):
    name: str = Field(default="", max_length=80)
    url: str = Field(max_length=2000)
    events: list[str] | None = None
    project: str | None = None
    task: str | None = None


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


@router.get("/webhooks", dependencies=[Depends(_admin)])
async def list_webhooks(request: Request) -> list[dict]:
    return _push(request).webhooks()


@router.post("/webhooks", status_code=201, dependencies=[Depends(_admin)])
async def create_webhook(request: Request, body: WebhookIn) -> dict:
    """Returns the secret once; it signs every delivery (X-Amy-Signature)."""
    scope = _hook_scope(_t(request), body)
    try:
        return _push(request).create_webhook(body.name, body.url, body.events, **scope)
    except PushError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/webhooks/{hid}", dependencies=[Depends(_admin)])
async def get_webhook(request: Request, hid: str, reveal: bool = False) -> dict:
    hook = _push(request).webhook(hid, reveal)
    if hook is None:
        raise HTTPException(404, "No such webhook")
    return {**hook, "deliveries": _push(request).deliveries(hid)}


@router.patch("/webhooks/{hid}", dependencies=[Depends(_admin)])
async def update_webhook(request: Request, hid: str, body: WebhookPatch) -> dict:
    fields = body.model_dump(exclude_unset=True, exclude={"project", "task"})
    fields |= _hook_scope(_t(request), body)
    try:
        return _push(request).update_webhook(hid, fields)
    except KeyError:
        raise HTTPException(404, "No such webhook") from None
    except PushError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/webhooks/{hid}", status_code=204, dependencies=[Depends(_admin)])
async def delete_webhook(request: Request, hid: str) -> Response:
    if not _push(request).delete_webhook(hid):
        raise HTTPException(404, "No such webhook")
    return Response(status_code=204)


@router.post("/webhooks/{hid}/test", dependencies=[Depends(_admin)])
async def test_webhook(request: Request, hid: str) -> dict:
    """Send a ping now and report how it went."""
    push = _push(request)
    try:
        d = push.ping(hid)
    except KeyError:
        raise HTTPException(404, "No such webhook") from None
    await push.deliver_due(request.app.state.http)
    return push.db.one("SELECT * FROM deliveries WHERE id = ?", (d["id"],))


@router.post("/deliveries/{did}/redeliver", dependencies=[Depends(_admin)])
async def redeliver(request: Request, did: str) -> dict:
    try:
        return _push(request).redeliver(did)
    except KeyError:
        raise HTTPException(404, "No such delivery") from None


@mcp.post("/mcp")
async def mcp_post(request: Request) -> Response:
    return await request.app.state.mcp.handle(request)


@public.get("/mcp")
async def mcp_get() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})


class ProgressSwitch(BaseModel):
    enabled: bool


@router.get("/me/progress")
async def my_progress(request: Request, days: int = 30) -> dict:
    """Your progress stats (AMY-112): only ever yours, and only once you've turned them on."""
    return stats.progress(_t(request), days)


@router.put("/me/progress")
async def switch_progress(request: Request, body: ProgressSwitch) -> dict:
    stats.set_enabled(_t(request), body.enabled)
    return stats.progress(_t(request))


def _planner(request: Request) -> Planner:
    return _t(request).planner


def _review(request: Request) -> Review:
    return _t(request).review


async def _arun(coro):
    try:
        return await coro
    except AccessError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except TrackerError as exc:
        status = 404 if str(exc).startswith("No ") else 400
        raise HTTPException(status, str(exc)) from exc


class BlockIn(BaseModel):
    day: str | None = Field(default=None, max_length=20)
    start: str | int | None = None
    minutes: int | None = Field(default=None, ge=1, le=24 * 60)
    task: str | None = Field(default=None, max_length=60)
    title: str | None = Field(default=None, max_length=300)


class PlanAccept(BaseModel):
    day: str | None = Field(default=None, max_length=20)
    blocks: list[BlockIn] = Field(default_factory=list, max_length=40)


class PlannerPrefs(BaseModel):
    work_start: str | int | None = None
    work_end: str | int | None = None
    estimate_hours: bool | None = None


class CalendarIn(BaseModel):
    url: str | None = Field(default=None, max_length=2000)
    name: str | None = Field(default=None, max_length=80)
    color: str | None = Field(default=None, max_length=20)


@router.get("/planner")
async def planner_day(request: Request, day: str | None = None) -> dict:
    """A day's time blocks, calendar events, and (for today) the tasks not yet on the plan."""
    return await _arun(_planner(request).day(day))


@router.get("/planner/blocks")
async def planner_blocks(request: Request, first: str, last: str | None = None) -> list[dict]:
    return _run(_planner(request).blocks, first, last)


@router.post("/planner/blocks", status_code=201)
async def add_block(request: Request, body: BlockIn) -> dict:
    return _run(_planner(request).add_block, body.model_dump(exclude_none=True))


@router.patch("/planner/blocks/{bid}")
async def update_block(request: Request, bid: str, body: BlockIn) -> dict:
    return _run(_planner(request).update_block, bid, body.model_dump(exclude_none=True))


@router.delete("/planner/blocks/{bid}", status_code=204)
async def delete_block(request: Request, bid: str) -> Response:
    _run(_planner(request).delete_block, bid)
    return Response(status_code=204)


@router.post("/planner/suggest")
async def suggest_plan(request: Request, day: str | None = None) -> dict:
    """Today's tasks fitted into the free time of the day. Nothing is saved until accepted."""
    return await _arun(_planner(request).suggest(day))


@router.post("/planner/accept", status_code=201)
async def accept_plan(request: Request, body: PlanAccept) -> list[dict]:
    blocks = [b.model_dump(exclude_none=True) for b in body.blocks]
    return _run(_planner(request).accept, body.day, blocks)


@router.get("/me/planner")
async def planner_prefs(request: Request) -> dict:
    p = _planner(request)
    return p.prefs_view(p.prefs())


@router.put("/me/planner")
async def save_planner_prefs(request: Request, body: PlannerPrefs) -> dict:
    return _run(_planner(request).save_prefs, body.model_dump(exclude_none=True))


@router.get("/me/calendars")
async def my_calendars(request: Request) -> list[dict]:
    p = _planner(request)
    return [p._source_view(s) for s in p.ics.mine(_t(request).me())]


@router.post("/me/calendars", status_code=201)
async def add_calendar(request: Request, body: CalendarIn) -> dict:
    """Subscribe to a read-only calendar by its ICS address (fetched with network guards)."""
    return await _arun(_planner(request).add_calendar(body.model_dump(exclude_none=True)))


@router.get("/me/calendar-app")
async def calendar_app(request: Request) -> dict:
    """Whether the Calendar app feeds the day planner (then subscriptions live there)."""
    return _planner(request).calendar_app()


@router.post("/me/calendars/move")
async def move_calendars(request: Request) -> dict:
    """Move my calendar subscriptions into the Calendar app (AMY-216)."""
    return await _arun(_planner(request).move_calendars())


@router.post("/me/calendars/{cid}/move-back")
async def move_calendar_back(request: Request, cid: str) -> dict:
    return await _arun(_planner(request).move_back(cid))


@router.patch("/me/calendars/{cid}")
async def update_calendar(request: Request, cid: str, body: CalendarIn) -> dict:
    return _run(_planner(request).update_calendar, cid, body.model_dump(exclude_none=True))


@router.post("/me/calendars/{cid}/refresh")
async def refresh_calendar(request: Request, cid: str) -> dict:
    return await _arun(_planner(request).refresh_calendar(cid))


@router.delete("/me/calendars/{cid}", status_code=204)
async def delete_calendar(request: Request, cid: str) -> Response:
    _run(_planner(request).delete_calendar, cid)
    return Response(status_code=204)


@router.get("/me/calendar-items")
async def calendar_items(request: Request, start: str, end: str, show: str = "assigned") -> dict:
    """Your Tasks for a calendar, live: dated tasks with their progress and your time blocks.
    The Calendar app reads this for each person (with Tasks' key and ``X-Amy-As``)."""
    return _run(_planner(request).calendar_items, start, end, show.split(","))


@router.get("/me/calendar-feed")
async def calendar_feed(request: Request) -> dict:
    return _planner(request).feed()


@router.post("/me/calendar-feed")
async def new_calendar_feed(request: Request) -> dict:
    """Turn on your calendar feed with a new private address; the old one stops working."""
    return _planner(request).new_feed()


@router.delete("/me/calendar-feed", status_code=204)
async def stop_calendar_feed(request: Request) -> Response:
    _planner(request).stop_feed()
    return Response(status_code=204)


@public.get("/api/public/calendar/{token}")
async def public_calendar_feed(request: Request, token: str) -> Response:
    """Someone's calendar feed (ICS): their dated tasks and time blocks, by private address."""
    planner = _planner(request)
    username = planner.feed_owner(token)
    if username is None:
        raise HTTPException(404, "No such calendar.")
    access = request.app.state.access
    actor = SERVICE
    if access.owner() and username.lower() != access.owner().lower():
        actor = access.id.user(username) or None
        if actor is None:
            raise HTTPException(404, "No such calendar.")
    previous = use(actor)
    try:
        body = planner.feed_ics(username)
    finally:
        previous.var.reset(previous)
    return Response(body, media_type="text/calendar; charset=utf-8",
                    headers={"Cache-Control": "private, max-age=300"})  # fmt: skip


class ReviewStep(BaseModel):
    done: bool = True


class ReviewPrefs(BaseModel):
    day: int | str | None = None
    time: str | None = Field(default=None, max_length=5)
    remind: bool | None = None


@router.get("/review")
async def weekly_review(request: Request) -> dict:
    """This week's review: its steps (with the tasks to decide about) and the report."""
    return _run(_review(request).current)


@router.put("/review/steps/{step}")
async def review_step(request: Request, step: str, body: ReviewStep) -> dict:
    return _run(_review(request).mark, step, body.done)


@router.post("/review/finish")
async def finish_review(request: Request, body: ReviewStep) -> dict:
    return _run(_review(request).finish, body.done)


@router.put("/me/review")
async def save_review_prefs(request: Request, body: ReviewPrefs) -> dict:
    return _run(_review(request).save_prefs, body.model_dump(exclude_none=True))


@router.get("/review/summary")
async def review_summary(request: Request) -> dict:
    """One line about your week (only when progress stats are on), and whether a review is due."""
    r = _review(request)
    return {"line": r.summary_line(), "due": r.is_due(), "week": week_of(dt.date.today())}


@router.post("/ai/week-summary")
async def ai_week_summary(request: Request) -> dict:
    review = _run(_review(request).current)
    return {"summary": await _assist(request, request.app.state.assistant.week_summary, review)}


class AutomationIn(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    trigger: dict | None = None
    conditions: dict | None = None
    actions: list[dict] | None = Field(default=None, max_length=5)


def _rules(request: Request):
    return _t(request).automations


@router.get("/automation-presets")
async def automation_presets(request: Request, project: str | None = None) -> list[dict]:
    """Rules to start from (AMY-165); with a project, only those that fit it."""
    return _run(_rules(request).presets, project)


@router.post("/automations/{aid}/run")
async def run_automation_now(request: Request, aid: str, dry_run: bool = False) -> dict:
    """Run a rule on the tasks that already match it; dry_run only counts them."""
    return _run(_rules(request).run_now, aid, dry_run)


@router.get("/projects/{key}/automations")
async def list_automations(request: Request, key: str) -> list[dict]:
    """The project's automations (AMY-111)."""
    return _run(_rules(request).for_project, key)


@router.post("/projects/{key}/automations", status_code=201)
async def create_automation(request: Request, key: str, body: AutomationIn) -> dict:
    """Owners and admins: {trigger: {on, status?, from_form?}, conditions?, actions: [{do, value}]}."""
    return _run(_rules(request).create, key, body.model_dump(exclude_none=True), _by(request))


@router.patch("/automations/{aid}")
async def update_automation(request: Request, aid: str, body: AutomationIn) -> dict:
    return _run(_rules(request).update, aid, body.model_dump(exclude_none=True))


@router.delete("/automations/{aid}", status_code=204)
async def delete_automation(request: Request, aid: str) -> Response:
    _run(_rules(request).delete, aid)
    return Response(status_code=204)


@router.get("/automations/{aid}/runs")
async def automation_runs(request: Request, aid: str, limit: int = 50) -> list[dict]:
    """What the automation did, newest first."""
    return _run(_rules(request).runs, aid, limit)
