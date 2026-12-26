"""SQLite storage: projects, tasks (with comments and an activity log), sprints, and notes
(with revisions).

Tasks are numbered per project (WEB-12). Deleted tasks and notes go to the trash
(``deleted_at``) and are purged after the trash period.
"""

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    key TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    statuses TEXT NOT NULL,
    next_number INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    archived_at REAL
);
CREATE TABLE IF NOT EXISTS sprints (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    goal TEXT NOT NULL DEFAULT '',
    start TEXT,
    end TEXT,
    state TEXT NOT NULL DEFAULT 'planned',
    created_at REAL NOT NULL,
    closed_at REAL
);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    type TEXT NOT NULL DEFAULT 'task',
    status TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'none',
    assignee TEXT NOT NULL DEFAULT '',
    labels TEXT NOT NULL DEFAULT '[]',
    due TEXT,
    estimate REAL,
    sprint_id TEXT REFERENCES sprints(id) ON DELETE SET NULL,
    parent_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    rank REAL NOT NULL DEFAULT 0,
    checklist TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    created_by TEXT NOT NULL DEFAULT 'you',
    updated_by TEXT NOT NULL DEFAULT 'you',
    done_at REAL,
    deleted_at REAL,
    UNIQUE (project_id, number)
);
CREATE INDEX IF NOT EXISTS tasks_by_project ON tasks(project_id, deleted_at, status, rank);
CREATE INDEX IF NOT EXISTS tasks_by_due ON tasks(deleted_at, due);
CREATE TABLE IF NOT EXISTS comments (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    author TEXT NOT NULL,
    field TEXT NOT NULL,
    old TEXT,
    new TEXT,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS activity_by_task ON activity(task_id, at);
CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    updated_by TEXT NOT NULL DEFAULT 'you',
    deleted_at REAL
);
CREATE TABLE IF NOT EXISTS note_revisions (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    author TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS note_revisions_by_note ON note_revisions(note_id, created_at);
CREATE TABLE IF NOT EXISTS relations (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    other_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    author TEXT NOT NULL DEFAULT 'you',
    created_at REAL NOT NULL,
    UNIQUE (task_id, kind, other_id)
);
CREATE INDEX IF NOT EXISTS relations_by_other ON relations(other_id);
CREATE TABLE IF NOT EXISTS time_entries (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    start REAL,
    end REAL,
    minutes REAL,
    day TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT 'you',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS time_by_task ON time_entries(task_id);
CREATE TABLE IF NOT EXISTS task_aliases (
    alias TEXT PRIMARY KEY COLLATE NOCASE,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    source TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS task_aliases_by_task ON task_aliases(task_id);
CREATE TABLE IF NOT EXISTS reminders_sent (
    task_id TEXT NOT NULL,
    fire_at TEXT NOT NULL,
    PRIMARY KEY (task_id, fire_at)
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS baselines (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    dates TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS baselines_by_project ON baselines(project_id, created_at);
CREATE TABLE IF NOT EXISTS sections (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    rank REAL NOT NULL DEFAULT 0,
    archived_at REAL,
    created_by TEXT NOT NULL DEFAULT 'you',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sections_by_project ON sections(project_id, rank);
CREATE TABLE IF NOT EXISTS board_settings (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    username TEXT NOT NULL COLLATE NOCASE,
    settings TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (project_id, username)
);
"""

MIGRATIONS = [
    ("tasks", "repeat", "TEXT"),
    ("tasks", "series_id", "TEXT"),
    ("tasks", "next_id", "TEXT"),
    ("tasks", "remind_at", "TEXT"),
    ("tasks", "reminded", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks", "custom", "TEXT NOT NULL DEFAULT '{}'"),
    ("tasks", "links", "TEXT NOT NULL DEFAULT '[]'"),
    ("projects", "fields", "TEXT NOT NULL DEFAULT '[]'"),
    ("projects", "owner", "TEXT"),
    ("projects", "personal", "INTEGER NOT NULL DEFAULT 0"),
    ("notes", "owner", "TEXT"),
    ("projects", "github", "TEXT NOT NULL DEFAULT '[]'"),
    ("projects", "board", "TEXT NOT NULL DEFAULT '{}'"),
    ("tasks", "blocked_reason", "TEXT"),
    ("tasks", "start", "TEXT"),
    ("tasks", "someday", "INTEGER NOT NULL DEFAULT 0"),
    ("projects", "kind", "TEXT NOT NULL DEFAULT 'project'"),
    ("tasks", "reminders", "TEXT NOT NULL DEFAULT '[]'"),
    ("tasks", "section_id", "TEXT"),
    ("tasks", "habit", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks", "skipped", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks", "missed", "INTEGER NOT NULL DEFAULT 0"),
]
AFTER_MIGRATION = {
    ("projects", "kind"): "UPDATE projects SET kind = 'list' "
    "WHERE personal = 1 OR (key = 'ME' AND owner IS NULL)",
}

JSON_FIELDS = ("statuses", "labels", "checklist", "repeat", "custom", "links", "fields", "github",
               "board", "reminders")  # fmt: skip
COALESCE_SECONDS = 10 * 60
MAX_REVISIONS = 100


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for f in JSON_FIELDS:
        if f in out and isinstance(out[f], str):
            out[f] = json.loads(out[f])
    if "pinned" in out:
        out["pinned"] = bool(out["pinned"])
    for f in ("reminded", "blocked", "someday", "habit", "skipped", "missed"):
        if f in out:
            out[f] = bool(out[f])
    return out


def _dump(v):
    return json.dumps(v) if isinstance(v, list | dict) else v


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            for table, column, definition in MIGRATIONS:
                have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
                if column not in have:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                    if (table, column) in AFTER_MIGRATION:
                        db.execute(AFTER_MIGRATION[(table, column)])

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def rows(self, sql: str, params: tuple | list = ()) -> list[dict]:
        with self.connect() as db:
            return [_row(r) for r in db.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | list = ()) -> dict | None:
        with self.connect() as db:
            return _row(db.execute(sql, params).fetchone())

    def projects(self, archived: bool = False) -> list[dict]:
        where = "archived_at IS NOT NULL" if archived else "archived_at IS NULL"
        return self.rows(f"SELECT * FROM projects WHERE {where} ORDER BY name COLLATE NOCASE")

    def project(self, ref: str) -> dict | None:
        """By id or key (case-insensitive)."""
        return self.one("SELECT * FROM projects WHERE id = ? OR key = ?", (ref, ref))

    def insert_project(self, key: str, name: str, description: str, statuses: list,
                       owner: str | None = None, personal: bool = False,
                       kind: str = "project") -> dict:  # fmt: skip
        now = time.time()
        pid = new_id()
        with self.connect() as db:
            db.execute(
                "INSERT INTO projects (id, key, name, description, statuses, created_at, updated_at, "
                "owner, personal, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pid,
                    key,
                    name,
                    description,
                    json.dumps(statuses),
                    now,
                    now,
                    owner,
                    int(personal),
                    kind,
                ),
            )
        return self.project(pid)

    def update_project(self, pid: str, fields: dict) -> dict:
        fields = {**fields, "updated_at": time.time()}
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.connect() as db:
            db.execute(f"UPDATE projects SET {cols} WHERE id = ?",
                       (*[_dump(v) for v in fields.values()], pid))  # fmt: skip
        return self.project(pid)

    def board_settings(self, project_id: str, username: str) -> dict | None:
        row = self.one("SELECT settings FROM board_settings WHERE project_id = ? AND username = ?",
                       (project_id, username))  # fmt: skip
        return json.loads(row["settings"]) if row else None

    def set_board_settings(self, project_id: str, username: str, settings: dict | None) -> None:
        with self.connect() as db:
            if settings is None:
                db.execute("DELETE FROM board_settings WHERE project_id = ? AND username = ?",
                           (project_id, username))  # fmt: skip
            else:
                db.execute(
                    "INSERT INTO board_settings VALUES (?, ?, ?, ?) ON CONFLICT(project_id, "
                    "username) DO UPDATE SET settings = excluded.settings, "
                    "updated_at = excluded.updated_at",
                    (project_id, username, json.dumps(settings), time.time()),
                )

    def sprints(self, project_id: str, include_closed: bool = False) -> list[dict]:
        where = "" if include_closed else "AND state != 'closed'"
        return self.rows(
            f"SELECT * FROM sprints WHERE project_id = ? {where} "
            "ORDER BY CASE state WHEN 'active' THEN 0 WHEN 'planned' THEN 1 ELSE 2 END, created_at",
            (project_id,),
        )

    def sprint(self, sid: str) -> dict | None:
        return self.one("SELECT * FROM sprints WHERE id = ?", (sid,))

    def insert_sprint(self, project_id: str, name: str, goal: str, start, end) -> dict:
        sid = new_id()
        with self.connect() as db:
            db.execute(
                "INSERT INTO sprints (id, project_id, name, goal, start, end, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sid, project_id, name, goal, start, end, time.time()),
            )
        return self.sprint(sid)

    def update_sprint(self, sid: str, fields: dict) -> dict:
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.connect() as db:
            db.execute(f"UPDATE sprints SET {cols} WHERE id = ?", (*fields.values(), sid))
        return self.sprint(sid)

    TASK_SELECT = (
        "SELECT t.*, p.key AS project_key, p.kind AS project_kind, p.name AS project_name, "
        "p.key || '-' || t.number AS key, "
        "(SELECT p.key || '-' || x.number FROM tasks x WHERE x.id = t.parent_id) AS parent_key, "
        "(SELECT count(*) FROM tasks c WHERE c.parent_id = t.id AND c.deleted_at IS NULL) AS subtasks, "
        "(SELECT s.name FROM sections s WHERE s.id = t.section_id) AS section, "
        "(SELECT count(*) FROM comments m WHERE m.task_id = t.id) AS comment_count, "
        "EXISTS (SELECT 1 FROM relations r JOIN tasks b ON b.id = r.task_id WHERE r.other_id = t.id "
        "AND r.kind = 'blocks' AND b.done_at IS NULL AND b.deleted_at IS NULL) "
        "OR coalesce(t.blocked_reason, '') != '' AS blocked, "
        "nullif(min(coalesce((SELECT min(r.created_at) FROM relations r JOIN tasks b "
        "ON b.id = r.task_id WHERE r.other_id = t.id AND r.kind = 'blocks' AND b.done_at IS NULL "
        "AND b.deleted_at IS NULL), 1e18), CASE WHEN coalesce(t.blocked_reason, '') != '' THEN "
        "coalesce((SELECT max(a.at) FROM activity a WHERE a.task_id = t.id "
        "AND a.field = 'blocked_reason' AND coalesce(a.old, '') = ''), t.created_at) "
        "ELSE 1e18 END), 1e18) AS blocked_since, "
        "(SELECT coalesce(sum(coalesce(e.minutes, (strftime('%s','now') - e.start) / 60.0)), 0) "
        "FROM time_entries e WHERE e.task_id = t.id) AS minutes "
        "FROM tasks t JOIN projects p ON p.id = t.project_id"
    )

    def task(self, ref: str, deleted: bool = False) -> dict | None:
        """By id or key (WEB-12, case-insensitive)."""
        ref = (ref or "").strip()
        gone = "" if deleted else "AND t.deleted_at IS NULL"
        row = self.one(f"{self.TASK_SELECT} WHERE t.id = ? {gone}", (ref,))
        if row is None and "-" in ref:
            key, _, num = ref.rpartition("-")
            if num.isdigit():
                row = self.one(
                    f"{self.TASK_SELECT} WHERE p.key = ? COLLATE NOCASE AND t.number = ? {gone}",
                    (key, int(num)),
                )
        if row is None and ref:
            alias = self.one("SELECT task_id FROM task_aliases WHERE alias = ?", (ref,))
            if alias:
                row = self.one(f"{self.TASK_SELECT} WHERE t.id = ? {gone}", (alias["task_id"],))
        return row

    def aliases(self, tid: str) -> list[str]:
        return [r["alias"] for r in self.rows(
            "SELECT alias FROM task_aliases WHERE task_id = ? ORDER BY created_at", (tid,))]  # fmt: skip

    def find_tasks(self, where: list[str], params: list, order: str, limit: int) -> list[dict]:
        clause = " AND ".join(["t.deleted_at IS NULL", *where])
        return self.rows(f"{self.TASK_SELECT} WHERE {clause} ORDER BY {order} LIMIT ?",
                         (*params, limit))  # fmt: skip

    def trashed_tasks(self) -> list[dict]:
        return self.rows(
            f"{self.TASK_SELECT} WHERE t.deleted_at IS NOT NULL ORDER BY t.deleted_at DESC LIMIT 500"
        )

    def insert_task(self, project_id: str, fields: dict, author: str) -> dict:
        now = time.time()
        tid = new_id()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            number = db.execute(
                "SELECT next_number FROM projects WHERE id = ?", (project_id,)
            ).fetchone()[0]
            db.execute("UPDATE projects SET next_number = next_number + 1 WHERE id = ?",
                       (project_id,))  # fmt: skip
            low = db.execute(
                "SELECT min(rank) FROM tasks WHERE project_id = ? AND status = ?",
                (project_id, fields["status"]),
            ).fetchone()[0]
            row = {
                "id": tid, "project_id": project_id, "number": number,
                "rank": fields.pop("rank", None) or ((low or 0) - 1),
                "created_at": now, "updated_at": now, "created_by": author, "updated_by": author,
                **fields,
            }  # fmt: skip
            cols = ", ".join(row)
            db.execute(f"INSERT INTO tasks ({cols}) VALUES ({', '.join('?' * len(row))})",
                       [_dump(v) for v in row.values()])  # fmt: skip
            db.execute(
                "INSERT INTO activity (task_id, author, field, old, new, at) VALUES (?, ?, ?, ?, ?, ?)",
                (tid, author, "created", None, None, now),
            )
        return self.task(tid)

    def next_numbers(self, project_ids: set[str]) -> dict[str, int]:
        """The number each project's next task gets."""
        return {pid: self.one("SELECT next_number FROM projects WHERE id = ?", (pid,))["next_number"]
                for pid in project_ids}  # fmt: skip

    def insert_tasks(self, rows: list[dict], relations: list[tuple], author: str) -> list[str]:
        """Many new tasks and their relations in one transaction (AMY-250): all or nothing.
        ``rows`` come parents first; each has a ``slot`` (its place in the call), a
        ``parent_slot`` or ``parent_id``, its ``number`` and a ``rank_offset`` below the top of
        its column. ``relations`` hold ``(a, kind, b, ...)`` ends as ("slot", n) or ("id", id).
        Returns the new ids in slot order."""
        now = time.time()
        ids = {r["slot"]: new_id() for r in rows}
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for pid in {r["project_id"] for r in rows}:
                taken = [r["number"] for r in rows if r["project_id"] == pid]
                have = db.execute(
                    "SELECT next_number FROM projects WHERE id = ?", (pid,)
                ).fetchone()[0]
                if min(taken) < have:
                    raise sqlite3.IntegrityError(
                        "Another change took these task numbers; try again."
                    )
                db.execute(
                    "UPDATE projects SET next_number = ? WHERE id = ?", (max(taken) + 1, pid)
                )
            tops: dict[tuple, float] = {}
            for r in rows:
                fields = dict(r["fields"])
                column = (r["project_id"], fields["status"])
                if column not in tops:
                    low = db.execute(
                        "SELECT min(rank) FROM tasks WHERE project_id = ? AND status = ?", column
                    ).fetchone()[0]
                    tops[column] = low or 0
                parent = ids[r["parent_slot"]] if r["parent_slot"] is not None else r["parent_id"]
                row = {
                    "id": ids[r["slot"]], "project_id": r["project_id"], "number": r["number"],
                    "rank": tops[column] + r["rank_offset"], "created_at": now, "updated_at": now,
                    "created_by": author, "updated_by": author, **fields, "parent_id": parent,
                }  # fmt: skip
                cols = ", ".join(row)
                db.execute(f"INSERT INTO tasks ({cols}) VALUES ({', '.join('?' * len(row))})",
                           [_dump(v) for v in row.values()])  # fmt: skip
                db.execute(
                    "INSERT INTO activity (task_id, author, field, old, new, at) VALUES (?, ?, ?, ?, ?, ?)",
                    (row["id"], author, "created", None, None, now),
                )

            def end(e: tuple) -> str:
                return ids[e[1]] if e[0] == "slot" else e[1]

            for a, kind, b, *_ in relations:
                db.execute("INSERT OR IGNORE INTO relations VALUES (?, ?, ?, ?, ?, ?)",
                           (new_id(), end(a), kind, end(b), author, now))  # fmt: skip
        return [ids[s] for s in sorted(ids)]

    def update_task(self, tid: str, fields: dict, author: str, log: list[tuple]) -> dict:
        now = time.time()
        fields = {**fields, "updated_at": now, "updated_by": author}
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.connect() as db:
            db.execute(f"UPDATE tasks SET {cols} WHERE id = ?",
                       (*[_dump(v) for v in fields.values()], tid))  # fmt: skip
            for field, old, new in log:
                db.execute(
                    "INSERT INTO activity (task_id, author, field, old, new, at) VALUES (?, ?, ?, ?, ?, ?)",
                    (tid, author, field, old, new, now),
                )
        return self.task(tid, deleted=True)

    def neighbours_rank(
        self, project_id: str, status: str, after_id: str | None, moving: str
    ) -> float:
        """A rank that puts a task right after ``after_id`` in a status column (top if None)."""
        with self.connect() as db:
            ranks = [
                (r[0], r[1])
                for r in db.execute(
                    "SELECT id, rank FROM tasks WHERE project_id = ? AND status = ? AND deleted_at IS NULL "
                    "AND id != ? ORDER BY rank",
                    (project_id, status, moving),
                )
            ]
        if not ranks:
            return 0.0
        if after_id is None:
            return ranks[0][1] - 1
        idx = next((i for i, (i_d, _) in enumerate(ranks) if i_d == after_id), None)
        if idx is None:
            return ranks[-1][1] + 1
        if idx == len(ranks) - 1:
            return ranks[idx][1] + 1
        return (ranks[idx][1] + ranks[idx + 1][1]) / 2

    def sibling_rank(
        self,
        project_id: str,
        parent_id: str | None,
        after_id: str | None,
        moving: str,
        last: bool = False,
    ) -> float:
        """A rank that puts a task right after ``after_id`` among the tasks that share its parent
        (first if None, last if ``last``), whatever their status."""
        with self.connect() as db:
            ranks = [
                (r[0], r[1])
                for r in db.execute(
                    "SELECT id, rank FROM tasks WHERE project_id = ? AND parent_id IS ? "
                    "AND deleted_at IS NULL AND id != ? ORDER BY rank, created_at",
                    (project_id, parent_id, moving),
                )
            ]
        if not ranks:
            return 0.0
        if last:
            return ranks[-1][1] + 1
        if after_id is None:
            return ranks[0][1] - 1
        idx = next((i for i, (i_d, _) in enumerate(ranks) if i_d == after_id), len(ranks) - 1)
        if idx == len(ranks) - 1:
            return ranks[idx][1] + 1
        return (ranks[idx][1] + ranks[idx + 1][1]) / 2

    def sibling_before(
        self, project_id: str, parent_id: str | None, of_id: str, moving: str
    ) -> str | None:
        """The task just before ``of_id`` among the tasks that share its parent (None if first)."""
        with self.connect() as db:
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT id FROM tasks WHERE project_id = ? AND parent_id IS ? "
                    "AND deleted_at IS NULL AND id != ? ORDER BY rank, created_at",
                    (project_id, parent_id, moving),
                )
            ]
        i = ids.index(of_id) if of_id in ids else 0
        return ids[i - 1] if i > 0 else None

    def activity(self, tid: str) -> list[dict]:
        return self.rows(
            "SELECT author, field, old, new, at FROM activity WHERE task_id = ? ORDER BY at DESC, id DESC LIMIT 100",
            (tid,),
        )

    def comments(self, tid: str) -> list[dict]:
        return self.rows("SELECT * FROM comments WHERE task_id = ? ORDER BY created_at", (tid,))

    def add_comment(self, tid: str, author: str, body: str) -> dict:
        cid = new_id()
        now = time.time()
        with self.connect() as db:
            db.execute("INSERT INTO comments VALUES (?, ?, ?, ?, ?)", (cid, tid, author, body, now))
            db.execute(
                "UPDATE tasks SET updated_at = ?, updated_by = ? WHERE id = ?", (now, author, tid)
            )
        return self.one("SELECT * FROM comments WHERE id = ?", (cid,))

    def delete_comment(self, tid: str, cid: str) -> bool:
        with self.connect() as db:
            return db.execute("DELETE FROM comments WHERE id = ? AND task_id = ?",
                              (cid, tid)).rowcount > 0  # fmt: skip

    def purge_task(self, tid: str) -> bool:
        with self.connect() as db:
            return db.execute("DELETE FROM tasks WHERE id = ? AND deleted_at IS NOT NULL",
                              (tid,)).rowcount > 0  # fmt: skip

    def notes(self, project_id: str | None = None, query: str = "", trash: bool = False,
              limit: int = 500, visible=None) -> list[dict]:  # fmt: skip
        """visible: an app.access.Visible to limit them to, or None for all."""
        where = ["deleted_at IS NOT NULL" if trash else "deleted_at IS NULL"]
        params: list = []
        if visible is not None:
            ids, pids = list(visible.notes), list(visible.projects)
            where.append(f"(id IN ({','.join('?' * len(ids)) or 'NULL'}) "
                         f"OR project_id IN ({','.join('?' * len(pids)) or 'NULL'}))")  # fmt: skip
            params += ids + pids
        if project_id is not None:
            where.append("project_id IS ?" if project_id == "" else "project_id = ?")
            params.append(None if project_id == "" else project_id)
        for w in query.lower().split()[:8]:
            where.append("(lower(title) LIKE ? OR lower(body) LIKE ?)")
            params += [f"%{w}%", f"%{w}%"]
        sql = (
            "SELECT id, project_id, owner, title, substr(body, 1, 240) AS preview, pinned, version, "
            f"created_at, updated_at, updated_by, deleted_at FROM notes WHERE {' AND '.join(where)} "
            "ORDER BY pinned DESC, updated_at DESC LIMIT ?"
        )
        return self.rows(sql, (*params, limit))

    def note(self, nid: str, deleted: bool = False) -> dict | None:
        row = self.one("SELECT * FROM notes WHERE id = ?", (nid,))
        if row is None or (row["deleted_at"] is not None and not deleted):
            return None
        return row

    def insert_note(self, title: str, body: str, project_id: str | None, author: str,
                    owner: str | None = None) -> dict:  # fmt: skip
        now = time.time()
        nid = new_id()
        with self.connect() as db:
            db.execute(
                "INSERT INTO notes (id, project_id, title, body, created_at, updated_at, updated_by, owner) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (nid, project_id, title, body, now, now, author, owner),
            )
            db.execute("INSERT INTO note_revisions VALUES (?, ?, 1, ?, ?, ?, ?, ?)",
                       (new_id(), nid, title, body, author, now, now))  # fmt: skip
        return self.note(nid)

    def update_note(self, nid: str, fields: dict, author: str, new_revision: bool = False) -> dict:
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = _row(db.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL",
                                  (nid,)).fetchone())  # fmt: skip
            if row is None:
                raise KeyError(nid)
            row |= fields
            row |= {"version": row["version"] + 1, "updated_at": now, "updated_by": author}
            db.execute(
                "UPDATE notes SET title = ?, body = ?, pinned = ?, project_id = ?, version = ?, "
                "updated_at = ?, updated_by = ? WHERE id = ?",
                (row["title"], row["body"], int(row["pinned"]), row["project_id"], row["version"],
                 now, author, nid),
            )  # fmt: skip
            if "title" in fields or "body" in fields:
                last = db.execute(
                    "SELECT * FROM note_revisions WHERE note_id = ? ORDER BY created_at DESC LIMIT 1",
                    (nid,),
                ).fetchone()
                if (not new_revision and last is not None and last["author"] == author == "you"
                        and now - last["created_at"] < COALESCE_SECONDS):  # fmt: skip
                    db.execute(
                        "UPDATE note_revisions SET version = ?, title = ?, body = ?, updated_at = ? WHERE id = ?",
                        (row["version"], row["title"], row["body"], now, last["id"]),
                    )
                else:
                    db.execute("INSERT INTO note_revisions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                               (new_id(), nid, row["version"], row["title"], row["body"], author,
                                now, now))  # fmt: skip
                    db.execute(
                        "DELETE FROM note_revisions WHERE note_id = ? AND id NOT IN (SELECT id FROM "
                        "note_revisions WHERE note_id = ? ORDER BY created_at DESC LIMIT ?)",
                        (nid, nid, MAX_REVISIONS),
                    )
        return self.note(nid)

    def note_revisions(self, nid: str) -> list[dict]:
        return self.rows(
            "SELECT id, version, title, author, created_at, updated_at FROM note_revisions "
            "WHERE note_id = ? ORDER BY created_at DESC",
            (nid,),
        )

    def note_revision(self, nid: str, rid: str) -> dict | None:
        return self.one("SELECT * FROM note_revisions WHERE note_id = ? AND id = ?", (nid, rid))

    def set_deleted(self, table: str, rid: str, deleted: bool) -> bool:
        assert table in ("tasks", "notes")
        with self.connect() as db:
            if deleted:
                cur = db.execute(f"UPDATE {table} SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                                 (time.time(), rid))  # fmt: skip
            else:
                cur = db.execute(f"UPDATE {table} SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL",
                                 (rid,))  # fmt: skip
        return cur.rowcount > 0

    def purge_note(self, nid: str) -> bool:
        with self.connect() as db:
            return db.execute("DELETE FROM notes WHERE id = ? AND deleted_at IS NOT NULL",
                              (nid,)).rowcount > 0  # fmt: skip

    def purge_older_than(self, seconds: float) -> int:
        cutoff = time.time() - seconds
        with self.connect() as db:
            a = db.execute("DELETE FROM tasks WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                           (cutoff,)).rowcount  # fmt: skip
            b = db.execute("DELETE FROM notes WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                           (cutoff,)).rowcount  # fmt: skip
        return a + b

    def add_relation(self, task_id: str, kind: str, other_id: str, author: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO relations VALUES (?, ?, ?, ?, ?, ?)",
                (new_id(), task_id, kind, other_id, author, time.time()),
            )

    def relations(self, tid: str) -> list[dict]:
        """Both directions: rows where the task is either end."""
        return self.rows(
            "SELECT * FROM relations WHERE task_id = ? OR other_id = ? ORDER BY created_at",
            (tid, tid),
        )

    def delete_relation(self, tid: str, rid: str) -> bool:
        with self.connect() as db:
            return (
                db.execute(
                    "DELETE FROM relations WHERE id = ? AND (task_id = ? OR other_id = ?)",
                    (rid, tid, tid),
                ).rowcount
                > 0
            )

    def running_timer(self, author: str | None = None) -> dict | None:
        """The timer running for this person (each person has their own, AMY-55)."""
        sql = ("SELECT e.*, p.key || '-' || t.number AS key, t.title FROM time_entries e "
               "JOIN tasks t ON t.id = e.task_id JOIN projects p ON p.id = t.project_id "
               "WHERE e.end IS NULL AND e.start IS NOT NULL")  # fmt: skip
        if author is None:
            return self.one(sql)
        if author.lower() in ("me", "you"):
            return self.one(sql + " AND e.author IN ('me', 'you')")
        return self.one(sql + " AND lower(e.author) = lower(?)", (author,))

    def add_time(
        self, task_id: str, *, start=None, minutes=None, day: str, note: str, author: str
    ) -> dict:
        eid = new_id()
        with self.connect() as db:
            db.execute(
                "INSERT INTO time_entries (id, task_id, start, minutes, day, note, author, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (eid, task_id, start, minutes, day, note, author, time.time()),
            )
        return self.one("SELECT * FROM time_entries WHERE id = ?", (eid,))

    def stop_time(self, eid: str, now: float) -> dict:
        with self.connect() as db:
            db.execute(
                "UPDATE time_entries SET end = ?, minutes = round((? - start) / 60.0, 2) WHERE id = ?",
                (now, now, eid),
            )
        return self.one("SELECT * FROM time_entries WHERE id = ?", (eid,))

    def time_entries(self, tid: str) -> list[dict]:
        return self.rows(
            "SELECT * FROM time_entries WHERE task_id = ? ORDER BY day DESC, created_at DESC",
            (tid,),
        )

    def delete_time(self, tid: str, eid: str) -> bool:
        with self.connect() as db:
            return (
                db.execute(
                    "DELETE FROM time_entries WHERE id = ? AND task_id = ?", (eid, tid)
                ).rowcount
                > 0
            )

    def time_total(self, where: str, params: tuple) -> float:
        """Minutes logged on the tasks matching ``where`` (running timers count so far)."""
        with self.connect() as db:
            row = db.execute(
                "SELECT coalesce(sum(coalesce(e.minutes, (? - e.start) / 60.0)), 0) FROM time_entries e "
                f"JOIN tasks t ON t.id = e.task_id WHERE t.deleted_at IS NULL AND {where}",
                (time.time(), *params),
            ).fetchone()
        return float(row[0] or 0)

    def settings(self) -> dict:
        with self.connect() as db:
            return {r[0]: json.loads(r[1]) for r in db.execute("SELECT key, value FROM settings")}

    def set_setting(self, key: str, value) -> None:
        with self.connect() as db:
            if value is None:
                db.execute("DELETE FROM settings WHERE key = ?", (key,))
            else:
                db.execute(
                    "INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, json.dumps(value)),
                )
