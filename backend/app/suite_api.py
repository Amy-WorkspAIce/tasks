"""Tasks' part of Home's Activity and Trash (AMY-271, AMY-275, ``amy_common.activity`` and
``amy_common.trash``).

Activity is the event log's changes made by the signed-in person. Tasks keeps no undo per
change; a deletion is undone by bringing the task or note back from the trash, so those
entries offer Undo while the thing is still there. The trash is Tasks' own (tasks and notes),
with the same 30 days as every app.
"""

import json

from amy_common.activity import LIST_MAX, activity_entry
from amy_common.trash import ITEM_ID, trash_item
from fastapi import APIRouter, Depends, HTTPException, Request

from app import routes
from app.push import describe
from app.security import require_api_key

router = APIRouter(prefix="/api/suite", dependencies=[Depends(require_api_key)])


def _in_trash(request: Request, kind: str, item_id: str) -> dict | None:
    t = routes._t(request)
    if kind == "task":
        found = t.db.task(item_id, deleted=True)
    else:
        found = t.db.note(item_id, deleted=True)
    return found if found and found.get("deleted_at") else None


def _entry(request: Request, e: dict) -> dict:
    title, message = describe(e)
    task, note = e.get("task") or {}, e.get("note") or {}
    gone = "task.deleted" in (e.get("types") or [])
    gone_note = e.get("kind") == "note" and e.get("type", "").endswith("deleted")
    undo_kind = ""
    if gone and task.get("id"):
        undo_kind = "task"
    elif gone_note and note.get("id"):
        undo_kind = "note"
    undo_id = (task if undo_kind == "task" else note).get("id", "")
    can_undo = bool(undo_kind and _in_trash(request, undo_kind, undo_id))
    return activity_entry({
        "id": str(e.get("id")), "what": f"{title}: {message}", "kind": e.get("kind") or "task",
        "by": e.get("by"), "at": e.get("at_epoch") or 0,
        "open": f"/?task={task['key']}" if task.get("key") and not gone else "",
        "ripple": e.get("ripple"), "started_in": e.get("started_in"), "mirrors": False,
        "can_undo": can_undo, "undone": bool(undo_kind) and not can_undo,
    })  # fmt: skip


@router.get("/activity")
async def activity(request: Request, limit: int = 100) -> dict:
    """Your own recent changes in Tasks, newest first."""
    limit = max(1, min(limit, LIST_MAX))
    push = routes._push(request)
    me = routes._by(request)
    rows = push.db.rows(
        "SELECT id, at, payload FROM event_log WHERE by = ? ORDER BY id DESC LIMIT ?",
        (me, limit),
    )
    keep = routes._keep(request)
    out = []
    for r in rows:
        e = json.loads(r["payload"]) | {"id": r["id"], "at_epoch": r["at"]}
        if keep is None or keep(e):
            out.append(_entry(request, e))
    return {"app": "tasks", "entries": out}


def _event(request: Request, activity_id: str) -> dict:
    if not activity_id.isdigit():
        raise HTTPException(404, "No such change.")
    row = routes._push(request).db.one(
        "SELECT payload, by FROM event_log WHERE id = ?", (int(activity_id),)
    )
    if row is None or row["by"] != routes._by(request):
        raise HTTPException(404, "No such change.")
    return json.loads(row["payload"])


@router.post("/activity/{activity_id}/undo")
async def undo(request: Request, activity_id: str) -> dict:
    """Undo a deletion by bringing the task or note back; other changes can't be undone."""
    e = _event(request, activity_id)
    task, note = e.get("task") or {}, e.get("note") or {}
    if "task.deleted" in (e.get("types") or []) and task.get("id"):
        kind, item_id = "task", task["id"]
    elif e.get("kind") == "note" and e.get("type", "").endswith("deleted") and note.get("id"):
        kind, item_id = "note", note["id"]
    else:
        raise HTTPException(409, "That change can't be undone here. Change it back in Tasks.")
    if _in_trash(request, kind, item_id) is None:
        raise HTTPException(409, "That change was already undone.")
    await _restore(request, f"{kind}:{item_id}")
    return {"undone": True}


@router.get("/trash")
async def trash(request: Request) -> dict:
    """Tasks and notes you may restore, newest first."""
    got = await routes.trash(request)
    days = request.app.state.settings.trash_days
    items = [trash_item({"id": f"task:{x['id']}", "title": f"{x['key']} {x['title']}",
                         "kind": "task", "deleted_at": x["deleted_at"],
                         "deleted_by": x.get("updated_by")}, days)
             for x in got["tasks"]]  # fmt: skip
    items += [trash_item({"id": f"note:{n['id']}", "title": n.get("title") or "Untitled note",
                          "kind": "note", "deleted_at": n["deleted_at"],
                          "deleted_by": n.get("updated_by")}, days)
              for n in got["notes"]]  # fmt: skip
    items.sort(key=lambda i: -i["deleted_at"])
    return {"app": "tasks", "keep_days": days, "items": items}


def _split(item_id: str) -> tuple[str, str]:
    kind, _, rid = item_id.partition(":")
    if not ITEM_ID.match(item_id) or kind not in ("task", "note") or not rid:
        raise HTTPException(404, "Not in the trash.")
    return kind, rid


async def _restore(request: Request, item_id: str) -> str:
    kind, rid = _split(item_id)
    if kind == "task":
        back = await routes.restore_task(request, rid)
        return f"/?task={back['key']}" if back and back.get("key") else ""
    await routes.restore_note(request, rid)
    return f"/notes/{rid}"


@router.post("/trash/{item_id}/restore")
async def restore(request: Request, item_id: str) -> dict:
    """Put it back where it was."""
    return {"restored": True, "open": await _restore(request, item_id)}


@router.delete("/trash/{item_id}")
async def forget(request: Request, item_id: str) -> dict:
    """Delete it for good, before the trash period ends."""
    kind, rid = _split(item_id)
    if kind == "task":
        await routes.delete_task(request, rid, forever=True)
    else:
        await routes.delete_note(request, rid, forever=True)
    return {"deleted": True}
