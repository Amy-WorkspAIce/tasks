"""Home's one search box (AMY-212): tasks and notes in the shared search shape
(``amy_common.search``), as the person asking may see them."""

from amy_common.search import search_item

from app.service import Tracker


def finder(t: Tracker):
    """``find(q, limit)`` for ``search_router``: matching tasks first, then notes, sharing the
    limit so neither crowds the other out."""

    def find(q: str, limit: int) -> list[dict]:
        tasks = [_task(x) for x in t.list_tasks(query=q, include_done=True, limit=limit)]
        notes = [_note(n) for n in t.db.notes(None, q, limit=limit, visible=t.visible())]
        half = max(1, limit // 2)
        shown_notes = notes[: max(half, limit - len(tasks))]
        return (tasks[: limit - len(shown_notes)] + shown_notes)[:limit]

    return find


def _task(x: dict) -> dict:
    due = f"Due {x['due']}" if x.get("due") else ""
    snippet = " · ".join(s for s in (x["key"], x.get("status"), due) if s)
    return search_item({"id": x["key"], "title": x.get("title"), "kind": "task",
                        "when": x.get("due"), "snippet": snippet,
                        "open": f"/browse/{x['key']}"})  # fmt: skip


def _note(n: dict) -> dict:
    return search_item({"id": n["id"], "title": n.get("title") or "Untitled", "kind": "note",
                        "snippet": (n.get("preview") or "").strip(),
                        "open": f"/notes/{n['id']}"})  # fmt: skip
