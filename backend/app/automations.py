"""Automations (AMY-111): per-project rules, "when this happens to a task, do that".

A rule has a trigger, optional conditions and up to five actions:

- Triggers: a task moves into a status; a task is created (optionally only from a form); a task
  is completed; a task passes its due date, or its due date is N days away (checked every
  minute, once per task); it's assigned (to anyone or someone) or unassigned; a comment is added;
  a label is added (any, or one); all of a task's subtasks are done (runs on the parent).
- Conditions: label, type, priority, words in the title, assignee, a custom field's value.
- Presets to start from, and "run now" on tasks that already match (AMY-165).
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
TRIGGERS = ("status", "created", "completed", "overdue", "due_soon", "assigned", "unassigned",
            "commented", "labeled", "subtasks_done")  # fmt: skip
RUN_NOW_LIMIT = 500
PRESETS = [
    {"id": "done-unassign", "name": "When done, unassign",
     "trigger": {"on": "completed"}, "actions": [{"do": "assign", "value": ""}]},
    {"id": "form-bugs", "name": "Bugs from a form get #triage and high priority",
     "trigger": {"on": "created", "from_form": True}, "conditions": {"type": "bug"},
     "actions": [{"do": "label", "value": "triage"}, {"do": "priority", "value": "high"}]},
    {"id": "subtasks-review", "name": "When all subtasks are done, move the parent to review",
     "trigger": {"on": "subtasks_done"}, "actions": [{"do": "move", "value": "review"}]},
    {"id": "due-soon-nudge", "name": "A day before it's due, comment a nudge",
     "trigger": {"on": "due_soon", "days": 1},
     "actions": [{"do": "comment", "value": "Due tomorrow."}]},
    {"id": "overdue-urgent", "name": "Overdue tasks become urgent",
     "trigger": {"on": "overdue"}, "actions": [{"do": "priority", "value": "urgent"}]},
    {"id": "assigned-doing", "name": "When someone takes a task, start it",
     "trigger": {"on": "assigned"}, "actions": [{"do": "move", "value": "doing"}]},
]  # fmt: skip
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


def _labels(v) -> list[str]:
    if not v:
        return []
    try:
        got = json.loads(v)
    except (TypeError, ValueError):
        return [x.strip() for x in str(v).split(",") if x.strip()]
    return got if isinstance(got, list) else []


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
        if trig["on"] == "assigned" and trigger.get("to"):
            trig["to"] = str(trigger["to"]).strip().lstrip("@")[:60]
        if trig["on"] == "labeled" and trigger.get("label"):
            trig["label"] = str(trigger["label"]).lower().lstrip("#").strip()[:40]
        if trig["on"] == "due_soon":
            try:
                trig["days"] = int(trigger.get("days") or 1)
            except (TypeError, ValueError) as exc:
                raise TrackerError("trigger.days is a number of days.") from exc
            if not 0 <= trig["days"] <= 60:
                raise TrackerError("trigger.days is 0 to 60.")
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
        if "assignee" in cond_in and cond_in["assignee"] is not None:
            cond["assignee"] = str(cond_in["assignee"]).strip().lstrip("@")[:60]
        if cond_in.get("field"):
            fid = str(cond_in["field"])
            match = next((f for f in p.get("fields") or [] if fid in (f["id"], f["name"])), None)
            if match is None:
                raise TrackerError(f'The project has no custom field "{fid}".')
            cond["field"] = match["id"]
            cond["field_value"] = str(cond_in.get("field_value") or "").strip()[:200]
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
        days = trig.get("days", 1)
        when = {
            "status": f"Moved to {names.get(trig.get('status'), '?')}",
            "created": "Created from a form" if trig.get("from_form") else "Created",
            "completed": "Completed",
            "overdue": "Overdue",
            "due_soon": "On its due date"
            if days == 0
            else f"{days} day{'s' if days != 1 else ''} before due",
            "assigned": f"Assigned to {trig['to']}" if trig.get("to") else "Assigned",
            "unassigned": "Unassigned",
            "commented": "Commented on",
            "labeled": f"Labelled #{trig['label']}" if trig.get("label") else "Labelled",
            "subtasks_done": "All subtasks done",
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
                  by: str, client: str | None, types: list[str] | None = None) -> None:  # fmt: skip
        """Called for every task change (not ones made by automations)."""
        if by == BY:
            return
        events: list[tuple[str, dict]] = []
        fields = {c[0]: c for c in changes}
        if action == "created":
            events.append(("created", {"from_form": client == "form"}))
            if task.get("assignee"):
                events.append(("assigned", {"to": task["assignee"]}))
            for label in task.get("labels") or []:
                events.append(("labeled", {"label": label}))
        elif action == "changed":
            if "status" in fields:
                events.append(("status", {}))
                if extra.get("task.completed"):
                    events.append(("completed", {}))
            if "assignee" in fields:
                new = fields["assignee"][2]
                events.append(("assigned", {"to": new}) if new else ("unassigned", {}))
            if "labels" in fields:
                old, new = fields["labels"][1], fields["labels"][2]
                before = set(old if isinstance(old, list) else _labels(old))
                for label in new if isinstance(new, list) else _labels(new):
                    if label not in before:
                        events.append(("labeled", {"label": label}))
            if types and "task.commented" in types:
                events.append(("commented", {}))
        if not events:
            return
        current = self.db.task(task["id"])
        if current is None:
            return
        rules = self._enabled(task["project_id"])
        for rule in rules:
            trig = rule["trigger"]
            for kind, info in events:
                if trig["on"] != kind:
                    continue
                if kind == "status" and trig.get("status") != current["status"]:
                    continue
                if kind == "created" and trig.get("from_form") and not info.get("from_form"):
                    continue
                if (
                    kind == "assigned"
                    and trig.get("to")
                    and (trig["to"].lower() != str(info.get("to") or "").lower())
                ):
                    continue
                if kind == "labeled" and trig.get("label") and trig["label"] != info.get("label"):
                    continue
                self._run(rule, current)
                break
        if extra.get("task.completed") and current.get("parent_id"):
            self._parent_done(current["parent_id"])

    def _parent_done(self, parent_id: str) -> None:
        parent = self.db.task(parent_id)
        if parent is None or parent.get("done_at"):
            return
        kids = self.db.rows(
            "SELECT done_at FROM tasks WHERE parent_id = ? AND deleted_at IS NULL", (parent_id,)
        )
        if not kids or any(k["done_at"] is None for k in kids):
            return
        for rule in self._enabled(parent["project_id"]):
            if rule["trigger"]["on"] == "subtasks_done":
                self._run(rule, parent)

    def presets(self, project_ref: str | None = None) -> list[dict]:
        """Rules to start from; for a project, only the ones that fit it (its statuses)."""
        if not project_ref:
            return PRESETS
        p = self.t.project(project_ref)
        out = []
        for preset in PRESETS:
            try:
                clean = self._clean(p, preset)
            except TrackerError:
                continue
            out.append({"id": preset["id"], **clean})
        return out

    def candidates(self, rule: dict, today: dt.date | None = None) -> list[dict]:
        """Tasks that already match a rule's trigger and conditions, for "run now"."""
        today_iso = (today or dt.date.today()).isoformat()
        trig = rule["trigger"]
        on = trig["on"]
        rows = self.db.rows(
            "SELECT id FROM tasks WHERE project_id = ? AND deleted_at IS NULL "
            "AND (done_at IS NOT NULL) = ?",
            (rule["project_id"], int(on == "completed")),
        )
        out = []
        for r in rows:
            t = self.db.task(r["id"])
            if t is None or not self._matches(rule["conditions"], t):
                continue
            due = t.get("due")
            ok = {
                "status": lambda t=t: t["status"] == trig.get("status"),
                "overdue": lambda due=due: bool(due and due < today_iso),
                "due_soon": lambda due=due: bool(due and today_iso <= due <= (
                    dt.date.fromisoformat(today_iso) + dt.timedelta(days=trig.get("days", 1))
                ).isoformat()),
                "assigned": lambda t=t: bool(t.get("assignee")) and (
                    not trig.get("to") or t["assignee"].lower() == trig["to"].lower()),
                "unassigned": lambda t=t: not t.get("assignee"),
                "labeled": lambda t=t: bool(t.get("labels")) and (
                    not trig.get("label") or trig["label"] in t["labels"]),
                "subtasks_done": lambda t=t: self._all_kids_done(t["id"]),
            }.get(on, lambda: True)()  # fmt: skip
            if ok:
                out.append(t)
            if len(out) >= RUN_NOW_LIMIT:
                break
        return out

    def _all_kids_done(self, tid: str) -> bool:
        kids = self.db.rows(
            "SELECT done_at FROM tasks WHERE parent_id = ? AND deleted_at IS NULL", (tid,)
        )
        return bool(kids) and all(k["done_at"] is not None for k in kids)

    def run_now(self, aid: str, dry_run: bool = False) -> dict:
        """Run a rule on the tasks that already match it (owners only). dry_run counts them."""
        rule = self.get(aid)
        self._need_owner(self.db.project(rule["project_id"]))
        found = self.candidates(rule)
        if not dry_run:
            for t in found:
                self._run(rule, t)
        return {"count": len(found), "keys": [t["key"] for t in found[:50]], "ran": not dry_run}

    def check_overdue(self, today: dt.date | None = None) -> int:
        """Run "passes its due date" rules once for each overdue open task."""
        today = (today or dt.date.today()).isoformat()
        rows = self.db.rows("SELECT * FROM automations WHERE enabled = 1")
        rules = [r for r in map(self._row, rows) if r["trigger"]["on"] in ("overdue", "due_soon")]
        ran = 0
        for rule in rules:
            if rule["trigger"]["on"] == "overdue":
                lo, hi, op = "", today, "<"
            else:
                lo = today
                hi = (dt.date.fromisoformat(today)
                      + dt.timedelta(days=rule["trigger"].get("days", 1))).isoformat()  # fmt: skip
                op = "<="
            tasks = self.db.rows(
                f"SELECT t.id FROM tasks t WHERE t.project_id = ? AND t.due >= ? AND t.due {op} ? "  # noqa: S608
                "AND t.done_at IS NULL AND t.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM "
                "automation_runs r WHERE r.automation_id = ? AND r.task_id = t.id) LIMIT 200",
                (rule["project_id"], lo, hi, rule["id"]),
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
        if "assignee" in cond and (t.get("assignee") or "").lower() != cond["assignee"].lower():
            return False
        if cond.get("field"):
            have = str((t.get("custom") or {}).get(cond["field"]) or "")
            if have.lower() != cond.get("field_value", "").lower():
                return False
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
