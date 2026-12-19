"""Automations (AMY-111): per-project rules, "when this happens to a task, do that".

A rule has a trigger, optional conditions and up to five actions:

- Triggers: a task moves into a status; a task is created (optionally only from a form); a task
  is completed; a task passes its due date (checked every minute, once per task).
- Conditions: label, type, priority, words in the title.
- Actions: assign, add a label, move to a status, set the priority, comment, create a follow-up
  task (linked to the first).

Changes made by an automation never trigger other automations, so rules can't loop. Each run is
logged with what it did or why it failed. Only the project's owner (or a hub admin) manages
rules, since they act on everyone's tasks.
"""

import datetime as dt
import json
import time

from app.access import SERVICE, _actor, use
from app.db import Database, new_id
from app.service import PRIORITIES, TYPES, Tracker, TrackerError

BY = "automation"
TRIGGERS = ("status", "created", "completed", "overdue")
ACTIONS = ("assign", "label", "move", "priority", "comment", "follow_up")
MAX_RULES = 50
MAX_ACTIONS = 5
RUNS_KEPT = 200

SCHEMA = """
CREATE TABLE IF NOT EXISTS automations (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    trigger TEXT NOT NULL,
    conditions TEXT NOT NULL DEFAULT '{}',
    actions TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    runs INTEGER NOT NULL DEFAULT 0,
    last_run_at REAL
);
CREATE INDEX IF NOT EXISTS automations_by_project ON automations(project_id);
CREATE TABLE IF NOT EXISTS automation_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    automation_id TEXT NOT NULL REFERENCES automations(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL,
    task_key TEXT NOT NULL,
    at REAL NOT NULL,
    ok INTEGER NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS automation_runs_by_rule ON automation_runs(automation_id, at);
"""


class Automations:
    def __init__(self, db: Database, tracker: Tracker):
        self.db = db
        self.t = tracker
        with db.connect() as conn:
            conn.executescript(SCHEMA)

    def _row(self, r: dict) -> dict:
        out = dict(r)
        for f in ("trigger", "conditions", "actions"):
            out[f] = json.loads(out[f])
        out["enabled"] = bool(out["enabled"])
        return out

    def _need_owner(self, p: dict) -> None:
        self.t._need_board_default(p)

    def for_project(self, project_ref: str) -> list[dict]:
        p = self.t.project(project_ref)
        rows = self.db.rows(
            "SELECT * FROM automations WHERE project_id = ? ORDER BY created_at", (p["id"],)
        )
        return [self._row(r) for r in rows]

    def get(self, aid: str) -> dict:
        r = self.db.rows("SELECT * FROM automations WHERE id = ?", (aid,))
        if not r:
            raise TrackerError("No such automation.")
        rule = self._row(r[0])
        self.t.project(rule["project_id"])
        return rule

    def runs(self, aid: str, limit: int = 50) -> list[dict]:
        self.get(aid)
        rows = self.db.rows(
            "SELECT task_key, at, ok, message FROM automation_runs WHERE automation_id = ? "
            "ORDER BY at DESC, id DESC LIMIT ?",
            (aid, max(1, min(limit, RUNS_KEPT))),
        )
        return [{**r, "ok": bool(r["ok"])} for r in rows]

    def create(self, project_ref: str, body: dict, by: str) -> dict:
        p = self.t.project(project_ref, "editor")
        self._need_owner(p)
        if len(self.db.rows("SELECT id FROM automations WHERE project_id = ?", (p["id"],))) >= (
            MAX_RULES
        ):
            raise TrackerError(f"A project can have at most {MAX_RULES} automations.")
        rule = self._clean(p, body)
        aid = new_id()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO automations (id, project_id, name, enabled, trigger, conditions, "
                "actions, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (aid, p["id"], rule["name"], int(rule["enabled"]), json.dumps(rule["trigger"]),
                 json.dumps(rule["conditions"]), json.dumps(rule["actions"]), by, time.time()),
            )  # fmt: skip
        return self.get(aid)

    def update(self, aid: str, body: dict) -> dict:
        rule = self.get(aid)
        p = self.db.project(rule["project_id"])
        self._need_owner(p)
        merged = {k: body.get(k, rule[k]) for k in ("name", "enabled", "trigger", "conditions",
                                                    "actions")}  # fmt: skip
        clean = self._clean(p, merged)
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE automations SET name = ?, enabled = ?, trigger = ?, conditions = ?, "
                "actions = ? WHERE id = ?",
                (clean["name"], int(clean["enabled"]), json.dumps(clean["trigger"]),
                 json.dumps(clean["conditions"]), json.dumps(clean["actions"]), aid),
            )  # fmt: skip
        return self.get(aid)

    def delete(self, aid: str) -> None:
        rule = self.get(aid)
        self._need_owner(self.db.project(rule["project_id"]))
        with self.db.connect() as conn:
            conn.execute("DELETE FROM automations WHERE id = ?", (aid,))

    def _clean(self, p: dict, body: dict) -> dict:
        trigger = body.get("trigger") or {}
        if not isinstance(trigger, dict) or trigger.get("on") not in TRIGGERS:
            raise TrackerError(f"trigger.on is one of: {', '.join(TRIGGERS)}.")
        trig: dict = {"on": trigger["on"]}
        if trig["on"] == "status":
            trig["status"] = self.t.status_id(p, str(trigger.get("status") or ""))
        if trig["on"] == "created" and trigger.get("from_form"):
            trig["from_form"] = True
        cond_in = body.get("conditions") or {}
        if not isinstance(cond_in, dict):
            raise TrackerError('conditions is an object, like {"label": "bug"}.')
        cond: dict = {}
        if cond_in.get("label"):
            cond["label"] = str(cond_in["label"]).lower().lstrip("#").strip()[:40]
        if cond_in.get("type"):
            if cond_in["type"] not in TYPES:
                raise TrackerError(f"conditions.type is one of: {', '.join(TYPES)}.")
            cond["type"] = cond_in["type"]
        if cond_in.get("priority"):
            if cond_in["priority"] not in PRIORITIES:
                raise TrackerError(f"conditions.priority is one of: {', '.join(PRIORITIES)}.")
            cond["priority"] = cond_in["priority"]
        if cond_in.get("title_has"):
            cond["title_has"] = str(cond_in["title_has"]).strip()[:100]
        acts_in = body.get("actions") or []
        if not isinstance(acts_in, list) or not 1 <= len(acts_in) <= MAX_ACTIONS:
            raise TrackerError(f"An automation does 1 to {MAX_ACTIONS} things (actions).")
        acts = [self._action(p, a) for a in acts_in]
        name = " ".join(str(body.get("name") or "").split())[:120] or self.describe(p, trig, acts)
        return {"name": name, "enabled": bool(body.get("enabled", True)), "trigger": trig,
                "conditions": cond, "actions": acts}  # fmt: skip

    def _action(self, p: dict, a) -> dict:
        if not isinstance(a, dict) or a.get("do") not in ACTIONS:
            raise TrackerError(f"Each action's do is one of: {', '.join(ACTIONS)}.")
        do, value = a["do"], a.get("value")
        if do == "assign":
            return {"do": do, "value": str(value or "").strip().lstrip("@")[:60]}
        if do == "label":
            label = str(value or "").lower().lstrip("#").strip()[:40]
            if not label:
                raise TrackerError("Adding a label needs the label.")
            return {"do": do, "value": label}
        if do == "move":
            return {"do": do, "value": self.t.status_id(p, str(value or ""))}
        if do == "priority":
            if value not in PRIORITIES:
                raise TrackerError(f"priority is one of: {', '.join(PRIORITIES)}.")
            return {"do": do, "value": value}
        text = " ".join(str(value or "").split()) if do == "follow_up" else str(value or "").strip()
        if not text:
            raise TrackerError("A comment needs text, and a follow-up needs a title.")
        return {"do": do, "value": text[: 2000 if do == "comment" else 300]}

    def describe(self, p: dict, trig: dict, acts: list[dict]) -> str:
        names = {s["id"]: s["name"] for s in p["statuses"]}
        when = {
            "status": f"Moved to {names.get(trig.get('status'), '?')}",
            "created": "Created from a form" if trig.get("from_form") else "Created",
            "completed": "Completed",
            "overdue": "Overdue",
        }[trig["on"]]
        did = {
            "assign": lambda v: f"assign to {v}" if v else "unassign",
            "label": lambda v: f"add #{v}",
            "move": lambda v: f"move to {names.get(v, v)}",
            "priority": lambda v: f"priority {v}",
            "comment": lambda v: "comment",
            "follow_up": lambda v: f"add “{v[:40]}”",
        }
        return f"{when}: " + ", ".join(did[a["do"]](a["value"]) for a in acts)

    def on_change(self, action: str, task: dict, changes: list[tuple], extra: dict,
                  by: str, client: str | None) -> None:  # fmt: skip
        """Called for every task change (not ones made by automations)."""
        if by == BY:
            return
        if action == "created":
            events = [("created", client == "form")]
        elif action == "changed" and any(c[0] == "status" for c in changes):
            events = [("status", False)]
            if extra.get("task.completed"):
                events.append(("completed", False))
        else:
            return
        rules = [r for r in self._enabled(task["project_id"])]
        if not rules:
            return
        current = self.db.task(task["id"])
        if current is None:
            return
        for rule in rules:
            trig = rule["trigger"]
            for kind, from_form in events:
                if trig["on"] != kind:
                    continue
                if kind == "status" and trig.get("status") != current["status"]:
                    continue
                if kind == "created" and trig.get("from_form") and not from_form:
                    continue
                self._run(rule, current)

    def check_overdue(self, today: dt.date | None = None) -> int:
        """Run "passes its due date" rules once for each overdue open task."""
        today = (today or dt.date.today()).isoformat()
        rows = self.db.rows("SELECT * FROM automations WHERE enabled = 1")
        rules = [r for r in map(self._row, rows) if r["trigger"]["on"] == "overdue"]
        ran = 0
        for rule in rules:
            tasks = self.db.rows(
                "SELECT t.id FROM tasks t WHERE t.project_id = ? AND t.due < ? AND "
                "t.done_at IS NULL AND t.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM "
                "automation_runs r WHERE r.automation_id = ? AND r.task_id = t.id) LIMIT 200",
                (rule["project_id"], today, rule["id"]),
            )
            for row in tasks:
                t = self.db.task(row["id"])
                if t is not None:
                    self._run(rule, t)
                    ran += 1
        return ran

    def _enabled(self, project_id: str) -> list[dict]:
        rows = self.db.rows(
            "SELECT * FROM automations WHERE project_id = ? AND enabled = 1 ORDER BY created_at",
            (project_id,),
        )
        return [self._row(r) for r in rows]

    def _matches(self, cond: dict, t: dict) -> bool:
        if cond.get("label") and cond["label"] not in (t.get("labels") or []):
            return False
        if cond.get("type") and t.get("type") != cond["type"]:
            return False
        if cond.get("priority") and t.get("priority") != cond["priority"]:
            return False
        return not (cond.get("title_has") and cond["title_has"].lower() not in t["title"].lower())

    def _run(self, rule: dict, t: dict) -> None:
        if not self._matches(rule["conditions"], t):
            return
        done: list[str] = []
        ok, message = True, ""
        token = use(SERVICE)
        try:
            for a in rule["actions"]:
                done.append(self._do(a, t, rule))
            message = "; ".join(done)
        except TrackerError as exc:
            ok, message = False, "; ".join([*done, f"failed: {exc}"])
        finally:
            _actor.reset(token)
        now = time.time()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO automation_runs (automation_id, task_id, task_key, at, ok, message) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (rule["id"], t["id"], t["key"], now, int(ok), message[:1000]),
            )
            conn.execute(
                "UPDATE automations SET runs = runs + 1, last_run_at = ? WHERE id = ?",
                (now, rule["id"]),
            )
            conn.execute(
                "DELETE FROM automation_runs WHERE automation_id = ? AND id NOT IN (SELECT id "
                "FROM automation_runs WHERE automation_id = ? ORDER BY id DESC LIMIT ?)",
                (rule["id"], rule["id"], RUNS_KEPT),
            )

    def _do(self, a: dict, t: dict, rule: dict) -> str:
        do, value = a["do"], a["value"]
        if do == "assign":
            who = rule["created_by"] if value.lower() == "me" else value
            self.t.update_task(t["id"], {"assignee": who}, BY)
            return f"assigned to {who}" if who else "unassigned"
        if do == "label":
            current = self.db.task(t["id"])
            if value not in current["labels"]:
                self.t.update_task(t["id"], {"labels": [*current["labels"], value]}, BY)
            return f"added #{value}"
        if do == "move":
            self.t.update_task(t["id"], {"status": value}, BY)
            return "moved"
        if do == "priority":
            self.t.update_task(t["id"], {"priority": value}, BY)
            return f"priority {value}"
        if do == "comment":
            self.t.comment(t["id"], value, BY)
            return "commented"
        p = self.db.project(t["project_id"])
        new = self.t.create_task(p["key"], {"title": value, "assignee": t.get("assignee") or ""},
                                 BY)  # fmt: skip
        self.t.link(new["id"], "relates", t["key"], BY)
        return f"created {new['key']}"
