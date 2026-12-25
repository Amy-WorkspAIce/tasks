"""The shared files API for Home (ADR-0017): notes are files, projects are folders."""

from amy_common.files import FileError

from app.access import AccessError
from app.service import Tracker, TrackerError


class TasksFiles:
    app = "Tasks"

    def __init__(self, tracker: Tracker):
        self.t = tracker

    def _projects(self) -> dict:
        return {p["id"]: p for p in self.t.projects()}

    def _item(self, n: dict, projects: dict) -> dict:
        p = projects.get(n.get("project_id") or "")
        return {"id": n["id"], "name": n["title"] or "Untitled", "kind": "note",
                "folder": n.get("project_id"), "path": p["name"] if p else "",
                "updated_at": n.get("updated_at"), "updated_by": n.get("updated_by"),
                "open": f"/notes/{n['id']}"}  # fmt: skip

    def _run(self, fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except TrackerError as exc:
            raise FileError(str(exc), 404 if str(exc).startswith("No note") else 400) from exc
        except AccessError as exc:
            raise FileError(str(exc), exc.status) from exc

    def _note(self, item_id: str) -> dict:
        n = self.t.db.note(item_id)
        if n is None or (self.t.access is not None and self.t.access.note_role(n) is None):
            raise FileError("No such note.", 404)
        return n

    def items(self, folder: str | None, q: str, recent: bool, limit: int) -> list[dict]:
        if folder:
            folder = self._run(self.t.project, folder)["id"]
        rows = self.t.db.notes(folder, q, limit=limit, visible=self.t.visible())
        if recent:
            rows = sorted(rows, key=lambda n: -(n.get("updated_at") or 0))
        projects = self._projects()
        return [self._item(n, projects) for n in rows]

    def folders(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"], "parent": None, "path": ""}
                for p in self._projects().values()]  # fmt: skip

    def rename(self, item_id: str, name: str) -> dict:
        n = self._note(item_id)
        n = self._run(self.t.update_note, n["id"], {"title": name}, by=self.t.me())
        return self._item(n, self._projects())

    def move(self, item_id: str, folder: str | None) -> dict:
        n = self._note(item_id)
        n = self._run(self.t.update_note, n["id"], {"project": folder}, by=self.t.me())
        return self._item(n, self._projects())

    def text(self, item_id: str) -> dict:
        n = self._note(item_id)
        return self._item(n, self._projects()) | {"text": n.get("body") or ""}

    def delete(self, item_id: str) -> None:
        n = self._note(item_id)
        self._run(self.t.delete_note, n["id"], by=self.t.me())


def pinned_first(notes: list[dict]) -> list[dict]:
    """Pinned notes on top, each group keeping its order (the notes list's own rule)."""
    return [n for n in notes if n.get("pinned")] + [n for n in notes if not n.get("pinned")]
