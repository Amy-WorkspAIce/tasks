"""Organising lists and projects.

- **Your sidebar** (AMY-97, AMY-181): each person puts their lists and projects in their own
  order and groups them into **Areas** (Work, Home…). Areas are personal too, so arranging a
  shared project changes nobody else's sidebar. Lists and projects nobody has placed yet come
  after the placed ones, A to Z, so a new one lands at the bottom. "Reset" goes back to A to Z
  inside each area. The same order is used wherever lists and projects are listed: the
  project pickers, Move to…, filter groups, Amy's list_projects and Home.
- **Sections** (AMY-92): headings inside a list or project ("Dairy", "Produce"). A task sits in
  at most one section; its subtasks go with it. Naming a section that doesn't exist yet (quick
  add ``/Dairy``, Amy, the API) makes it, matched without caring about case, spaces or dashes,
  so ``/frozen-food`` finds "Frozen food". Archiving hides a section and its tasks from the
  list until it's brought back; deleting one keeps its tasks, without a section.
- **Triage hints** (AMY-93): where an Inbox task probably belongs, from the words of the tasks
  already in each list, project and section. Amy's own suggestions come from app.assist.
"""

import math
import re
import time
from collections import Counter

from app.db import Database, new_id
from app.service import Tracker, TrackerError

SCHEMA = """
CREATE TABLE IF NOT EXISTS areas (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL COLLATE NOCASE,
    name TEXT NOT NULL,
    rank REAL NOT NULL DEFAULT 0,
    collapsed INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS areas_by_owner ON areas(owner, rank);
CREATE TABLE IF NOT EXISTS sidebar_order (
    username TEXT NOT NULL COLLATE NOCASE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    rank REAL,
    area_id TEXT REFERENCES areas(id) ON DELETE SET NULL,
    PRIMARY KEY (username, project_id)
);
"""

MAX_AREAS = 50
MAX_SECTIONS = 200
STOP = {"the", "and", "for", "with", "from", "into", "onto", "this", "that", "some", "get",
        "buy", "make", "call", "email", "about", "need", "needs", "new", "more", "our", "your",
        "my", "a", "an", "to", "of", "on", "in", "at", "by", "it", "is", "be", "do"}  # fmt: skip


def squash(name: str) -> str:
    """A name for matching: lower case, letters and digits only."""
    return re.sub(r"[^0-9a-z]", "", (name or "").lower())


def words(text: str) -> set[str]:
    found = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in found if len(w) > 2 and w not in STOP}


def _name(value, what: str, limit: int = 80) -> str:
    name = re.sub(r"\s+", " ", str(value or "")).strip()[:limit]
    if not name:
        raise TrackerError(f"A {what} needs a name.")
    return name


class Organize:
    def __init__(self, db: Database, tracker: Tracker):
        self.db = db
        self.t = tracker
        with db.connect() as conn:
            conn.executescript(SCHEMA)

    def areas(self) -> list[dict]:
        rows = self.db.rows("SELECT * FROM areas WHERE owner = ? ORDER BY rank, created_at",
                            (self.t.me(),))  # fmt: skip
        return [{**r, "collapsed": bool(r["collapsed"])} for r in rows]

    def area(self, ref: str) -> dict:
        ref = str(ref or "").strip()
        for a in self.areas():
            if ref in (a["id"],) or squash(ref) == squash(a["name"]):
                return a
        names = ", ".join(a["name"] for a in self.areas()) or "none yet"
        raise TrackerError(f'No area "{ref}". Your areas: {names}.')

    def create_area(self, name: str) -> dict:
        name = _name(name, "area", 60)
        have = self.areas()
        if any(squash(a["name"]) == squash(name) for a in have):
            raise TrackerError(f'You already have an area "{name}".')
        if len(have) >= MAX_AREAS:
            raise TrackerError(f"You can have at most {MAX_AREAS} areas.")
        aid = new_id()
        rank = max((a["rank"] for a in have), default=-1) + 1
        with self.db.connect() as conn:
            conn.execute("INSERT INTO areas VALUES (?, ?, ?, ?, 0, ?)",
                         (aid, self.t.me(), name, rank, time.time()))  # fmt: skip
        return self.area(aid)

    def update_area(self, ref: str, fields: dict) -> dict:
        a = self.area(ref)
        change: dict = {}
        if fields.get("name") is not None:
            name = _name(fields["name"], "area", 60)
            if any(squash(x["name"]) == squash(name) and x["id"] != a["id"] for x in self.areas()):
                raise TrackerError(f'You already have an area "{name}".')
            change["name"] = name
        if fields.get("collapsed") is not None:
            change["collapsed"] = int(bool(fields["collapsed"]))
        with self.db.connect() as conn:
            for col, value in change.items():
                sql = {"name": "UPDATE areas SET name = ? WHERE id = ?",
                       "collapsed": "UPDATE areas SET collapsed = ? WHERE id = ?"}[col]  # fmt: skip
                conn.execute(sql, (value, a["id"]))
        if fields.get("after") is not None or fields.get("position"):
            self.order_areas(self._place([x["id"] for x in self.areas()], a["id"],
                                         fields.get("after"), fields.get("position")))  # fmt: skip
        return self.area(a["id"])

    @staticmethod
    def _place(ids: list[str], moving: str, after: str | None, position: str | None) -> list[str]:
        rest = [i for i in ids if i != moving]
        if position == "first" or (after == "" and position != "last"):
            return [moving, *rest]
        if after and after in rest:
            i = rest.index(after) + 1
            return [*rest[:i], moving, *rest[i:]]
        return [*rest, moving]

    def order_areas(self, ids: list[str]) -> list[dict]:
        mine = {a["id"] for a in self.areas()}
        ordered = [i for i in ids if i in mine] + [i for i in mine if i not in ids]
        with self.db.connect() as conn:
            for n, aid in enumerate(ordered):
                conn.execute("UPDATE areas SET rank = ? WHERE id = ?", (n, aid))
        return self.areas()

    def delete_area(self, ref: str) -> dict:
        a = self.area(ref)
        with self.db.connect() as conn:
            conn.execute("UPDATE sidebar_order SET area_id = NULL WHERE area_id = ?", (a["id"],))
            conn.execute("DELETE FROM areas WHERE id = ?", (a["id"],))
        return a

    def _placed(self) -> dict[str, dict]:
        rows = self.db.rows(
            "SELECT project_id, rank, area_id FROM sidebar_order WHERE username = ?", (self.t.me(),)
        )
        return {r["project_id"]: r for r in rows}

    def ordered(self, projects: list[dict]) -> list[dict]:
        """``projects`` in the current person's order, each with ``order`` (0, 1, …) and its
        ``area`` (an id, or None)."""
        placed = self._placed()
        areas = {a["id"]: n for n, a in enumerate(self.areas())}

        def key(p: dict):
            row = placed.get(p["id"]) or {}
            area = row.get("area_id") if row.get("area_id") in areas else None
            rank = row.get("rank")
            return (area is not None, areas.get(area, -1), rank is None,
                    rank if rank is not None else 0, p["name"].lower())  # fmt: skip

        out = []
        for n, p in enumerate(sorted(projects, key=key)):
            row = placed.get(p["id"]) or {}
            area = row.get("area_id") if row.get("area_id") in areas else None
            out.append({**p, "order": n, "area": area})
        return out

    def move_project(self, ref: str, after: str | None = None, before: str | None = None,
                     position: str | None = None, area=...) -> list[dict]:  # fmt: skip
        """Put a list or project right after / before another (taking that one's area), first
        or last in an area, or into an area. ``area`` is an area's id or name, or None for
        none; left out, it stays in its area (or takes the neighbour's)."""
        p = self.t.project(ref)
        current = self.ordered(self.t.projects())
        me = next((x for x in current if x["id"] == p["id"]), None)
        if me is None:
            raise TrackerError(f'No list or project "{ref}".')
        target_area = me["area"]
        anchor = None
        if after or before:
            other = self.t.project(after or before)
            anchor = next((x for x in current if x["id"] == other["id"]), None)
            if anchor is None or anchor["id"] == me["id"]:
                raise TrackerError("Put it next to another list or project.")
            target_area = anchor["area"]
        if area is not ...:
            target_area = self.area(area)["id"] if area else None
        group = [x for x in current if x["area"] == target_area and x["id"] != me["id"]]
        if anchor is not None:
            i = next(n for n, x in enumerate(group) if x["id"] == anchor["id"])
            i += 1 if after else 0
        elif position == "first":
            i = 0
        else:
            i = len(group)
        group.insert(i, me)
        with self.db.connect() as conn:
            for n, x in enumerate(group):
                conn.execute(
                    "INSERT INTO sidebar_order VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(username, project_id) "
                    "DO UPDATE SET rank = excluded.rank, area_id = excluded.area_id",
                    (self.t.me(), x["id"], n, target_area),
                )
        return self.ordered(self.t.projects())

    def set_order(self, ids: list[str]) -> list[dict]:
        """The whole order at once (keys or ids); areas stay as they are."""
        current = self.ordered(self.t.projects())
        by = {x["id"]: x for x in current} | {x["key"].upper(): x for x in current}
        listed = [by[str(i).upper()] if str(i).upper() in by else by.get(str(i)) for i in ids]
        listed = list({x["id"]: x for x in listed if x}.values())
        rest = [x for x in current if x["id"] not in {y["id"] for y in listed}]
        with self.db.connect() as conn:
            for n, x in enumerate([*listed, *rest]):
                conn.execute(
                    "INSERT INTO sidebar_order VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(username, project_id) DO UPDATE SET rank = excluded.rank",
                    (self.t.me(), x["id"], n, x["area"]),
                )
        return self.ordered(self.t.projects())

    def reset_order(self) -> list[dict]:
        with self.db.connect() as conn:
            conn.execute("UPDATE sidebar_order SET rank = NULL WHERE username = ?", (self.t.me(),))
        return self.ordered(self.t.projects())

    def sidebar(self) -> dict:
        projects = [{k: p[k] for k in ("id", "key", "area", "order")}
                    for p in self.ordered(self.t.projects())]  # fmt: skip
        return {"areas": self.areas(), "projects": projects}

    def sections(self, project_ref: str, archived: bool = True) -> list[dict]:
        p = self.t.project(project_ref)
        rows = self.db.rows(
            "SELECT s.*, (SELECT count(*) FROM tasks t WHERE t.section_id = s.id "
            "AND t.deleted_at IS NULL AND t.done_at IS NULL AND t.parent_id IS NULL) AS open "
            "FROM sections s WHERE s.project_id = ? ORDER BY s.rank, s.created_at",
            (p["id"],),
        )
        return [r for r in rows if archived or not r["archived_at"]]

    def section(self, ref: str) -> dict:
        s = self.db.one("SELECT * FROM sections WHERE id = ?", (str(ref or ""),))
        if s is None:
            raise TrackerError(f'No section "{ref}".')
        self.t.project(s["project_id"])
        return s

    def find_section(self, p: dict, value, create: bool = False, by: str = "you") -> str | None:
        """A section's id in ``p`` from its id or name; None for '' or None. A name that isn't
        there yet makes the section when ``create``."""
        v = str(value or "").strip()
        if not v:
            return None
        rows = self.db.rows("SELECT * FROM sections WHERE project_id = ? ORDER BY archived_at IS "
                            "NOT NULL, rank", (p["id"],))  # fmt: skip
        for s in rows:
            if v == s["id"] or squash(v) == squash(s["name"]):
                return s["id"]
        if not create:
            names = ", ".join(f'"{s["name"]}"' for s in rows if not s["archived_at"])
            raise TrackerError(f'No section "{v}" in {p["key"]}.'
                               + (f" Its sections: {names}." if names else ""))  # fmt: skip
        return self._insert_section(p, v.replace("_", " "), by)["id"]

    def _insert_section(self, p: dict, name: str, by: str, rank: float | None = None) -> dict:
        name = _name(name, "section")
        count = self.db.one(
            "SELECT count(*) AS n, max(rank) AS top FROM sections WHERE project_id = ?", (p["id"],)
        )
        if count["n"] >= MAX_SECTIONS:
            raise TrackerError(f"A list can have at most {MAX_SECTIONS} sections.")
        sid = new_id()
        rank = rank if rank is not None else (count["top"] or 0) + 1
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO sections (id, project_id, name, rank, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (sid, p["id"], name, rank, by, time.time()),
            )
        self.t._changed("project", "changed", p, by)
        return self.section(sid)

    def create_section(self, project_ref: str, name: str, after: str | None = None,
                       by: str = "you") -> dict:  # fmt: skip
        p = self.t.project(project_ref, "editor")
        name = _name(name, "section")
        if any(squash(s["name"]) == squash(name) for s in self.sections(p["id"])):
            raise TrackerError(f'{p["name"]} already has a section "{name}".')
        s = self._insert_section(p, name, by)
        if after is not None:
            self.move_section(s["id"], after or None, by=by)
        return self.section(s["id"])

    def update_section(self, ref: str, fields: dict, by: str = "you") -> dict:
        s = self.section(ref)
        p = self.t.project(s["project_id"], "editor")
        change: dict = {}
        if fields.get("name") is not None:
            name = _name(fields["name"], "section")
            if any(squash(x["name"]) == squash(name) and x["id"] != s["id"]
                   for x in self.sections(p["id"])):  # fmt: skip
                raise TrackerError(f'{p["name"]} already has a section "{name}".')
            change["name"] = name
        if fields.get("archived") is not None:
            change["archived_at"] = time.time() if fields["archived"] else None
        with self.db.connect() as conn:
            for col, value in change.items():
                sql = {"name": "UPDATE sections SET name = ? WHERE id = ?",
                       "archived_at": "UPDATE sections SET archived_at = ? "
                                      "WHERE id = ?"}[col]  # fmt: skip
                conn.execute(sql, (value, s["id"]))
        if "after" in fields or fields.get("position"):
            self.move_section(s["id"], fields.get("after") or None, fields.get("position"), by)
        self.t._changed("project", "changed", p, by)
        return self.section(s["id"])

    def move_section(self, ref: str, after: str | None = None, position: str | None = None,
                     by: str = "you") -> list[dict]:  # fmt: skip
        s = self.section(ref)
        p = self.t.project(s["project_id"], "editor")
        ids = [x["id"] for x in self.sections(p["id"])]
        anchor = self.find_section(p, after) if after else None
        order = self._place(ids, s["id"], anchor,
                            position if anchor or position == "last" else "first")  # fmt: skip
        with self.db.connect() as conn:
            for n, sid in enumerate(order):
                conn.execute("UPDATE sections SET rank = ? WHERE id = ?", (n, sid))
        self.t._changed("project", "changed", p, by)
        return self.sections(p["id"])

    def delete_section(self, ref: str, by: str = "you") -> dict:
        """Removes the heading; its tasks stay in the list, without a section."""
        s = self.section(ref)
        p = self.t.project(s["project_id"], "editor")
        with self.db.connect() as conn:
            conn.execute("UPDATE tasks SET section_id = NULL WHERE section_id = ?", (s["id"],))
            conn.execute("DELETE FROM sections WHERE id = ?", (s["id"],))
        self.t._changed("project", "changed", p, by)
        return s

    def waiting(self) -> list[dict]:
        """What still waits in your Inbox (AMY-93): open top-level tasks there with no due or
        start date, not parked for someday and not in your own Today. The sidebar number, the
        Triage queue and Amy's triage_inbox all use this one rule; the Inbox list still shows
        every task in it."""
        inbox = self.t.default_project()
        me = self.t.me()
        with self.db.connect() as conn:
            planned = {r[0] for r in conn.execute(
                "SELECT task_id FROM task_plans WHERE username = ?", (me,))}  # fmt: skip
        ts = self.t.list_tasks(project=inbox, include_done=False, limit=5000)
        return [t for t in ts if not t["parent_id"] and not t["due"] and not t["start"]
                and not t["someday"] and t["id"] not in planned]  # fmt: skip

    def suggest(self, refs: list[str], limit: int = 3) -> list[dict]:
        """For each task, the lists, projects and sections its words have been seen in most."""
        inbox = self.t.default_project().upper()
        places = [p for p in self.t.projects() if p["key"].upper() != inbox]
        docs: dict[tuple[str, str | None], Counter] = {}
        for p in places:
            names = {s["id"]: s["name"] for s in self.sections(p["id"], archived=False)}
            base = docs.setdefault((p["id"], None), Counter())
            for w in words(p["name"]):
                base[w] += 3
            for sid, name in names.items():
                for w in words(name):
                    docs.setdefault((p["id"], sid), Counter())[w] += 3
            for t in self.db.find_tasks(["t.project_id = ?"], [p["id"]], "t.updated_at DESC", 400):
                ws = words(t["title"])
                base.update(ws)
                if t.get("section_id") in names:
                    docs.setdefault((p["id"], t["section_id"]), Counter()).update(ws)
        seen_in = Counter(w for c in docs.values() for w in c)
        idf = {w: math.log(1 + len(docs) / n) for w, n in seen_in.items()}
        by_id = {p["id"]: p for p in places}
        out = []
        for ref in refs[:200]:
            try:
                t = self.t.task(ref)
            except TrackerError:
                continue
            ws = words(t["title"])
            scores: list[tuple[float, tuple[str, str | None], list[str]]] = []
            for place, counts in docs.items():
                hit = [w for w in ws if counts.get(w)]
                if hit:
                    score = sum(idf[w] * (1 + math.log(counts[w])) for w in hit)
                    scores.append((score, place, hit))
            scores.sort(key=lambda x: (-round(x[0], 6), x[1][1] is None))
            picks, used = [], set()
            for score, (pid, sid), hit in scores:
                if pid == t["project_id"] or pid in used:
                    continue
                used.add(pid)
                p = by_id[pid]
                section = next((s["name"] for s in self.sections(pid, archived=False)
                                if s["id"] == sid), None) if sid else None  # fmt: skip
                where = f"{p['name']}" + (f" › {section}" if section else "")
                reason = f'"{", ".join(hit[:3])}" — like other tasks in {where}'
                picks.append({"project": p["key"], "project_name": p["name"], "section": section,
                              "score": round(score, 2), "reason": reason})  # fmt: skip
                if len(picks) >= limit:
                    break
            out.append({"key": t["key"], "title": t["title"], "suggestions": picks})
        return out
