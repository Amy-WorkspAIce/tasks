"""Amy's tools for Tasks (served over MCP at /mcp).

Tasks are addressed by key (WEB-12), projects by key (WEB), notes by title or id. Results are
compact lines Amy can scan; errors say how to fix the call. Changes are made as "amy", so the
activity log and the UI show what Amy did; only deleting asks first.
"""

import datetime as dt
import time

from amy_common.files import FileError, sort_rows
from amy_common.identity import AccessError
from amy_common.mcp import McpTool, ToolFailed

from app import batch, recur, timeline
from app.file_api import pinned_first
from app.service import PRIORITIES, TYPES, Tracker, TrackerError

INSTRUCTIONS = (
    "The user's tasks and notes: a to-do list and a Jira-style tracker in one. Projects (keys "
    "like WEB) hold tasks (keys like WEB-12) that move through statuses on a board, with "
    "priority, assignee, due date, labels, checklists, subtasks, comments and sprints. 'ME' "
    "is the user's personal to-do project. Start with my_day for what's due, list_tasks to "
    "find work, get_task for details. Assign tasks to 'me' (the user) or 'amy' (you). Notes "
    "are Markdown pages, optionally in a project; mention task keys in them to link tasks. "
    "Tasks can repeat, carry reminders, links to documents, custom fields, and time logs, and "
    "can block each other. attach_file puts a picture or file on a task; show pictures inside "
    "a description or comment with ![caption](attachment:<id>). recent_activity shows what changed (pass after= to catch up); "
    "watch subscribes the user or you to a task or project, and notifications reads what came in. "
    "People with hub accounts can be assignees (by username); share gives them a project, "
    "task or note as viewer or editor."
)

TASK = {"type": "string", "description": "The task's key, like WEB-12"}
PROJECT = {"type": "string", "description": "Project key, like WEB"}
SORT = {"type": "string", "enum": ["", "due", "priority", "created", "updated", "title", "blocked"]}
GROUP = {"type": "string", "enum": ["", "list", "due", "assignee", "priority"]}
NOTE = {"type": "string", "description": "The note's title or id"}
FIELDS = {
    "title": {"type": "string"},
    "description": {"type": "string", "description": "Markdown"},
    "type": {
        "type": "string",
        "enum": list(TYPES),
        "description": "milestone: a single date (its due) shown as a diamond on the timeline",
    },
    "status": {"type": "string", "description": "A status name of the project, like In progress"},
    "priority": {"type": "string", "enum": list(PRIORITIES)},
    "assignee": {
        "type": "string",
        "description": "'me' (the user), 'amy' (you), a name, or '' for nobody",
    },
    "labels": {"type": "array", "items": {"type": "string"}},
    "due": {"type": "string", "description": "YYYY-MM-DD, or '' to clear"},
    "start": {
        "type": "string",
        "description": "When to begin, YYYY-MM-DD ('' clears). Until then "
        "it stays off the user's day; the timeline draws it from start to due.",
    },
    "someday": {"type": "boolean", "description": "Park it without a date (true) or bring it back"},
    "estimate": {"type": "number", "description": "Story points or hours"},
    "blocked_reason": {
        "type": "string",
        "description": "What it's waiting on, when that isn't another task (e.g. 'Waiting on the "
        "vendor'); '' unblocks it. For another task, use link_tasks with blocked_by instead.",
    },
    "sprint": {"type": "string", "description": "Sprint name or id, or 'backlog'"},
    "section": {
        "type": "string",
        "description": "A section (heading) in the list or project, by name, like 'Dairy'; it's "
        "made if it isn't there yet; '' takes the task out of its section",
    },
    "parent": {
        "type": "string",
        "description": "Key of the task (or epic) this belongs under, or ''",
    },
    "repeat": {
        "type": "string",
        "description": "Make it recur: daily, weekdays, every monday, every 2 weeks, every month on "
        "the 1st, yearly, every 3 days after done; '' stops it. Finishing it creates the next one.",
    },
    "remind_at": {"type": "string", "description": "YYYY-MM-DDTHH:MM (local time), or '' to clear"},
    "habit": {"type": "boolean", "description": "A repeating task kept as a habit, with a streak"},
    "reminders": {
        "type": "array",
        "description": 'More reminders, replacing the list: {"at": "YYYY-MM-DDTHH:MM"} or '
        '{"before": minutes, "of": "due"|"start"} (1440 = a day; 0 = on the date, at 9:00). '
        "Relative ones move when the dates move. [] clears them.",
        "items": {"type": "object"},
    },
    "custom_fields": {
        "type": "object",
        "description": 'The project\'s custom fields by name, like {"Customer": "Acme"} (\'\' clears one)',
    },
    "links": {
        "type": "array",
        "description": 'Links to documents, sheets, decks or pages: [{"url": "...", "title": "..."}] '
        "(replaces the list)",
        "items": {
            "type": "object",
            "properties": {"url": {"type": "string"}, "title": {"type": "string"}},
        },
    },
}


def _hm(minutes: float) -> str:
    m = int(round(minutes))
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def _ago(ts: float | None) -> str:
    if not ts:
        return ""
    s = max(0, time.time() - ts)
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    return f"{int(s // 86400)} days ago"


def _day(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _span(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min"
    if seconds < 86400:
        return f"{round(seconds / 3600)} h"
    return f"{round(seconds / 86400)} days"


def blocked_for(t: dict) -> str:
    days = timeline.blocked_days(t)
    if days is None:
        return ""
    return " for under a day" if days < 1 else f" for {days} day{'s' if days != 1 else ''}"


def list_order(found: list[dict]) -> list[tuple[dict, int]]:
    """Tasks in the order the List tab shows them: each one followed by its subtasks (indented
    one level deeper), siblings in rank order. Subtasks whose parent isn't in ``found`` stay
    where the rank puts them."""
    ids = {t["id"] for t in found}
    kids: dict[str, list[dict]] = {}
    roots = []
    for t in found:
        if t.get("parent_id") in ids:
            kids.setdefault(t["parent_id"], []).append(t)
        else:
            roots.append(t)
    out: list[tuple[dict, int]] = []

    def walk(t: dict, depth: int) -> None:
        out.append((t, depth))
        for c in kids.get(t["id"], []):
            walk(c, depth + 1)

    for t in roots:
        walk(t, 0)
    return out


def _who(a: str) -> str:
    return {"me": "the user", "amy": "Amy", "you": "the user", "": "nobody"}.get(a, a)


def tools(tracker: Tracker) -> list[McpTool]:
    def _w(a: str) -> str:
        return "the user" if a and a == tracker.me() and a != "me" else _who(a)

    db = tracker.db
    names: dict[str, dict] = {}

    def status_name(t: dict) -> str:
        p = names.get(t["project_id"]) or db.project(t["project_id"])
        names[t["project_id"]] = p
        return next((s["name"] for s in p["statuses"] if s["id"] == t["status"]), t["status"])

    def line(t: dict) -> str:
        bits = [f"{t['key']} [{status_name(t)}]"]
        if t["priority"] not in ("none", ""):
            bits.append(f"!{t['priority']}")
        if t["type"] != "task":
            bits.append(f"({t['type']})")
        bits.append(t["title"])
        extra = []
        if t.get("project_kind") == "list" and t.get("project_name"):
            extra.append(f"in {t['project_name']}")
        if t["assignee"]:
            extra.append(f"@{t['assignee']}")
        if t.get("start") and not t.get("done_at"):
            extra.append(f"starts {t['start']}")
        if t["due"]:
            extra.append(f"due {t['due']}")
        if t.get("someday"):
            extra.append("someday")
        if t["labels"]:
            extra.append(" ".join(f"#{x}" for x in t["labels"]))
        if t["checklist"]:
            extra.append(
                f"checklist {sum(i['done'] for i in t['checklist'])}/{len(t['checklist'])}"
            )
        if t.get("subtasks"):
            extra.append(f"{t['subtasks']} subtasks")
        if t.get("repeat"):
            extra.append(f"repeats {recur.describe(t['repeat'])}")
        if t.get("remind_at") and not t.get("reminded"):
            extra.append(f"reminder {t['remind_at'].replace('T', ' ')}")
        if t.get("reminders"):
            from app.service import reminder_text

            extra.append("reminders " + ", ".join(reminder_text(r) for r in t["reminders"]))
        if t.get("blocked") and not t.get("done_at"):
            reason = t.get("blocked_reason")
            since = blocked_for(t)
            extra.append(f"BLOCKED{since} ({reason})" if reason else f"BLOCKED{since}")
        if t.get("parent_key"):
            extra.append(f"under {t['parent_key']}")
        return " ".join(bits) + (f" — {', '.join(extra)}" if extra else "")

    def fields_of(args: dict) -> dict:
        out = {k: args[k] for k in ("title", "description", "type", "status", "priority",
                                     "assignee", "labels", "due", "start", "someday", "estimate")
               if k in args}  # fmt: skip
        if "sprint" in args:
            out["sprint_id"] = args["sprint"]
        if "parent" in args:
            out["parent_id"] = args["parent"]
        if "section" in args:
            out["section_id"] = args["section"]
        for k in ("repeat", "remind_at", "reminders", "habit", "links", "blocked_reason"):
            if k in args:
                out[k] = args[k]
        if "custom_fields" in args:
            out["custom"] = args["custom_fields"]
        return out

    def run(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except (TrackerError, AccessError) as exc:
            raise ToolFailed(str(exc)) from exc

    async def my_day(args: dict) -> str:
        who = str(args.get("assignee") or "me")
        today = dt.date.today()
        mine = tracker.list_tasks(assignee=who, include_done=False, limit=500)
        unassigned_due = [t for t in tracker.list_tasks(due="today", include_done=False, limit=200)
                          if not t["assignee"]]  # fmt: skip
        overdue = [t for t in mine if t["due"] and t["due"] < today.isoformat()]
        due_today = [t for t in mine if t["due"] == today.isoformat()] + unassigned_due
        week = [
            t
            for t in mine
            if t["due"]
            and today.isoformat() < t["due"] <= (today + dt.timedelta(days=7)).isoformat()
        ]
        doing = [t for t in mine if tracker.category(db.project(t["project_id"]), t["status"]) == "doing"
                 and t not in overdue and t not in due_today]  # fmt: skip
        starting = [t for t in mine if t.get("start") == today.isoformat() and t not in overdue
                    and t not in due_today and t not in doing]  # fmt: skip
        out = [f"Today is {today.isoformat()} ({today.strftime('%A')}). Tasks for {_w(who)}:"]
        for title, items in (("Overdue", overdue), ("Due today", due_today),
                             ("In progress", doing), ("Starting today", starting),
                             ("Due in the next 7 days", week)):  # fmt: skip
            if items:
                out.append(f"\n{title}:")
                out += [
                    f"- {line(t)}"
                    for t in sorted(items, key=lambda t: (t["due"] or "9", t["rank"]))[:40]
                ]
        later = [t for t in mine if t.get("someday") or (t.get("start") or "") > today.isoformat()]
        undated = [t for t in mine if not t["due"] and t not in doing and t not in starting
                   and t not in later]  # fmt: skip
        if undated:
            out.append(f"\nOpen without a date: {len(undated)} (list_tasks shows them).")
        if later:
            out.append(f"Not started yet or someday: {len(later)} (list_tasks available=false).")
        return "\n".join(out) if len(out) > 1 else out[0] + " nothing open."

    async def list_projects(args: dict) -> str:
        ps = tracker.organize.ordered(tracker.projects())
        if not ps:
            return "There are no projects."
        areas = {a["id"]: a["name"] for a in tracker.organize.areas()}
        out = []
        for p in ps:
            open_count = len(tracker.list_tasks(project=p["id"], include_done=False, limit=5000))
            active = next((s for s in db.sprints(p["id"]) if s["state"] == "active"), None)
            statuses = " → ".join(s["name"] for s in p["statuses"])
            if p.get("kind") == "list":
                line_ = f"- {p['key']}: {p['name']} (a list) — {open_count} open"
            else:
                line_ = f"- {p['key']}: {p['name']} — {open_count} open; statuses {statuses}"
            if active:
                line_ += f'; active sprint "{active["name"]}" (ends {active["end"] or "?"})'
            if p.get("area") in areas:
                line_ += f"; in the area {areas[p['area']]}"
            sections = tracker.organize.sections(p["id"], archived=False)
            if sections:
                line_ += "; sections " + ", ".join(s["name"] for s in sections)
            if p.get("fields"):
                line_ += "; custom fields " + ", ".join(
                    f"{f['name']} ({f['type']}"
                    + (f": {'/'.join(f['options'])}" if f.get("options") else "")
                    + ")"
                    for f in p["fields"]
                )
            out.append(line_)
        return "\n".join(out)

    async def create_project(args: dict) -> str:
        kind = str(args.get("kind") or ("list" if args.get("template") else "project"))
        template = str(args.get("template") or "")
        if template:
            run(tracker.smart.template, template)
        p = run(tracker.create_project, str(args.get("key") or ""), str(args.get("name") or ""),
                str(args.get("description") or ""), args.get("statuses"), by="amy",
                kind=kind)  # fmt: skip
        made = run(tracker.smart.fill, p, template, "amy") if template else 0
        if p["kind"] == "list":
            extra = f" with {made} task(s) from the template" if template else ""
            return f"Created the list {p['name']} (key {p['key']}){extra}."
        return f"Created project {p['key']} ({p['name']}), statuses: " + ", ".join(
            s["name"] for s in p["statuses"]
        )

    async def list_automations(args: dict) -> str:
        rules = run(tracker.automations.for_project, str(args.get("project") or ""))
        if not rules:
            return "No automations in this project."
        return "\n".join(
            f"- {r['name']} ({'on' if r['enabled'] else 'off'}, ran {r['runs']} times) id {r['id']}"
            for r in rules
        )

    async def create_automation(args: dict) -> str:
        body = {k: args[k] for k in ("name", "trigger", "conditions", "actions") if k in args}
        r = run(tracker.automations.create, str(args.get("project") or ""), body, "amy")
        if args.get("run_now"):
            done = run(tracker.automations.run_now, r["id"])
            return f'Created automation "{r["name"]}" (id {r["id"]}) and ran it on {done["count"]} task(s).'
        return f'Created automation "{r["name"]}" (id {r["id"]}).'

    async def update_project(args: dict) -> str:
        fields = {
            k: args[k] for k in ("name", "description", "statuses", "board", "kind") if k in args
        }
        p = run(tracker.update_project, str(args.get("project") or ""), fields, by="amy")
        out = f"Updated {'list' if p['kind'] == 'list' else 'project'} {p['key']} ({p['name']})"
        if p.get("board"):
            hidden = [s["name"] for s in p["statuses"] if s["id"] in p["board"].get("hidden", [])]
            out += f"; board default: {p['board']}" + (
                f" (hides {', '.join(hidden)})" if hidden else ""
            )
        return out

    async def list_tasks(args: dict) -> str:
        found = run(tracker.list_tasks, project=args.get("project"), status=args.get("status"),
                    assignee=args.get("assignee"), sprint=args.get("sprint"),
                    query=str(args.get("query") or ""), due=args.get("due"), label=args.get("label"),
                    priority=args.get("priority"), parent=args.get("parent"),
                    include_done=bool(args.get("include_done")), blocked=args.get("blocked"),
                    available=args.get("available"), custom=args.get("custom_fields"),
                    limit=200)  # fmt: skip
        if not found:
            return "No tasks match."
        more = " (first 200; narrow the filters to see the rest)" if len(found) == 200 else ""
        rows = [f"{'  ' * depth}- {line(t)}" for t, depth in list_order(found)]
        return f"{len(found)} task(s) in list order{more}, subtasks indented:\n" + "\n".join(rows)

    async def reorder_task(args: dict) -> str:
        position = str(args.get("position") or "").lower()
        kw: dict = {"before": args.get("before") or None}
        if "parent" in args:
            kw["parent"] = args.get("parent") or None
        if "section" in args:
            kw["section"] = args.get("section") or None
        t = run(tracker.reorder_task, str(args.get("task") or ""), args.get("after") or None,
                position == "last", "amy", None, **kw)  # fmt: skip
        siblings = run(tracker.list_tasks, project=t["project_key"], limit=2000)
        mine = [x for x in siblings if x["parent_id"] == t["parent_id"] and not x["done_at"]]
        where = f"under {t['parent_key']}" if t.get("parent_key") else "at the top level"
        if not mine:
            return f"Moved {t['key']} {where}."
        order = ", ".join(f"{x['key']} {x['title']}" for x in mine[:12])
        return f"Moved {t['key']} {where}. Open tasks there, in order: {order}"

    async def update_tasks(args: dict) -> str:
        keys = [str(k) for k in (args.get("tasks") or []) if str(k).strip()]
        if not keys:
            raise ToolFailed('Give the tasks as a list of keys: ["WEB-12", "WEB-14"].')
        action = str(args.get("action") or "update")
        if action not in ("update", "move", "complete", "reopen"):
            raise ToolFailed("action is update, move, complete or reopen; delete_task deletes.")
        fields = fields_of(args)
        if args.get("project"):
            fields["project"] = args["project"]
        r = run(tracker.bulk, keys, action, fields, "amy", None)
        verb = {"move": "Moved", "complete": "Completed", "reopen": "Reopened",
                "delete": "Deleted"}.get(action, "Updated")  # fmt: skip
        out = [f"{verb} {len(r['done'])} of {len(keys)} task(s)"]
        for d in r["done"][:50]:
            out.append(f"- {d['key']} {d['title']}")
        for f in r["failed"]:
            out.append(f"- {f['key']}: not changed — {f['error']}")
        return "\n".join(out)

    async def arrange_sidebar(args: dict) -> str:
        o = tracker.organize
        project = str(args.get("project") or "")
        area = ...
        if "area" in args:
            name = str(args.get("area") or "").strip()
            if name:
                try:
                    area = o.area(name)["id"]
                except TrackerError:
                    area = run(o.create_area, name)["id"]
            else:
                area = None
        position = str(args.get("position") or "").lower() or None
        run(o.move_project, project, args.get("after") or None, args.get("before") or None,
            position if position in ("first", "last") else None, area)  # fmt: skip
        names = {a["id"]: a["name"] for a in o.areas()}
        groups: dict = {}
        for p in o.ordered(tracker.projects()):
            groups.setdefault(names.get(p["area"]) or "No area", []).append(p["name"])
        return "Done. Your sidebar now:\n" + "\n".join(
            f"- {g}: {', '.join(ns)}" for g, ns in groups.items()
        )

    async def list_sections(args: dict) -> str:
        p = run(tracker.project, str(args.get("project") or ""))
        rows = run(tracker.organize.sections, p["id"])
        if not rows:
            return f"{p['name']} has no sections."
        return f"{p['name']}'s sections, in order:\n" + "\n".join(
            f"- {s['name']} ({s['open']} open)" + (" — archived" if s["archived_at"] else "")
            for s in rows
        )

    async def edit_sections(args: dict) -> str:
        o = tracker.organize
        p = run(tracker.project, str(args.get("project") or ""), "editor")
        action = str(args.get("action") or "add")
        name = str(args.get("name") or "")
        if action == "add":
            s = run(o.create_section, p["id"], name or str(args.get("section") or ""),
                    args.get("after"), "amy")  # fmt: skip
            return f'Added the section "{s["name"]}" to {p["name"]}.'
        sid = run(o.find_section, p, args.get("section"))
        if sid is None:
            raise ToolFailed("Say which section (its name).")
        if action == "rename":
            s = run(o.update_section, sid, {"name": name}, "amy")
            return f'Renamed it to "{s["name"]}".'
        if action in ("archive", "unarchive"):
            run(o.update_section, sid, {"archived": action == "archive"}, "amy")
            return f"{action.title()}d it."
        if action == "move":
            fields = (
                {"after": args.get("after") or ""}
                if args.get("after")
                else {"position": str(args.get("position") or "first")}
            )
            run(o.update_section, sid, fields, "amy")
            return "Moved it: " + ", ".join(s["name"] for s in o.sections(p["id"], archived=False))
        if action == "delete":
            s = run(o.delete_section, sid, "amy")
            return f'Removed the section "{s["name"]}"; its tasks stay in {p["name"]}.'
        raise ToolFailed("action is add, rename, move, archive, unarchive or delete.")

    async def triage_inbox(args: dict) -> str:
        inbox = tracker.default_project()
        ts = sorted(tracker.organize.waiting(), key=lambda x: x["rank"])[:50]
        if not ts:
            return "Nothing waits in the Inbox (tasks there with a date, someday or in Today count as sorted)."
        hints = {
            h["key"]: h["suggestions"] for h in tracker.organize.suggest([t["key"] for t in ts])
        }
        out = [f"{len(ts)} task(s) in the Inbox ({inbox}), with where similar tasks live. "
               "Suggest a place for each and let the user agree before moving them "
               "(update_task with project, and section)."]  # fmt: skip
        for t in ts:
            seen = hints.get(t["key"]) or []
            like = "; ".join(
                f"{h['project_name']}" + (f" › {h['section']}" if h["section"] else "")
                for h in seen) or "nothing similar yet"  # fmt: skip
            out.append(f"- {line(t)} — like: {like}")
        return "\n".join(out)

    smart = tracker.smart

    def items(ts: list[dict], limit: int = 100) -> str:
        more = f" (first {limit})" if len(ts) > limit else ""
        return f"{len(ts)} task(s){more}:\n" + "\n".join(f"- {line(t)}" for t in ts[:limit])

    async def smart_view(args: dict) -> str:
        name = str(args.get("view") or "today")
        v = run(smart.view, name, str(args.get("who") or "me"), int(args.get("days") or 14))
        if name == "today":
            parts = [f"{g['name']}:\n" + "\n".join(f"- {line(t)}" for t in g["tasks"])
                     for g in v["groups"] if g["tasks"]]  # fmt: skip
            return "\n".join(parts) or "Nothing for today."
        if name == "upcoming":
            out = []
            for d in v["days"]:
                for i in d["items"]:
                    what = {"due": "due", "start": "starts", "repeat": "repeats"}[i["kind"]]
                    out.append(f"- {d['date']} {what}: {line(i['task'])}")
            return "\n".join(out) or "Nothing coming up."
        return items(v["tasks"]) if v["tasks"] else f"Nothing in {name}."

    async def find_tasks(args: dict) -> str:
        r = run(smart.find, str(args.get("query") or ""), str(args.get("sort") or ""),
                str(args.get("group") or ""))  # fmt: skip
        head = f"Filter: {r['description']}."
        if not r["tasks"]:
            return head + " No tasks match."
        if r["groups"]:
            by_id = {t["id"]: t for t in r["tasks"]}
            parts = [f"{g['name']}:\n" + "\n".join(f"- {line(by_id[i])}" for i in g["ids"][:50])
                     for g in r["groups"]]  # fmt: skip
            return f"{head} {r['count']} task(s):\n" + "\n".join(parts)
        return head + " " + items(r["tasks"])

    async def save_filter(args: dict) -> str:
        keys = ("name", "query", "color", "pinned", "sort", "group")
        body = {k: args[k] for k in keys if k in args}
        f = run(smart.save_filter, body)
        return f'Saved the filter "{f["name"]}" ({f["description"]}): {f["count"]} task(s) now.'

    async def plan_task(args: dict) -> str:
        day = args.get("day")
        after = args.get("after")
        t = run(smart.plan, str(args.get("task") or ""), str(day) if day else None,
                bool(args.get("evening")), None if after is None else str(after))  # fmt: skip
        if not t["plan"]:
            return f"Took {t['key']} out of your plan."
        part = "this evening" if t["plan"]["evening"] else t["plan"]["day"]
        return f"Planned {t['key']} ({t['title']}) for {part}."

    planner = tracker.planner
    review = tracker.review

    async def arun(coro):
        try:
            return await coro
        except TrackerError as exc:
            raise ToolFailed(str(exc)) from exc

    def block_line(b: dict) -> str:
        what = f"{b['task']} {b['title']}" if b["task"] else b["title"]
        done = " (done)" if b["done"] else ""
        return f"- {b['start']}–{b['end']} {what}{done}"

    async def plan_my_day(args: dict) -> str:
        day = args.get("day")
        s = await arun(planner.suggest(str(day) if day else None))
        if not s["blocks"]:
            return (f"Nothing to fit into {s['day']}: no open tasks for the day, or no free "
                    "time in working hours.")  # fmt: skip
        if args.get("accept"):
            saved = run(planner.accept, s["day"], s["blocks"])
            return f"Put {len(saved)} block(s) on {s['day']}:\n" + "\n".join(
                block_line(b) for b in saved
            )
        out = [f"Suggested plan for {s['day']} (not saved; ask the user, then call again with "
               "accept true, or add_block for single changes):"]  # fmt: skip
        for b in s["blocks"]:
            out.append(f"- {b['start']} for {b['minutes']} min: {b['task']} {b['title']}")
        if s["left_over"]:
            out.append("Didn't fit: " + ", ".join(t["key"] for t in s["left_over"]))
        return "\n".join(out)

    async def list_blocks(args: dict) -> str:
        d = await arun(planner.day(str(args.get("day") or "") or None))
        out = [f"{d['day']}, working hours {d['prefs']['work_start']}–{d['prefs']['work_end']}."]
        if d["events"]:
            out.append("Calendar:")
            for e in d["events"]:
                when = "all day" if e["all_day"] else f"{e['start'][11:]}–{e['end'][11:]}"
                out.append(f"- {when} {e['title']} ({e['source_name']})")
        out.append("Time blocks:" if d["blocks"] else "No time blocks yet.")
        out += [block_line(b) for b in d["blocks"]]
        if d["unscheduled"]:
            out.append(
                "Today's tasks not on the plan: "
                + ", ".join(f"{t['key']} {t['title']}" for t in d["unscheduled"][:20])
            )
        return "\n".join(out)

    async def add_block(args: dict) -> str:
        body = {k: args[k] for k in ("day", "start", "minutes", "task", "title") if k in args}
        b = run(planner.add_block, body)
        return f"Added to {b['day']}: {block_line(b)[2:]}"

    async def week_review(args: dict) -> str:
        r = run(review.current)
        out = [
            f"Weekly review {r['week']}: {r['progress']['done']} of "
            f"{r['progress']['total']} steps done" + (" (finished)." if r["finished"] else ".")
        ]
        for st in r["steps"]:
            mark = "x" if st["done"] else " "
            out.append(f"[{mark}] {st['name']}: {len(st['items'])}")
            for it in st["items"][:10]:
                label = it.get("key") or ""
                name = it.get("title") or it.get("name") or ""
                out.append(f"    - {label} {name}".rstrip())
        rep = r["report"]
        out.append(f"Finished since {rep['since']}: {len(rep['finished'])} task(s).")
        if rep["stats"]:
            st = rep["stats"]
            out.append(f"Week before: {st['week_before']}. Streak: {st['streak']} day(s).")
        return "\n".join(out)

    async def my_progress(args: dict) -> str:
        from app import stats

        p = stats.progress(tracker, int(args.get("days") or 30))
        if not p["enabled"]:
            return ("The user hasn't turned on progress stats (Tasks → Progress). They're "
                    "private and off by default; don't turn them on for them.")  # fmt: skip
        t = p["totals"]
        top = ", ".join(f"{x['name']} {x['count']}" for x in p["by_project"][:5])
        return (f"Finished today {t['today']}, this week {t['this_week']} (last week "
                f"{t['last_week']}), {t['period']} in {len(p['days'])} days "
                f"({t['per_day']}/day). Streak {p['streak']['current']} days, best "
                f"{p['streak']['best']}." + (f" By project: {top}." if top else ""))  # fmt: skip

    async def uncheck_list(args: dict) -> str:
        r = run(smart.uncheck_all, str(args.get("project") or ""), "amy")
        return f"Unchecked {r['reopened']} task(s) in {r['project']}."

    async def list_templates_for_lists(args: dict) -> str:
        out = []
        for x in run(smart.list_templates):
            n = len(x["items"])
            kind = "built in" if x["built_in"] else "saved"
            out.append(f"- {x['id']}: {x['name']} ({kind}, {n} item(s)) {x['description']}".strip())
        return "\n".join(out)

    async def save_list_template(args: dict) -> str:
        x = run(smart.save_list_template, str(args.get("project") or ""),
                str(args.get("name") or ""))  # fmt: skip
        return f'Saved "{x["name"]}" as a list template (id {x["id"]}).'

    async def list_timeline(args: dict) -> str:
        data = run(timeline.timeline, tracker, str(args.get("project") or ""),
                   bool(args.get("include_done")))  # fmt: skip
        dated = [i for i in data["items"] if i["start"] or i["due"]]
        if not dated:
            return f"Nothing in {data['project']['key']} has a start or due date yet."
        dated.sort(key=lambda i: (i["start"] or i["due"], i["due"] or ""))
        keys = {i["id"]: i["key"] for i in data["items"]}
        out = [f"{data['project']['key']} timeline ({len(dated)} dated of {len(data['items'])}):"]
        for i in dated:
            when = (f"{i['due']}" if i["type"] == "milestone" or not i["start"]
                    else f"{i['start']} → {i['due'] or '?'}")  # fmt: skip
            bits = [f"- {when} {i['key']} ({i['type']}) {i['title']} [{i['category']}]"]
            if i["started_at"]:
                bits.append(f"started {_day(i['started_at'])}")
            if i["done_at"]:
                bits.append(f"done {_day(i['done_at'])}")
            out.append(" · ".join(bits))
        if data["links"]:
            out.append("Blocks: " + "; ".join(f"{keys[x['from']]} → {keys[x['to']]}"
                                              for x in data["links"]))  # fmt: skip
        if data["critical"]:
            out.append("Critical path (decides the end date): "
                       + " → ".join(keys[k] for k in reversed(data["critical"])))  # fmt: skip
        slipped = run(timeline.slipped_line, tracker, data["project"]["key"])
        if slipped:
            out.append(slipped)
        return "\n".join(out)

    async def project_overview(args: dict) -> str:
        o = run(tracker.overview.overview, str(args.get("project") or ""))
        c = o["counts"]
        lines = [f"{o['project']['key']} {o['project']['name']}: {c['done']}/{c['total']} done, "
                 f"{c['open']} open, {c['overdue']} overdue, {c['blocked']} blocked, "
                 f"{c['unassigned']} unassigned."]  # fmt: skip
        if o["status"]:
            s = o["status"]
            lines.append(f"Last status: {s['status'].replace('_', ' ')} by {s['author']}.")
        for e in o["epics"][:20]:
            lines.append(f"Epic {e['key']} {e['title']}: {e['done']}/{e['total']}"
                         + (" (late)" if e["late"] else ""))  # fmt: skip
        for m in [m for m in o["milestones"] if not m["done"]][:10]:
            lines.append(f"Milestone {m['key']} {m['title']} due {m['due'] or '?'}"
                         + (" (late)" if m["late"] else ""))  # fmt: skip
        w = o["workload"]
        for r in w["people"][:15]:
            lines.append(f"{r['who'] or 'Unassigned'}: {r['open']} open, {r['overdue']} overdue, "
                         f"by week {'/'.join(map(str, r['weeks']))}, {r['undated']} undated")  # fmt: skip
        return "\n".join(lines)

    async def post_status_update(args: dict) -> str:
        u = run(tracker.overview.post_update, str(args.get("project") or ""),
                str(args.get("status") or ""), str(args.get("body") or ""), "amy")  # fmt: skip
        return f"Posted: {u['status'].replace('_', ' ')}."

    async def portfolio(args: dict) -> str:
        rows = run(tracker.overview.portfolio)
        if not rows:
            return "No projects."
        out = []
        for r in rows:
            s = (r["status"] or "no status").replace("_", " ")
            nxt = r["next_milestone"]
            out.append(f"{r['key']} {r['name']}: {r['done']}/{r['total']} done, {r['overdue']} "
                       f"overdue, {r['blocked']} blocked, {s}"
                       + (f", next milestone {nxt['title']} {nxt['due']}" if nxt else ""))  # fmt: skip
        return "\n".join(out)

    async def habits(args: dict) -> str:
        hs = run(tracker.habits.all)
        if not hs:
            return "No habits yet. Make a repeating task a habit (habit: true) to keep a streak."
        out = []
        for h in hs:
            state = " (missed: overdue)" if h["late"] else ""
            out.append(f"{h['key']} {h['title']}: streak {h['streak']}{state}, best {h['best']}, "
                       f"done {h['done']}, skipped {h['skipped']}, missed {h['missed']}"
                       + (f", next {h['due']}" if h["due"] else ""))  # fmt: skip
        return "\n".join(out)

    async def skip_habit(args: dict) -> str:
        h = run(tracker.habits.finish, str(args.get("task") or ""), "skipped", "amy")
        return f"Skipped. {h['title']} streak stays {h['streak']}; next {h['due'] or 'not set'}."

    async def list_forms(args: dict) -> str:
        forms = run(tracker.templates.forms)
        if not forms:
            return "No forms you can see."
        out = []
        for f in forms:
            who = {"members": "members", "public": "anyone with the link", "off": "off"}[f["mode"]]
            line = f"{f['name']} ({f['project']}, {who}) id {f['id']}"
            if f["link"]:
                line += f", link {f['link']}"
            if f["requests"] is not None:
                line += f", {f['requests']} request(s)"
            if f["files_under"]:
                line += f", files under {f['files_under']}"
            out.append(line)
        return "\n".join(out)

    async def form_requests(args: dict) -> str:
        r = run(tracker.templates.requests, str(args.get("form") or ""))
        if not r["requests"]:
            return f"{r['form']['name']} has received nothing yet."
        lines = [f"{r['form']['name']} ({r['form']['project']}), newest first:"]
        for x in r["requests"]:
            when = dt.datetime.fromtimestamp(x["at"]).strftime("%b %d")
            lines.append(
                f"- {when} from {x['by']}: "
                + ("task deleted" if x["gone"] else f"{x['key']} {x['title']} [{x['status']}]")
            )
        return "\n".join(lines)

    async def flow_stats(args: dict) -> str:
        from app import flow

        f = run(flow.flow, tracker, str(args.get("project") or ""), int(args.get("days") or 90),
                args.get("type"), args.get("label"), None, args.get("epic"),
                args.get("assignee"))  # fmt: skip
        what = " ".join(x for x in (f["filter"]["type"] and f"{f['filter']['type']}s",
                                    f["filter"]["label"] and f"#{f['filter']['label']}",
                                    f["filter"]["epic"] and f"under {f['filter']['epic']}",
                                    f["filter"]["assignee"] and f"for {f['filter']['assignee']}") if x)  # fmt: skip
        head = f"{f['project']['key']} {what or 'tasks'}, last {f['days']} days: "
        keeping = (
            flow.keeping_up_line(f["keeping_up"])
            + " Opened/closed per week: "
            + ", ".join(f"{w['opened']}/{w['closed']}" for w in f["keeping_up"]["weeks"])
        )
        if not f["finished"]:
            return head + f"nothing finished. {f['in_progress']} in progress now.\n" + keeping
        out = [head + f"{f['finished']} finished, {f['in_progress']} in progress now."]
        for name, s in (("Cycle time (started → done)", f["cycle"]),
                        ("Lead time (created → done)", f["lead"])):  # fmt: skip
            if s:
                out.append(f"{name}: average {s['avg']}d, median {s['median']}d, 85% within "
                           f"{s['p85']}d ({s['count']} tasks).")  # fmt: skip
        if len(f["by_type"]) > 1:
            out.append("Cycle time by type: " + "; ".join(
                f"{x['type']} median {x['median']}d, 85% within {x['p85']}d ({x['count']})"
                for x in f["by_type"]))  # fmt: skip
        if f["in_status"]:
            longest = sorted(f["in_status"], key=lambda x: -x["share"])
            out.append("Where time goes: " + ", ".join(
                f"{x['name']} {round(x['share'] * 100)}% (avg {x['avg_days']}d)" for x in longest))  # fmt: skip
        out.append(keeping)
        return "\n".join(out)

    async def save_baseline(args: dict) -> str:
        b = run(timeline.save_baseline, tracker, str(args.get("project") or ""),
                str(args.get("name") or ""), "amy")  # fmt: skip
        return f'Saved baseline "{b["name"]}" with {b["tasks"]} dated task(s).'

    async def get_task(args: dict) -> str:
        t = tracker.detail(run(tracker.task, str(args.get("task") or "")))
        out = [line(t), f"Project {t['project_key']} · created {_ago(t['created_at'])} by "
               f"{_w(t['created_by'])} · updated {_ago(t['updated_at'])} by {_w(t['updated_by'])}"]  # fmt: skip
        h = timeline.history(tracker, t["id"])
        story = [f"created {_day(h['created_at'])}"]
        if h["started_at"]:
            story.append(f"started {_day(h['started_at'])}")
        if h["done_at"]:
            story.append(f"done {_day(h['done_at'])}")
        if h["in_status"]:
            story.append("time in " + ", ".join(f"{x['name']} {_span(x['seconds'])}"
                                                for x in h["in_status"]))  # fmt: skip
        out.append("History: " + "; ".join(story))
        if t["sprint"]:
            out.append(f"Sprint: {t['sprint']['name']} ({t['sprint']['state']})")
        if t["estimate"] is not None:
            out.append(f"Estimate: {t['estimate']:g}")
        if t["parent"]:
            out.append(f"Under: {t['parent']['key']} {t['parent']['title']}")
        if t["repeat"]:
            out.append(f"Repeats {t['repeat_text']}")
        if t["custom"]:
            p = db.project(t["project_id"])
            names = {f["id"]: f["name"] for f in p.get("fields") or []}
            out.append(
                "Fields: " + "; ".join(f"{names.get(k, k)}: {v}" for k, v in t["custom"].items())
            )
        if t["relations"]:
            out.append("Links: " + "; ".join(
                f"{r['relation']} {r['task']['key']} {r['task']['title']}{' (done)' if r['task']['done_at'] else ''}"
                for r in t["relations"]))  # fmt: skip
        if t["links"]:
            out.append(
                "Pages: " + "; ".join(f"{x['title']} ({x['kind']}) {x['url']}" for x in t["links"])
            )
        if t.get("attachments"):
            out.append("Attachments: " + "; ".join(
                f"{a['name']} ({a['mime']}, {max(1, a['size'] // 1024)} KB, by {a['author']}, id {a['id']})"
                for a in t["attachments"]))  # fmt: skip
        if t["minutes"]:
            out.append(f"Time logged: {_hm(t['minutes'])} in {len(t['time_entries'])} entr"
                       f"{'y' if len(t['time_entries']) == 1 else 'ies'}")  # fmt: skip
        if t["description"]:
            out.append(f"\nDescription:\n{t['description']}")
        if t["checklist"]:
            out.append("\nChecklist:")
            out += [
                f"{i + 1}. [{'x' if c['done'] else ' '}] {c['text']}"
                for i, c in enumerate(t["checklist"])
            ]
        if t["children"]:
            out.append("\nSubtasks:")
            out += [
                f"- {c['key']} {c['title']}{' (done)' if c['done_at'] else ''}"
                for c in t["children"]
            ]
        if t["comments"]:
            out.append("\nComments:")
            out += [
                f"- {_w(c['author'])}, {_ago(c['created_at'])}: {c['body']}"
                for c in t["comments"][-20:]
            ]
        return "\n".join(out)

    async def create_tasks(args: dict) -> str:
        items = args.get("tasks")
        if not isinstance(items, list) or not items:
            raise ToolFailed(
                'Give tasks as a list: [{"title": "Draft the plan", "project": "WEB"}].'
            )
        wanted = []
        for item in items:
            if not isinstance(item, dict):
                wanted.append(item)
                continue
            extra = {k: item[k] for k in ("ref", "project", "relations") if k in item}
            wanted.append(fields_of(item) | extra)
        out = run(batch.create_many, tracker, wanted, "amy", None, bool(args.get("dry_run")),
                  args.get("project") or None)  # fmt: skip
        if not out["ok"]:
            lines = [f"- item {p['index'] + 1}"
                     + (f" ({p['ref'] or p['title']})" if p["ref"] or p["title"] else "")
                     + f": {p['error']}" for p in out["problems"]]  # fmt: skip
            raise ToolFailed("Nothing was created. Fix these and try again:\n" + "\n".join(lines))
        if out["dry_run"]:
            return (f"All {len(out['tasks'])} task(s) are fine; nothing was created yet. They would "
                    "be:\n" + "\n".join(f"- {x['key']} {x['title']}" for x in out["tasks"]))  # fmt: skip
        made = [tracker.db.task(x["id"]) for x in out["tasks"]]
        return f"Created {len(made)} task(s):\n" + "\n".join(f"- {line(t)}" for t in made if t)

    async def update_task(args: dict) -> str:
        ref = str(args.get("task") or "")
        t = run(tracker.task, ref)
        fields = fields_of(args)
        checklist = list(t["checklist"])
        if args.get("add_checklist_items"):
            checklist += [{"text": str(x), "done": False} for x in args["add_checklist_items"]]
        for n in args.get("check_items") or []:
            if not isinstance(n, int) or not 1 <= n <= len(checklist):
                raise ToolFailed(
                    f"There's no checklist item {n}; items are numbered 1-{len(checklist)}."
                )
            checklist[n - 1] = {**checklist[n - 1], "done": True}
        for n in args.get("uncheck_items") or []:
            if isinstance(n, int) and 1 <= n <= len(checklist):
                checklist[n - 1] = {**checklist[n - 1], "done": False}
        if checklist != t["checklist"]:
            fields["checklist"] = checklist
        if args.get("project"):
            fields["project"] = args["project"]
        if not fields:
            raise ToolFailed("Say what to change (status, assignee, due, priority, checklist...).")
        old_key = t["key"]
        t = run(tracker.update_task, t["id"], fields, by="amy")
        out = "Updated: " + line(t)
        if t["key"] != old_key:
            out += f"\nMoved from {old_key}; it's now {t['key']} (the old key still finds it)."
        if "start" in fields or "due" in fields:
            moves = run(timeline.push_dependents, tracker, t["id"], dry_run=True)["moves"]
            if moves:
                out += ("\nIt now overlaps tasks it blocks: " + ", ".join(
                    f"{m['key']} (+{m['days']}d)" for m in moves
                ) + ". Ask the user, then push_dependents moves them.")  # fmt: skip
        return out

    async def push_dependents(args: dict) -> str:
        r = run(timeline.push_dependents, tracker, str(args.get("task") or ""), "amy", None,
                bool(args.get("dry_run")))  # fmt: skip
        if not r["moves"] and not r["locked"]:
            return f"Nothing {r['key']} blocks needs to move."
        verb = "Would move" if args.get("dry_run") else "Moved"
        out = [f"{verb} {len(r['moves'])} task(s) so they start after {r['key']} ends:"]
        out += [f"- {m['key']} {m['title']}: {m['was_start'] or m['was_due']} → "
                f"{m['start'] or m['due']} (+{m['days']}d)" for m in r["moves"]]  # fmt: skip
        if r["locked"]:
            out.append("Can't change (no edit access): " + ", ".join(r["locked"]))
        return "\n".join(out)

    async def complete_task(args: dict) -> str:
        t = run(
            tracker.complete,
            str(args.get("task") or ""),
            args.get("done", True) is not False,
            by="amy",
        )
        return "Done: " + line(t) if t["done_at"] else "Reopened: " + line(t)

    async def add_comment(args: dict) -> str:
        t = run(tracker.task, str(args.get("task") or ""))
        run(tracker.comment, t["id"], str(args.get("text") or ""), by="amy")
        return f"Commented on {t['key']}."

    async def attach_file(args: dict) -> str:
        import base64
        import binascii

        from app.attachments import AttachmentError

        if tracker.attachments is None:
            raise ToolFailed("Attachments aren't available.")
        t = run(tracker.task, str(args.get("task") or ""))
        name = str(args.get("name") or "").strip()
        mime = str(args.get("mime") or "").strip() or None
        given = [k for k in ("content_base64", "text", "url") if args.get(k)]
        if len(given) != 1:
            raise ToolFailed("Give exactly one of content_base64, text or url.")
        try:
            if args.get("url"):
                got_name, got_mime, data = await tracker.attachments.fetch(str(args["url"]))
                name, mime = name or got_name, mime or got_mime
            elif args.get("text"):
                data = str(args["text"]).encode()
                name, mime = name or "note.txt", mime or "text/plain"
            else:
                try:
                    data = base64.b64decode(str(args["content_base64"]), validate=True)
                except (binascii.Error, ValueError):
                    raise ToolFailed("content_base64 isn't valid base64.") from None
                if not name:
                    raise ToolFailed("Give the file a name (like screenshot.png).")
            a = await tracker.attachments.add_bytes(t["id"], name, mime, data, "amy")
        except AttachmentError as exc:
            raise ToolFailed(str(exc)) from exc
        tracker._changed("task", "changed", t, "amy", types=["task.attached"],
                         extra={"attachment": {"id": a["id"], "name": a["name"], "size": a["size"]}})  # fmt: skip
        ref = f"{'!' if a['mime'].startswith('image/') else ''}[{a['name']}](attachment:{a['id']})"
        return (f"Attached {a['name']} ({a['mime']}, {max(1, a['size'] // 1024)} KB) to {t['key']}. "
                f"To show it in the description or a comment, write {ref}")  # fmt: skip

    async def list_attachments(args: dict) -> str:
        t = run(tracker.task, str(args.get("task") or ""))
        items = tracker.attachments.list(t["id"]) if tracker.attachments else []
        if not items:
            return f"{t['key']} has no attachments."
        return f"{len(items)} attachment(s) on {t['key']}:\n" + "\n".join(
            f"- {a['name']} ({a['mime']}, {max(1, a['size'] // 1024)} KB, by {_who(a['author'])}, "
            f"{_ago(a['created_at'])}) id {a['id']} → "
            f"{'!' if a['mime'].startswith('image/') else ''}[{a['name']}](attachment:{a['id']})"
            for a in items
        )

    async def delete_task(args: dict) -> str:
        t = run(tracker.delete_task, str(args.get("task") or ""), by="amy")
        return f"Moved {t['key']} to the trash (the user can restore it for 30 days)."

    async def list_sprints(args: dict) -> str:
        p = run(tracker.project, str(args.get("project") or ""))
        ss = db.sprints(p["id"], include_closed=bool(args.get("include_closed")))
        if not ss:
            return f"{p['key']} has no sprints. Create one with create_sprint."
        out = []
        for s in ss:
            tasks = tracker.list_tasks(project=p["id"], sprint=s["id"], limit=5000)
            done = sum(1 for t in tasks if t["done_at"])
            pts = sum(t["estimate"] or 0 for t in tasks)
            dates = f"{s['start'] or '?'} → {s['end'] or '?'}"
            out.append(f"- {s['name']} [{s['state']}] {dates}: {done}/{len(tasks)} done"
                       + (f", {pts:g} points" if pts else "") + (f" — goal: {s['goal']}" if s["goal"] else ""))  # fmt: skip
        return "\n".join(out)

    async def create_sprint(args: dict) -> str:
        s = run(tracker.create_sprint, str(args.get("project") or ""), str(args.get("name") or ""),
                str(args.get("goal") or ""), args.get("start"), args.get("end"), by="amy")  # fmt: skip
        return f'Created sprint "{s["name"]}" (planned). Add tasks with update_task sprint="{s["name"]}".'

    async def update_sprint(args: dict) -> str:
        p = run(tracker.project, str(args.get("project") or ""))
        s = run(tracker.sprint, str(args.get("sprint") or ""), p)
        fields = {k: args[k] for k in ("name", "goal", "start", "end") if k in args}
        action = args.get("action")
        if action == "start":
            fields["state"] = "active"
        elif action == "complete":
            fields["state"] = "closed"
            fields["move_open_to"] = args.get("move_open_to") or "backlog"
        s = run(tracker.update_sprint, s["id"], fields, by="amy")
        return f'Sprint "{s["name"]}" is {s["state"]} ({s["start"] or "?"} → {s["end"] or "?"}).'

    async def list_notes(args: dict) -> str:
        pid = run(tracker.project, args["project"])["id"] if args.get("project") else None
        order = args.get("sort") or None
        found = db.notes(pid, str(args.get("query") or ""), limit=5000 if order else 50)
        try:
            found = pinned_first(sort_rows(found, order, args.get("dir") or None))[:50]
        except FileError as exc:
            raise ToolFailed(str(exc)) from exc
        if not found:
            return "No notes match."
        return "\n".join(
            f'- "{n["title"]}" (id {n["id"]}){" 📌" if n["pinned"] else ""}, updated {_ago(n["updated_at"])} '
            f"by {_w(n['updated_by'])}: {n['preview'][:120].strip()}"
            for n in found
        )

    async def read_note(args: dict) -> str:
        n = run(tracker.note, str(args.get("note") or ""))
        project = db.project(n["project_id"])["key"] if n["project_id"] else "none"
        return (f"# {n['title']}\nId {n['id']} · project {project} · version {n['version']} · updated "
                f"{_ago(n['updated_at'])} by {_w(n['updated_by'])}\n\n{n['body'] or '(empty)'}")  # fmt: skip

    async def create_note(args: dict) -> str:
        n = run(tracker.create_note, str(args.get("title") or ""), str(args.get("body") or ""),
                args.get("project") or None, by="amy")  # fmt: skip
        return f'Created note "{n["title"]}" (id {n["id"]}).'

    async def edit_note(args: dict) -> str:
        n = run(tracker.note, str(args.get("note") or ""))
        body = n["body"]
        if args.get("find") is not None:
            find = str(args["find"])
            count = body.count(find) if find else 0
            if count == 0:
                raise ToolFailed("That text isn't in the note; read it again and copy it exactly.")
            if count > 1 and not args.get("replace_all"):
                raise ToolFailed(f"That text appears {count} times; include more around it.")
            body = body.replace(find, str(args.get("replace") or ""))
        if args.get("body") is not None:
            body = str(args["body"])
        if args.get("append"):
            body = body.rstrip() + ("\n\n" if body.strip() else "") + str(args["append"])
        fields: dict = {}
        if body != n["body"]:
            fields["body"] = body
        for k in ("title", "pinned"):
            if k in args:
                fields[k] = args[k]
        if "project" in args:
            fields["project"] = args["project"] or None
        if not fields:
            raise ToolFailed(
                "Say what to change: find/replace, append, body, title, pinned or project."
            )
        n = run(tracker.update_note, n["id"], fields, by="amy", new_revision=True)
        return f'Saved note "{n["title"]}" (version {n["version"]}).'

    async def delete_note(args: dict) -> str:
        n = run(tracker.delete_note, str(args.get("note") or ""), by="amy")
        return f'Moved note "{n["title"]}" to the trash.'

    async def link_tasks(args: dict) -> str:
        t = run(tracker.link, str(args.get("task") or ""), str(args.get("relation") or ""),
                str(args.get("other") or ""), by="amy")  # fmt: skip
        return f"Linked: {t['key']} {str(args.get('relation')).replace('_', ' ')} {str(args.get('other')).upper()}."

    async def unlink_tasks(args: dict) -> str:
        n = run(tracker.unlink, str(args.get("task") or ""), str(args.get("other") or ""), by="amy")
        if not n:
            raise ToolFailed("Those tasks aren't linked.")
        return f"Removed {n} link(s)."

    async def log_time(args: dict) -> str:
        t = run(tracker.task, str(args.get("task") or ""))
        run(tracker.log_time, t["id"], args.get("minutes"), str(args.get("note") or ""),
            args.get("day"), by="amy")  # fmt: skip
        total = db.task(t["id"])["minutes"]
        return f"Logged {_hm(float(args['minutes']))} on {t['key']} (total {_hm(total)})."

    async def start_timer(args: dict) -> str:
        e = run(tracker.start_timer, str(args.get("task") or ""), by="amy")
        stopped = e.get("stopped")
        note = f" (stopped the timer on {stopped['key']})" if stopped else ""
        return f"Timer running on {e['key']} {e['title']}{note}."

    async def stop_timer(args: dict) -> str:
        e = tracker.stop_timer(by="amy")
        if not e:
            return "No timer is running."
        return f"Stopped the timer on {e['key']}: {_hm(e['minutes'] or 0)}."

    async def sprint_report(args: dict) -> str:
        p = run(tracker.project, str(args.get("project") or ""))
        ref = str(args.get("sprint") or "")
        if not ref:
            active = next((x for x in db.sprints(p["id"]) if x["state"] == "active"), None)
            if active is None:
                raise ToolFailed(f"{p['key']} has no active sprint; name one.")
            ref = active["id"]
        r = run(tracker.sprint_report, ref, p)
        s, unit = r["sprint"], r["unit"]
        days = [d for d in r["days"] if d["remaining"] is not None]
        left = days[-1]["remaining"] if days else r["committed"]
        out = [f"Sprint {s['name']} [{s['state']}] {s['start'] or '?'} → {s['end'] or '?'}"
               + (f" — goal: {s['goal']}" if s["goal"] else ""),
               f"Committed {r['committed']:g} {unit}; {left:g} {unit} remaining"
               + (f"; time logged {_hm(r['minutes'])}" if r["minutes"] else "")]  # fmt: skip
        if days:
            out.append("Burndown (remaining / ideal): " + ", ".join(
                f"{d['date'][5:]} {d['remaining']:g}/{d['ideal']:g}" for d in days))  # fmt: skip
        for title, key in (
            ("Done", "done"),
            ("Not done", "not_done"),
            ("Added after the start", "added"),
        ):
            if r[key]:
                out.append(f"{title}: " + "; ".join(f"{t['key']} {t['title']}" for t in r[key]))
        return "\n".join(out)

    def push():
        if tracker.push is None:
            raise ToolFailed("Activity isn't available.")
        return tracker.push

    def target(ref: str) -> tuple[str, dict]:
        ref = str(ref or "").strip()
        t = db.task(ref)
        if t:
            return "task", t
        p = db.project(ref)
        if p:
            return "project", p
        raise ToolFailed(
            f'No task or project "{ref}". Give a task key (WEB-12) or a project key (WEB).'
        )

    def event_line(e: dict) -> str:
        from app.push import describe

        title, message = describe(e)
        when = e.get("at", "")[:16].replace("T", " ")
        return f"- #{e['id']} {when} UTC [{e['type']}] {title}: {message}"

    async def recent_activity(args: dict) -> str:
        pid = run(tracker.project, args["project"])["id"] if args.get("project") else None
        tid = run(tracker.task, args["task"])["id"] if args.get("task") else None
        types = None
        if args.get("types"):
            from app.push import PushError, clean_patterns

            try:
                types = clean_patterns(args["types"])
            except PushError as exc:
                raise ToolFailed(str(exc)) from exc
        after = int(args["after"]) if args.get("after") is not None else None
        limit = max(1, min(int(args.get("limit") or 30), 100))
        events = push().events(after=after, project_id=pid, task_id=tid, types=types, limit=limit)
        if not events:
            return "Nothing happened" + (" since then." if after is not None else " yet.")
        if after is None:
            events = list(reversed(events))
        return (f"{len(events)} event(s), oldest first (pass after={events[-1]['id']} to see newer ones):\n"
                + "\n".join(event_line(e) for e in events))  # fmt: skip

    async def watch(args: dict) -> str:
        from app.push import PushError

        ttype, item = target(args.get("target"))
        who = str(args.get("watcher") or "me").strip()
        who = tracker.me() if who == "me" else who
        try:
            push().watch(who, ttype, item["id"], args.get("events"))
        except PushError as exc:
            raise ToolFailed(str(exc)) from exc
        name = item.get("key")
        what = "task" if ttype == "task" else "project"
        return f"Changes to {what} {name} by others now notify {_w(who)}."

    async def unwatch(args: dict) -> str:
        ttype, item = target(args.get("target"))
        who = str(args.get("watcher") or "me").strip()
        who = tracker.me() if who == "me" else who
        if not push().unwatch(who, ttype, item["id"]):
            return f"{_w(who).capitalize()} wasn't watching {item.get('key')}."
        return f"Stopped notifications about {item.get('key')} for {_w(who)}."

    async def notifications(args: dict) -> str:
        who = str(args.get("watcher") or "amy").strip()
        who = tracker.me() if who == "me" else who
        items = push().notifications(
            who, unread_only=args.get("unread_only", True) is not False, limit=50
        )
        if args.get("mark_read", True) is not False and items:
            push().mark_read(who, [n["id"] for n in items])
        if not items:
            return f"No new notifications for {_w(who)}."
        return f"{len(items)} notification(s) for {_w(who)}:\n" + "\n".join(
            f"- {n['title']}: {n['message']} ({_ago(n['created_at'])})" for n in items
        )

    async def share(args: dict) -> str:
        from app.access import AccessError

        if tracker.access is None:
            raise ToolFailed("Sharing isn't available.")
        kind = str(args.get("kind") or "").lower()
        ref = str(args.get("item") or "").strip()
        if kind == "note":
            item = run(tracker.note, ref)
            name = f'note "{item["title"]}"'
        else:
            kind, item = target(ref)
            name = f"{kind} {item['key']}"
        role = str(args.get("role") or "viewer").lower()
        role = None if role in ("none", "stop", "remove", "unshare") else role
        try:
            shares = tracker.access.share(kind, item, str(args.get("username") or ""), role)
        except AccessError as exc:
            raise ToolFailed(str(exc)) from exc
        people = ", ".join(
            f"{'everyone' if x['username'] == '*' else x['username']} ({x['role']})" for x in shares
        )
        return f"The {name} is shared with: {people or 'nobody (only its owner)'}."

    async def list_webhooks(args: dict) -> str:
        hooks = push().webhooks()
        if not hooks:
            return "No webhooks yet."
        out = []
        for h in hooks:
            state = "on" if h["active"] else f"off ({h['disabled_reason'] or 'switched off'})"
            scope = []
            if h["project_id"]:
                scope.append(f"project {(db.project(h['project_id']) or {}).get('key', '?')}")
            if h["task_id"]:
                scope.append(f"task {(db.task(h['task_id'], deleted=True) or {}).get('key', '?')}")
            out.append(f"- {h['name']} (id {h['id']}) → {h['url']} · events {', '.join(h['events'])}"
                       + (f" · {', '.join(scope)}" if scope else "") + f" · {state}"
                       + (f" · last answer {h['last_status']}" if h["last_status"] else ""))  # fmt: skip
        return "\n".join(out)

    async def create_webhook(args: dict) -> str:
        from app.push import PushError

        pid = run(tracker.project, args["project"])["id"] if args.get("project") else None
        tid = run(tracker.task, args["task"])["id"] if args.get("task") else None
        try:
            h = push().create_webhook(str(args.get("name") or ""), str(args.get("url") or ""),
                                      args.get("events"), pid, tid)  # fmt: skip
        except PushError as exc:
            raise ToolFailed(str(exc)) from exc
        return (f"Created webhook {h['name']} (id {h['id']}) for {', '.join(h['events'])}. Its signing "
                f"secret is {h['secret']}: the receiver checks X-Amy-Signature with it.")  # fmt: skip

    async def delete_webhook(args: dict) -> str:
        hid = str(args.get("webhook") or "")
        hook = next((h for h in push().webhooks() if hid in (h["id"], h["name"])), None)
        if hook is None:
            raise ToolFailed(f'No webhook "{hid}". list_webhooks shows them.')
        push().delete_webhook(hook["id"])
        return f"Deleted webhook {hook['name']}."

    task_filters = {
        "project": PROJECT, "status": {"type": "string"},
        "assignee": {"type": "string", "description": "me, amy, a name, or none"},
        "sprint": {"type": "string", "description": "Sprint id, 'active' or 'backlog'"},
        "query": {"type": "string", "description": "Words in the title or description, or a key"},
        "due": {"type": "string", "enum": ["overdue", "today", "week", "none"]},
        "label": {"type": "string"}, "priority": {"type": "string", "enum": list(PRIORITIES)},
        "parent": {"type": "string", "description": "Only subtasks of this task or epic"},
        "include_done": {"type": "boolean", "description": "Include finished tasks (default false)"},
        "blocked": {"type": "boolean", "description": "Only blocked (true) or unblocked (false) tasks"},
        "available": {"type": "boolean", "description": "true: only tasks that can be worked on now "
                      "(started, not someday); false: only ones starting later or parked someday"},
        "custom_fields": {"type": "object", "description": "Custom field values to match (needs project)"},
    }  # fmt: skip
    return [
        McpTool("my_day", "My day", "What's overdue, due today, in progress and coming up this week, "
                "for the user (or for 'amy').", my_day,
                {"assignee": {"type": "string", "description": "me (default) or amy"}}, read_only=True),
        McpTool("list_projects", "List projects", "Lists and projects with their keys, statuses, "
                "open task counts and active sprint. A list (groceries, errands) is a plain "
                "to-do list; a project has statuses, a board and sprints.", list_projects,
                read_only=True),
        McpTool("create_project", "Create a list or project", "Create a list (kind list: a plain "
                "to-do list, like Groceries) or a project (kind project, the default: statuses, "
                "board, sprints). statuses default to To do → In progress → In review → Done. "
                "Lists don't need a key; one is made from the name.", create_project,
                {"key": {"type": "string", "description": "2-10 letters/digits, like WEB"},
                 "name": {"type": "string"}, "description": {"type": "string"},
                 "kind": {"type": "string", "enum": ["list", "project"]},
                 "template": {"type": "string", "description": "A list template id from "
                              "list_list_templates, to start the list filled in"},
                 "statuses": {"type": "array", "items": {"type": "string"}}}, ["name"]),
        McpTool("smart_view", "Smart view", "The user's tasks across every list and project: "
                "today (overdue, today, this evening), upcoming (by day, with repeats), anytime "
                "(can start now), someday (parked) or logbook (finished).", smart_view,
                {"view": {"type": "string", "enum": ["today", "upcoming", "anytime", "someday",
                                                     "logbook"]},
                 "who": {"type": "string", "description": "me (default) or amy"},
                 "days": {"type": "integer", "description": "upcoming: how many days (14)"}},
                ["view"], read_only=True),
        McpTool("find_tasks", "Find tasks with a filter", "Tasks matching a filter, across every "
                "list and project. Terms joined by & (and) or | (or), - or 'not' to negate: "
                "due < next week, start >= today, overdue, no date, #home, assigned:me (or @me), "
                "p1-p4 or priority:high, list:groceries (name or key), type:bug, status:\"in "
                "review\", someday, blocked, blocked > 5d (or stuck: blocked 3+ days), repeating, done (finished ones; open only "
                "otherwise), done > last week, and plain words for the title. sort (due, "
                "priority, created, updated, title) and group (list, due, assignee, priority) "
                "(and blocked: longest-blocked first) order and group the results; sort:due or group:list in the query work too.",
                find_tasks, {"query": {"type": "string"}, "sort": SORT, "group": GROUP},
                ["query"], read_only=True),
        McpTool("save_filter", "Save a filter", "Save a filter (same language as find_tasks) "
                "with a name; pinned ones show in the sidebar with a count.", save_filter,
                {"name": {"type": "string"}, "query": {"type": "string"},
                 "color": {"type": "string", "enum": ["magenta", "cyan", "violet", "amber",
                                                      "green", "red"]},
                 "pinned": {"type": "boolean"}, "sort": SORT, "group": GROUP}, ["name", "query"]),
        McpTool("plan_task", "Plan a task for a day", "Put a task in the user's own Today "
                "(day today, tomorrow or a date), in This evening (evening true), or out of "
                "their plan (no day). after (a task key, or \"\" for the top) puts it at that "
                "place in their own order of Today or This evening. Only their view changes.",
                plan_task, {"task": TASK, "day": {"type": "string"}, "evening": {"type": "boolean"},
                            "after": {"type": "string"}}, ["task"]),
        McpTool("plan_my_day", "Plan the user's day in time blocks", "Fit the user's Today "
                "tasks (overdue first, then their own order) into the free time of a day: "
                "working hours minus calendar events and blocks already there. Returns a "
                "suggestion; only with accept true are the blocks saved. Ask first.",
                plan_my_day, {"day": {"type": "string", "description": "today (default), "
                                      "tomorrow or YYYY-MM-DD"},
                              "accept": {"type": "boolean"}}),
        McpTool("list_blocks", "Show a day's plan", "A day's calendar events, time blocks, "
                "and Today's tasks not yet on the plan.", list_blocks,
                {"day": {"type": "string"}}, read_only=True),
        McpTool("add_block", "Add a time block", "Put a task (or a plain title) on the user's "
                "day from a start time (HH:MM). minutes defaults to the task's estimate when "
                "they count estimates in hours, else 30. Also plans the task for that day.",
                add_block, {"day": {"type": "string"}, "start": {"type": "string"},
                            "minutes": {"type": "integer"}, "task": TASK,
                            "title": {"type": "string"}}, ["start"]),
        McpTool("week_review", "The weekly review", "This week's review: each step (Inbox, "
                "overdue, the week ahead, Someday, quiet lists and projects) with its tasks, "
                "and what the user finished in the last 7 days.", week_review, read_only=True),
        McpTool("my_progress", "How the user's week went", "The user's progress stats (done "
                "per day and week, streak, by project), only if they turned them on.",
                my_progress, {"days": {"type": "integer"}}, read_only=True),
        McpTool("uncheck_list", "Uncheck a whole list", "Reopen every finished task in a list "
                "to use it again (groceries, packing).", uncheck_list, {"project": PROJECT},
                ["project"]),
        McpTool("list_list_templates", "List templates for lists", "Built-in and saved list "
                "templates (packing, groceries…) to start new lists from.",
                list_templates_for_lists, read_only=True),
        McpTool("save_list_template", "Save a list as a template", "Keep a list's tasks "
                "(with subtasks, labels, checklists) as a template for new lists.",
                save_list_template, {"project": PROJECT, "name": {"type": "string"}},
                ["project"]),
        McpTool("update_project", "Change a project", "Rename a list or project, turn one into the "
                "other (kind: list or project; nothing is lost), change its statuses, or "
                "set its board's default view (board: {hidden: [column names], group, sort, "
                "done_days, compact, card_hide, blocked_column, hide_empty, hide_empty_columns}). "
                "Each person can still keep their own view.",
                update_project,
                {"project": {"type": "string", "description": "Project key"},
                 "name": {"type": "string"}, "description": {"type": "string"},
                 "kind": {"type": "string", "enum": ["list", "project"]},
                 "statuses": {"type": "array", "items": {"type": "string"}},
                 "board": {"type": "object", "description": "hidden: column names to leave off "
                           "the board (e.g. [\"Done\"]); group: none/epic/assignee/priority/type/"
                           "label; sort: rank/priority/due/created/updated/title; done_days: "
                           "0-365; compact: true/false; card_hide: parts of cards to hide; "
                           "blocked_column: true/false, a Blocked column for blocked tasks; "
                           "hide_empty: hide rows with no card left after filters (default "
                           "true); hide_empty_columns: the same for columns (default false)"}},
                ["project"]),
        McpTool("list_automations", "List automations", "A project's automations: when this "
                "happens to a task, do that.", list_automations, {"project": PROJECT}, ["project"],
                read_only=True),
        McpTool("create_automation", "Create an automation", "Add a rule to a project (owners "
                "and admins). Automations never trigger each other.", create_automation,
                {"project": PROJECT, "name": {"type": "string", "description": "Optional"},
                 "trigger": {"type": "object", "description": "{on: status|created|completed|"
                             "overdue|due_soon|assigned|unassigned|commented|labeled|"
                             "subtasks_done, status: <name> (for status), from_form: true (only "
                             "tasks from a form), days: N (due_soon), to: <name> (assigned), "
                             "label: <label> (labeled); subtasks_done runs on the parent}"},
                 "conditions": {"type": "object", "description": "Optional: {label, type, "
                                "priority, title_has, assignee ('' = nobody), field: <custom "
                                "field name>, field_value}"},
                 "run_now": {"type": "boolean", "description": "Also run it on tasks that "
                             "already match"},
                 "actions": {"type": "array", "items": {"type": "object"}, "description":
                             "1-5 of {do: assign|label|move|priority|comment|follow_up, value}; "
                             "assign 'me' means whoever made the rule, follow_up value is the "
                             "new task's title"}},
                ["project", "trigger", "actions"]),
        McpTool("list_tasks", "Find tasks", "Find tasks by project, status, assignee, sprint, due date, "
                "label, priority or words. Open tasks only unless include_done.", list_tasks,
                task_filters, read_only=True),
        McpTool("reorder_task", "Reorder a task in a list", "Move a task in the list order: "
                "position first or last, or right after / before another task with the same "
                "parent (e.g. 'put milk at the top of groceries', 'move the bill after the "
                "plumber'). parent moves it under another task (or '' for the top level) in the "
                "same change. Its status doesn't change.", reorder_task,
                {"task": TASK, "position": {"type": "string", "enum": ["first", "last"]},
                 "after": {"type": "string", "description": "Key of the task it goes right after"},
                 "before": {"type": "string", "description": "Key of the task it goes right "
                            "before"},
                 "parent": {"type": "string", "description": "Key of the task to put it under, "
                            "or '' for the top level; leave out to keep its parent"},
                 "section": {"type": "string", "description": "Section to put it in (its name; "
                             "'' for none); leave out to keep it"}},
                ["task"]),
        McpTool("update_tasks", "Change many tasks", "One change to several tasks at once: "
                "action update (any task fields; project moves them to another list or project, "
                "keeping their history and comments, under new keys), move (to project), "
                "complete or reopen. Each task is changed on its own; failures are listed.",
                update_tasks,
                {"tasks": {"type": "array", "items": TASK}, "project": PROJECT,
                 "action": {"type": "string", "enum": ["update", "move", "complete", "reopen"]},
                 **{k: v for k, v in FIELDS.items() if k != "title"}},
                ["tasks"]),
        McpTool("arrange_sidebar", "Arrange the sidebar", "Put one of the user's lists or projects "
                "where they want it in their own sidebar (nobody else's changes): first or last, "
                "right after / before another, or into an area like Work or Home (made if it "
                "doesn't exist yet; '' takes it out of its area). E.g. 'put Groceries at the top'.",
                arrange_sidebar,
                {"project": PROJECT, "position": {"type": "string", "enum": ["first", "last"]},
                 "after": PROJECT, "before": PROJECT,
                 "area": {"type": "string", "description": "An area's name"}},
                ["project"]),
        McpTool("list_sections", "List sections", "A list's or project's sections (headings like "
                "Dairy or Produce), in order, with open task counts.", list_sections,
                {"project": PROJECT}, ["project"], read_only=True),
        McpTool("edit_sections", "Change sections", "Add, rename, move, archive, unarchive or "
                "delete a section (a heading) in a list or project. Deleting keeps its tasks. To "
                "put a task in a section, use update_task with section.", edit_sections,
                {"project": PROJECT,
                 "action": {"type": "string", "enum": ["add", "rename", "move", "archive",
                                                       "unarchive", "delete"]},
                 "section": {"type": "string", "description": "The section's current name"},
                 "name": {"type": "string", "description": "The new name (add, rename)"},
                 "after": {"type": "string", "description": "Section it goes right after"},
                 "position": {"type": "string", "enum": ["first", "last"]}},
                ["project", "action"]),
        McpTool("triage_inbox", "Triage the Inbox", "What's in the user's Inbox, and for each task "
                "the lists, projects and sections where similar tasks already are, so you can "
                "suggest where each belongs.", triage_inbox, {}, read_only=True),
        McpTool("push_dependents", "Push what a task blocks", "After a task's dates move later, "
                "move the open tasks it blocks (and theirs, down the chain) just far enough to "
                "start the day after it ends, keeping their length. dry_run only lists the moves.",
                push_dependents, {"task": TASK, "dry_run": {"type": "boolean"}}, ["task"]),
        McpTool("project_overview", "Project overview", "A project's home: progress, epics, "
                "milestones, the latest status and open work per person by week.",
                project_overview, {"project": PROJECT}, ["project"], read_only=True),
        McpTool("post_status_update", "Post a project status update", "Post on_track, at_risk "
                "or off_track with a short Markdown note. Check project_overview first and "
                "confirm the wording with the person before posting.", post_status_update,
                {"project": PROJECT, "status": {"type": "string",
                 "enum": ["on_track", "at_risk", "off_track"]}, "body": {"type": "string"}},
                ["project", "status"]),  # fmt: skip
        McpTool("portfolio", "Portfolio", "Every project with its progress, overdue and blocked "
                "counts, latest status and next milestone.", portfolio, read_only=True),
        McpTool("habits", "Habits and streaks", "The person's habits (repeating tasks kept as "
                "habits): current and best streak, done, skipped and missed, and the next one.",
                habits, read_only=True),
        McpTool("skip_habit", "Skip a habit today", "Skip today's occurrence of a habit: the "
                "streak keeps going and the next one is scheduled. To finish it, complete it.",
                skip_habit, {"task": TASK}, ["task"]),
        McpTool("list_forms", "List intake forms", "Every intake form you can find: ones you can "
                "answer and every form in your projects, with who can use it, its link, how many "
                "requests it got and where its cards go. Use form_requests to see what one received.",
                list_forms, read_only=True),
        McpTool("form_requests", "A form's requests", "The tasks an intake form made, newest "
                "first, with who sent each and its status. form: the id from list_forms.",
                form_requests, {"form": {"type": "string"}}, ["form"], read_only=True),
        McpTool("flow_stats", "Flow stats", "How long work takes in a project: cycle time (started → "
                "done) and lead time (created → done) as average, median and 85th percentile, by "
                "type, where tasks spend their time, and opened vs closed each week (are we keeping "
                "up?). Filter by type (e.g. bug, to answer 'how long do bugs take us?'), label, "
                "epic (everything under it) or assignee ('nobody' for unassigned).", flow_stats,
                {"project": PROJECT, "days": {"type": "integer", "description": "Window (90)"},
                 "type": {"type": "string"}, "label": {"type": "string"},
                 "epic": {"type": "string", "description": "Epic key"},
                 "assignee": {"type": "string"}}, ["project"],
                read_only=True),
        McpTool("save_baseline", "Save a timeline baseline", "Keep every dated task's start and due "
                "in a project as they are now, so the timeline can show what slipped later.",
                save_baseline, {"project": PROJECT, "name": {"type": "string"}}, ["project"]),
        McpTool("list_timeline", "Project timeline", "A project's dated tasks in order: start → due, "
                "milestones, when work really started and finished, what blocks what, the critical "
                "path, and what slipped since the newest baseline.",
                list_timeline, {"project": PROJECT, "include_done": {"type": "boolean"}}, ["project"],
                read_only=True),
        McpTool("get_task", "Read a task", "A task with its description, checklist, subtasks and "
                "comments.", get_task, {"task": TASK}, ["task"], read_only=True),
        McpTool("create_tasks", "Create tasks", "Create one or more tasks, up to 500 at once, all or "
                "nothing (each may name its project; the default is the user's ME list). To load a "
                "board, give items a ref and point parent at another item's ref (an epic's stories, a "
                "story's subtasks); relations link items by ref or key. dry_run checks everything and "
                "lists every problem without creating anything.", create_tasks,
                {"project": PROJECT, "dry_run": {"type": "boolean"},
                 "tasks": {"type": "array", "items": {"type": "object", "properties": {
                     "project": PROJECT, **FIELDS,
                     "ref": {"type": "string", "description": "Your own name for this item, for parent and relations"},
                     "parent": {"type": "string", "description": "A ref from this call, or an existing task's key"},
                     "relations": {"type": "array", "items": {"type": "object", "properties": {
                         "relation": {"type": "string", "enum": ["blocks", "blocked_by", "duplicates", "duplicated_by", "relates"]},
                         "task": {"type": "string", "description": "A ref from this call, or a task key"}},
                         "required": ["relation", "task"]}}},
                     "required": ["title"]}}},
                ["tasks"]),
        McpTool("update_task", "Update a task", "Change a task's fields (status moves it on the board), "
                "or its checklist: add_checklist_items, check_items / uncheck_items (1-based numbers "
                "from get_task). project moves it, with its subtasks, to another list or project: "
                "it keeps its comments and history and gets a new key there (the old one still "
                "works).", update_task,
                {"task": TASK, **FIELDS, "project": PROJECT,
                 "add_checklist_items": {"type": "array", "items": {"type": "string"}},
                 "check_items": {"type": "array", "items": {"type": "integer"}},
                 "uncheck_items": {"type": "array", "items": {"type": "integer"}}},
                ["task"]),
        McpTool("complete_task", "Complete a task", "Mark a task done (done=false reopens it).",
                complete_task, {"task": TASK, "done": {"type": "boolean"}}, ["task"]),
        McpTool("add_comment", "Comment on a task", "Add a comment to a task.", add_comment,
                {"task": TASK, "text": {"type": "string"}}, ["task", "text"]),
        McpTool("attach_file", "Attach a file", "Attach a file to a task: a picture, log or document. "
                "Give exactly one of url (a public http(s) link to download), text (a text file's "
                "contents) or content_base64 (with name). The answer says how to show it inside the "
                "description or a comment: ![caption](attachment:<id>).", attach_file,
                {"task": TASK, "name": {"type": "string", "description": "File name, like screenshot.png"},
                 "url": {"type": "string"}, "text": {"type": "string"},
                 "content_base64": {"type": "string"},
                 "mime": {"type": "string", "description": "Type, like image/png (guessed from the name if left out)"}},
                ["task"]),
        McpTool("list_attachments", "List attachments", "A task's attached files with their ids and the "
                "Markdown that shows each one in a description or comment.", list_attachments,
                {"task": TASK}, ["task"], read_only=True),
        McpTool("delete_task", "Delete a task", "Move a task to the trash.", delete_task,
                {"task": TASK}, ["task"], destructive=True),
        McpTool("list_sprints", "List sprints", "A project's sprints with progress.", list_sprints,
                {"project": PROJECT, "include_closed": {"type": "boolean"}}, ["project"], read_only=True),
        McpTool("create_sprint", "Create a sprint", "Plan a sprint (dates YYYY-MM-DD, optional).",
                create_sprint, {"project": PROJECT, "name": {"type": "string"}, "goal": {"type": "string"},
                                "start": {"type": "string"}, "end": {"type": "string"}}, ["project"]),
        McpTool("update_sprint", "Update a sprint", "Rename or re-date a sprint, start it, or complete "
                "it (unfinished tasks go to the backlog or move_open_to another sprint).", update_sprint,
                {"project": PROJECT, "sprint": {"type": "string", "description": "Name or id"},
                 "action": {"type": "string", "enum": ["start", "complete"]},
                 "move_open_to": {"type": "string"}, "name": {"type": "string"},
                 "goal": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"}},
                ["project", "sprint"]),
        McpTool("list_notes", "Find notes", "Notes, pinned and most recent first (or sorted by name or "
                "by who changed them last, pinned still first), or found by words.",
                list_notes, {"query": {"type": "string"}, "project": PROJECT,
                             "sort": {"type": "string", "enum": ["updated", "name", "updated_by"]},
                             "dir": {"type": "string", "enum": ["asc", "desc"]}},
                read_only=True),
        McpTool("read_note", "Read a note", "A note's Markdown.", read_note, {"note": NOTE}, ["note"],
                read_only=True),
        McpTool("create_note", "Create a note", "Write a Markdown note, optionally in a project.",
                create_note, {"title": {"type": "string"}, "body": {"type": "string"}, "project": PROJECT},
                ["title"]),
        McpTool("edit_note", "Edit a note", "Change a note: find/replace text, append to it, replace "
                "its body, rename, pin, or move it to a project.", edit_note,
                {"note": NOTE, "find": {"type": "string"}, "replace": {"type": "string"},
                 "replace_all": {"type": "boolean"}, "append": {"type": "string"},
                 "body": {"type": "string"}, "title": {"type": "string"}, "pinned": {"type": "boolean"},
                 "project": PROJECT},
                ["note"]),
        McpTool("delete_note", "Delete a note", "Move a note to the trash.", delete_note,
                {"note": NOTE}, ["note"], destructive=True),
        McpTool("link_tasks", "Link tasks", "Record that a task blocks, is blocked by, duplicates, is "
                "duplicated by, or relates to another. Blocked tasks show as BLOCKED until the "
                "blocker is done.", link_tasks,
                {"task": TASK, "relation": {"type": "string", "enum": ["blocks", "blocked_by", "duplicates",
                                                                       "duplicated_by", "relates"]},
                 "other": TASK}, ["task", "relation", "other"]),
        McpTool("unlink_tasks", "Unlink tasks", "Remove the links between two tasks.", unlink_tasks,
                {"task": TASK, "other": TASK}, ["task", "other"]),
        McpTool("log_time", "Log time", "Log time spent on a task.", log_time,
                {"task": TASK, "minutes": {"type": "number"}, "note": {"type": "string"},
                 "day": {"type": "string", "description": "YYYY-MM-DD (default today)"}},
                ["task", "minutes"]),
        McpTool("start_timer", "Start a timer", "Start timing work on a task (stops any other timer).",
                start_timer, {"task": TASK}, ["task"]),
        McpTool("stop_timer", "Stop the timer", "Stop the running timer and log its time.", stop_timer),
        McpTool("sprint_report", "Sprint report", "A sprint's burndown (remaining work per day against "
                "the ideal line), what got done, what didn't, scope added, and time logged. The "
                "active sprint unless one is named.", sprint_report,
                {"project": PROJECT, "sprint": {"type": "string", "description": "Name or id (optional)"}},
                ["project"], read_only=True),
        McpTool("recent_activity", "Recent activity", "What changed lately, as events: who did what "
                "to which task, sprint, note or project. Filter by project, task or event types "
                "(task.*, task.status_changed, sprint.completed...); pass after=<last id> to see only "
                "what's new since you last looked.", recent_activity,
                {"project": PROJECT, "task": TASK,
                 "types": {"type": "array", "items": {"type": "string"}},
                 "after": {"type": "integer", "description": "Only events after this id"},
                 "limit": {"type": "integer", "description": "At most this many (default 30, max 100)"}},
                read_only=True),
        McpTool("watch", "Watch a task or project", "Subscribe someone (the user 'me' by default, or "
                "'amy' for yourself) to a task or a whole project: changes by others become "
                "notifications (and a phone push for the user if ntfy is set up). Optionally only "
                "some event types.", watch,
                {"target": {"type": "string", "description": "Task key (WEB-12) or project key (WEB)"},
                 "watcher": {"type": "string", "description": "me (default) or amy"},
                 "events": {"type": "array", "items": {"type": "string"}}},
                ["target"]),
        McpTool("unwatch", "Stop watching", "Stop notifications about a task or project.", unwatch,
                {"target": {"type": "string"}, "watcher": {"type": "string"}}, ["target"]),
        McpTool("notifications", "Notifications", "Notifications about watched tasks and projects: "
                "yours (watcher 'amy', the default) or the user's ('me'). Marks them read.",
                notifications,
                {"watcher": {"type": "string"}, "unread_only": {"type": "boolean"},
                 "mark_read": {"type": "boolean"}}, read_only=False),
        McpTool("share", "Share", "Share a project, a task or a note with someone who has a hub "
                "account (by username, or 'everyone'), as viewer (read only) or editor; role 'none' "
                "stops sharing. Only for things the user owns; they see it next time they open Tasks.",
                share,
                {"item": {"type": "string", "description": "Project key (WEB), task key (WEB-12) or note title"},
                 "kind": {"type": "string", "enum": ["project", "task", "note"],
                          "description": "Only needed for notes"},
                 "username": {"type": "string"},
                 "role": {"type": "string", "enum": ["viewer", "editor", "none"]}},
                ["item", "username"]),
        McpTool("list_webhooks", "List webhooks", "Webhooks: URLs that get every matching event "
                "POSTed to them as it happens.", list_webhooks, read_only=True),
        McpTool("create_webhook", "Create a webhook", "Send matching events to a URL as they happen "
                "(JSON POST, signed with a secret, retried until accepted). events: types or "
                "patterns, default all; project/task narrow it down.", create_webhook,
                {"url": {"type": "string"}, "name": {"type": "string"},
                 "events": {"type": "array", "items": {"type": "string"}},
                 "project": PROJECT, "task": TASK},
                ["url"]),
        McpTool("delete_webhook", "Delete a webhook", "Stop sending events to a webhook and remove it.",
                delete_webhook, {"webhook": {"type": "string", "description": "Its id or name"}},
                ["webhook"], destructive=True),
    ]  # fmt: skip
