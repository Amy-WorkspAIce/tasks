"""Many new tasks in one call (AMY-250), for loading a board: ``POST /api/tasks/batch`` and
Amy's ``create_tasks`` tool.

Each item is a task's fields plus, optionally:

- ``ref``: a name of your own for it in this call, so other items can point to it;
- ``project``: where it goes (else the call's ``project``, else your own list);
- ``parent``: a ``ref`` from the same call, the key another item will get (``WEB-1``), or an
  existing task's key, in the same project (an epic's stories, a story's subtasks);
- ``section``: a section by name, made if it isn't there yet;
- ``relations``: ``[{"relation": "blocks", "task": <ref or key>}]``;
- ``sprint``: a sprint by name (the same as ``sprint_id``).

Everything is checked first, and every problem is reported at once with the item it's about.
``dry_run`` stops there and shows the keys the tasks would get. Otherwise nothing is saved
unless every item is fine, and then all of it is saved in one transaction; open pages,
webhooks and automations hear about each task after that.
"""

import datetime as dt
import time

from app import recur
from app.service import EDITABLE, RELATIONS, Tracker, TrackerError

MAX_BATCH = 500
ITEM_KEYS = {"ref", "project", "parent", "section", "relations", "sprint"}


class _Problems:
    def __init__(self, items: list):
        self.items = items
        self.found: list[dict] = []

    def add(self, i: int, why: str) -> None:
        item = self.items[i] if isinstance(self.items[i], dict) else {}
        self.found.append({"index": i, "ref": item.get("ref"), "title": item.get("title"),
                           "error": why})  # fmt: skip


def create_many(t: Tracker, items, by: str = "you", client: str | None = None,
                dry_run: bool = False, project: str | None = None) -> dict:  # fmt: skip
    if not isinstance(items, list) or not items:
        raise TrackerError('Give tasks as a list: [{"title": "Draft the plan"}].')
    if len(items) > MAX_BATCH:
        raise TrackerError(f"At most {MAX_BATCH} tasks in one call; this has {len(items)}.")
    problems = _Problems(items)
    refs: dict[str, int] = {}
    for i, raw in enumerate(items):
        ref = str(raw.get("ref") or "").strip() if isinstance(raw, dict) else ""
        if not ref:
            continue
        if ref in refs:
            problems.add(i, f'The ref "{ref}" is used twice (also item {refs[ref] + 1}).')
        else:
            refs[ref] = i
    plans = {i: plan for i, raw in enumerate(items)
             if (plan := _check(t, i, raw, project, problems)) is not None}  # fmt: skip
    numbers = t.db.next_numbers({p["project"]["id"] for p in plans.values()})
    keys: dict[str, int] = {}
    for i in sorted(plans):
        p = plans[i]
        p["number"] = numbers[p["project"]["id"]]
        numbers[p["project"]["id"]] += 1
        p["key"] = f"{p['project']['key']}-{p['number']}"
        keys[p["key"]] = i
    for i in sorted(plans):
        _link_up(t, i, plans, refs, keys, problems)
    for i in sorted(plans):
        _check_tree(i, plans, problems)
    if problems.found:
        found = sorted(problems.found, key=lambda x: x["index"])
        return {"ok": False, "dry_run": dry_run, "saved": False, "problems": found, "tasks": []}
    ready = [plans[i] for i in sorted(plans)]
    if dry_run:
        return {"ok": True, "dry_run": True, "saved": False, "problems": [],
                "tasks": [_summary(p, plans) for p in ready]}  # fmt: skip
    return _save(t, ready, plans, by, client)


def _save(t: Tracker, ready: list[dict], plans: dict, by: str, client: str | None) -> dict:
    for p in ready:
        if p["section"] is not None:
            p["fields"]["section_id"] = t.organize.find_section(
                p["project"], p["section"], create=True, by=by
            )
    parents_first = sorted(enumerate(ready), key=lambda x: _depth(x[1], plans))
    for _, p in parents_first:
        if "section_id" in p["fields"]:
            continue
        if p["parent"] is not None:
            p["fields"]["section_id"] = plans[p["parent"]]["fields"].get("section_id")
        elif p["parent_id"]:
            p["fields"]["section_id"] = (t.db.task(p["parent_id"]) or {}).get("section_id")
    rows = [{"slot": p["index"], "project_id": p["project"]["id"], "number": p["number"],
             "rank_offset": pos - len(ready), "fields": dict(p["fields"]),
             "parent_slot": p["parent"], "parent_id": p["parent_id"]}
            for pos, p in parents_first]  # fmt: skip
    relations = []
    for p in ready:
        me = ("slot", p["index"])
        for rel, slot, other_id in p["relations"]:
            kind, direction = RELATIONS[rel]
            other = ("slot", slot) if slot is not None else ("id", other_id)
            relations.append((me, kind, other) if direction == 1 else (other, kind, me))
    made = t.db.insert_tasks(rows, relations, by)
    ids = dict(zip(sorted(plans), made, strict=True))
    tasks = {i: t.db.task(tid) for i, tid in ids.items()}
    for i in sorted(tasks):
        if tasks[i]:
            t._changed("task", "created", tasks[i], by, client)
    for p in ready:
        task = tasks[p["index"]]
        for rel, slot, other_id in p["relations"]:
            other = tasks[slot] if slot is not None else t.db.task(other_id)
            if task and other:
                link = {"relation": rel, "task": task["key"], "other": other["key"]}
                t._changed("task", "changed", task, by, client, types=["task.linked"],
                           extra={"link": link})  # fmt: skip
    out = [_summary(p, plans) | {"id": ids[p["index"]], "key": (tasks[p["index"]] or p)["key"]}
           for p in ready]  # fmt: skip
    return {"ok": True, "dry_run": False, "saved": True, "problems": [], "tasks": out}


def _check(t: Tracker, i: int, raw, default: str | None, problems: _Problems) -> dict | None:
    if not isinstance(raw, dict):
        problems.add(i, "Each task is an object with at least a title.")
        return None
    unknown = sorted(k for k in raw if k not in EDITABLE and k not in ITEM_KEYS)
    if unknown:
        problems.add(i, f"Unknown field(s): {', '.join(unknown)}.")
    try:
        p = t.project(str(raw.get("project") or default or t.default_project()), "editor")
    except TrackerError as exc:
        problems.add(i, str(exc))
        return None
    later = ("parent_id", "section_id")
    fields = {k: v for k, v in raw.items() if k in EDITABLE and k not in later}
    if "sprint" in raw and "sprint_id" not in raw:
        fields["sprint_id"] = raw["sprint"]
    try:
        clean = t._clean(p, {"type": "task", "priority": "none", **fields})
        if "title" not in clean:
            raise TrackerError("A task needs a title.")
        clean.setdefault("status", p["statuses"][0]["id"])
        if clean.get("repeat") and not clean.get("due"):
            clean["due"] = recur.first_due(clean["repeat"], dt.date.today()).isoformat()
        if t.category(p, clean["status"]) == "done":
            clean["done_at"] = time.time()
    except TrackerError as exc:
        problems.add(i, str(exc))
        return None
    section = str(raw.get("section", raw.get("section_id")) or "").strip() or None
    rels = raw.get("relations") or []
    if not isinstance(rels, list):
        problems.add(i, 'relations is a list: [{"relation": "blocks", "task": "<ref or key>"}].')
        rels = []
    return {"index": i, "ref": str(raw.get("ref") or "").strip() or None, "project": p,
            "fields": clean, "parent_raw": raw.get("parent", raw.get("parent_id")),
            "parent": None, "parent_id": None, "relations_raw": rels, "relations": [],
            "section": section}  # fmt: skip


def _in_call(name: str, refs: dict, keys: dict) -> int | None:
    if name in refs:
        return refs[name]
    return keys.get(name.upper())


def _link_up(t: Tracker, i: int, plans: dict, refs: dict, keys: dict, problems: _Problems) -> None:
    """Point the item's parent and relations at other items in the call, or existing tasks."""
    p = plans[i]
    name = str(p["parent_raw"] or "").strip()
    if name:
        slot = _in_call(name, refs, keys)
        if slot is None:
            par = t.db.task(name)
            if par is None or par["project_id"] != p["project"]["id"] or par.get("deleted_at"):
                where = p["project"]["key"]
                problems.add(i, f'No task or ref "{name}" in {where} to put this under.')
            else:
                p["parent_id"], p["parent_key"] = par["id"], par.get("key")
        elif slot not in plans:
            problems.add(i, f'Its parent "{name}" has a problem of its own.')
        elif slot == i:
            problems.add(i, "A task can't be under itself.")
        elif plans[slot]["project"]["id"] != p["project"]["id"]:
            problems.add(i, f'Its parent "{name}" is in {plans[slot]["project"]["key"]}, '
                            f"not {p['project']['key']}.")  # fmt: skip
        else:
            p["parent"] = slot
    for r in p["relations_raw"]:
        if not isinstance(r, dict):
            problems.add(i, 'A relation is {"relation": "blocks", "task": "<ref or key>"}.')
            continue
        rel = str(r.get("relation") or "").lower().replace(" ", "_")
        rel = rel.replace("relates_to", "relates")
        target = str(r.get("task") or "").strip()
        if rel not in RELATIONS:
            problems.add(i, "relation is one of: blocks, blocked_by, duplicates, duplicated_by, "
                            "relates.")  # fmt: skip
            continue
        slot = _in_call(target, refs, keys)
        if slot is None:
            try:
                other = t.task(target)
            except TrackerError:
                problems.add(i, f'No task or ref "{target}" to link to.')
                continue
            p["relations"].append((rel, None, other["id"]))
        elif slot == i:
            problems.add(i, "A task can't be linked to itself.")
        elif slot not in plans:
            problems.add(i, f'It links to "{target}", which has a problem of its own.')
        else:
            p["relations"].append((rel, slot, None))


def _check_tree(i: int, plans: dict, problems: _Problems) -> None:
    """Parents named in the call mustn't go round in a loop."""
    seen = {i}
    cur = plans[i]
    while cur["parent"] is not None:
        if cur["parent"] in seen:
            problems.add(i, "Its parents go round in a loop.")
            return
        seen.add(cur["parent"])
        cur = plans[cur["parent"]]


def _depth(p: dict, plans: dict) -> int:
    n, cur = 0, p
    while cur["parent"] is not None and n <= len(plans):
        cur = plans[cur["parent"]]
        n += 1
    return n


def _summary(p: dict, plans: dict) -> dict:
    parent = plans[p["parent"]]["key"] if p["parent"] is not None else p.get("parent_key")
    return {"index": p["index"], "ref": p["ref"], "key": p.get("key"),
            "title": p["fields"].get("title"), "project": p["project"]["key"],
            "type": p["fields"].get("type"), "parent": parent}  # fmt: skip
