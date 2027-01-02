"""The shared files API for Home (ADR-0017): notes are files, projects are folders, and files
attached to tasks are listed with them, marked with the task they belong to (AMY-273)."""

from amy_common.files import FileError

from app.access import AccessError
from app.service import Tracker, TrackerError

ATTACHED = "att-"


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
        projects = self._projects()
        items = [self._item(n, projects) for n in rows] + self._attached(folder, q, limit)
        if recent or len(items) > limit:
            items = sorted(items, key=lambda i: -(i.get("updated_at") or 0))
        return items[:limit]

    def _attached(self, folder: str | None, q: str, limit: int) -> list[dict]:
        """Files attached to tasks the person can see (newest first), as file items."""
        if self.t.attachments is None:
            return []
        where, params = ["t.deleted_at IS NULL"], []
        vis = self.t.visible()
        if vis is not None:
            pids, tids = list(vis.projects), list(vis.tasks)
            where.append(f"(t.project_id IN ({','.join('?' * len(pids)) or 'NULL'}) "
                         f"OR t.id IN ({','.join('?' * len(tids)) or 'NULL'}))")  # fmt: skip
            params += pids + tids
        if folder:
            where.append("t.project_id = ?")
            params.append(folder)
        for w in q.lower().split()[:8]:
            where.append("lower(a.name) LIKE ?")
            params.append(f"%{w}%")
        sql = (
            "SELECT a.id, a.name, a.author, a.created_at, t.project_id, t.number, "
            "t.title AS task_title, p.key AS project_key, p.name AS project_name "
            "FROM attachments a JOIN tasks t ON t.id = a.task_id "
            "JOIN projects p ON p.id = t.project_id WHERE " + " AND ".join(where)
        )
        rows = self.t.db.rows(sql + " ORDER BY a.created_at DESC LIMIT ?", (*params, limit))
        return [self._attachment(r) for r in rows]

    @staticmethod
    def _attachment(r: dict) -> dict:
        key = f"{r['project_key']}-{r['number']}"
        task = f"/browse/{key}"
        return {"id": f"{ATTACHED}{r['id']}", "name": r["name"], "kind": "file",
                "folder": r["project_id"], "path": r["project_name"],
                "updated_at": r["created_at"], "updated_by": r["author"], "open": task,
                "attached_to": {"id": key, "title": r["task_title"], "open": task}}  # fmt: skip

    @staticmethod
    def _refuse_attached(item_id: str, what: str) -> None:
        if item_id.startswith(ATTACHED):
            raise FileError(f"{what} attached files on their task in Tasks.", 400)

    def folders(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"], "parent": None, "path": ""}
                for p in self._projects().values()]  # fmt: skip

    def rename(self, item_id: str, name: str) -> dict:
        self._refuse_attached(item_id, "Rename")
        n = self._note(item_id)
        n = self._run(self.t.update_note, n["id"], {"title": name}, by=self.t.me())
        return self._item(n, self._projects())

    def move(self, item_id: str, folder: str | None) -> dict:
        self._refuse_attached(item_id, "Move")
        n = self._note(item_id)
        n = self._run(self.t.update_note, n["id"], {"project": folder}, by=self.t.me())
        return self._item(n, self._projects())

    def text(self, item_id: str) -> dict:
        n = self._note(item_id)
        return self._item(n, self._projects()) | {"text": n.get("body") or ""}

    def delete(self, item_id: str) -> None:
        self._refuse_attached(item_id, "Remove")
        n = self._note(item_id)
        self._run(self.t.delete_note, n["id"], by=self.t.me())


def pinned_first(notes: list[dict]) -> list[dict]:
    """Pinned notes on top, each group keeping its order (the notes list's own rule)."""
    return [n for n in notes if n.get("pinned")] + [n for n in notes if not n.get("pinned")]
