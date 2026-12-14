"""Tasks' export in open formats (AMY-63): what ``GET /api/export`` returns.

- ``projects/<KEY> - <name>/tasks.csv``: every task, one row each (opens in any spreadsheet);
- ``projects/<KEY> - <name>/<KEY-n> - <title>.md``: each task as a readable page (fields,
  description, checklist, comments);
- ``notes/[<KEY>/]<title>.md``: notes as Markdown;
- ``attachments/<KEY-n>/<file>``: attached files;
- ``database/<table>.json``: every table, for a complete copy (no secrets).

Deleted (trashed) tasks and notes are left out of the readable files; they're in database/.
"""

import csv
import datetime as dt
import io
import json
from pathlib import Path

from amy_common.backup import safe_name, sqlite_export

COLUMNS = ["key", "title", "type", "status", "priority", "assignee", "labels", "due", "estimate",
           "sprint", "parent", "created", "done", "description"]  # fmt: skip
SKIP_TABLES = ["sessions", "used_tokens", "service_keys", "deliveries", "event_log"]


def _list(v) -> list:
    return json.loads(v or "[]") if isinstance(v, str) else (v or [])


def _day(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else ""


def exporter(db, attachments_root: Path | None):
    def files():
        projects = db.rows("SELECT * FROM projects ORDER BY key")
        status_names: dict[str, dict[str, str]] = {}
        folders: dict[str, str] = {}
        for p in projects:
            statuses = _list(p["statuses"])
            status_names[p["id"]] = {s["id"]: s["name"] for s in statuses}
            folders[p["id"]] = f"projects/{safe_name(p['key'] + ' - ' + p['name'])}"
        sprints = {s["id"]: s["name"] for s in db.rows("SELECT id, name FROM sprints")}
        tasks = db.rows("SELECT * FROM tasks WHERE deleted_at IS NULL ORDER BY project_id, number")
        keys = {}
        for t in tasks:
            p = next((x for x in projects if x["id"] == t["project_id"]), None)
            keys[t["id"]] = f"{p['key']}-{t['number']}" if p else str(t["number"])
        comments: dict[str, list[dict]] = {}
        for c in db.rows("SELECT * FROM comments ORDER BY created_at"):
            comments.setdefault(c["task_id"], []).append(c)

        for p in projects:
            mine = [t for t in tasks if t["project_id"] == p["id"]]
            names = status_names[p["id"]]
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow(COLUMNS)
            for t in mine:
                w.writerow([
                    keys[t["id"]], t["title"], t["type"], names.get(t["status"], t["status"]),
                    t["priority"], t["assignee"], ", ".join(_list(t["labels"])), t["due"] or "",
                    "" if t["estimate"] is None else t["estimate"],
                    sprints.get(t["sprint_id"], ""), keys.get(t["parent_id"], ""),
                    _day(t["created_at"]), _day(t["done_at"]), t["description"],
                ])  # fmt: skip
            yield f"{folders[p['id']]}/tasks.csv", out.getvalue()
            for t in mine:
                key = keys[t["id"]]
                lines = [f"# {key}: {t['title']}", ""]
                fields = [("Status", names.get(t["status"], t["status"])), ("Type", t["type"]),
                          ("Priority", t["priority"]), ("Assignee", t["assignee"]),
                          ("Labels", ", ".join(_list(t["labels"]))),
                          ("Due", t["due"]), ("Sprint", sprints.get(t["sprint_id"])),
                          ("Parent", keys.get(t["parent_id"])), ("Created", _day(t["created_at"])),
                          ("Done", _day(t["done_at"]))]  # fmt: skip
                lines += [f"- **{k}:** {v}" for k, v in fields if v and v != "none"]
                if t["description"]:
                    lines += ["", t["description"]]
                checklist = _list(t["checklist"])
                if checklist:
                    lines += ["", "## Checklist", ""]
                    lines += [
                        f"- [{'x' if c.get('done') else ' '}] {c.get('text', '')}"
                        for c in checklist
                    ]
                if comments.get(t["id"]):
                    lines += ["", "## Comments"]
                    for c in comments[t["id"]]:
                        lines += ["", f"**{c['author']}**, {_day(c['created_at'])}:", "", c["body"]]
                yield (
                    f"{folders[p['id']]}/{safe_name(key + ' - ' + t['title'])}.md",
                    "\n".join(lines) + "\n",
                )

        project_keys = {p["id"]: p["key"] for p in projects}
        for n in db.rows("SELECT * FROM notes WHERE deleted_at IS NULL ORDER BY title"):
            where = (
                f"notes/{project_keys[n['project_id']]}"
                if n["project_id"] in project_keys
                else "notes"
            )
            yield f"{where}/{safe_name(n['title'])}.md", f"# {n['title']}\n\n{n['body']}\n"

        if attachments_root is not None:
            for a in db.rows("SELECT * FROM attachments ORDER BY created_at"):
                path = attachments_root / a["id"]
                if a["task_id"] in keys and path.is_file():
                    yield (
                        f"attachments/{keys[a['task_id']]}/{safe_name(a['name'], 'file')}",
                        path.read_bytes(),
                    )

        yield from sqlite_export(db.path, skip_tables=SKIP_TABLES)

    return files
