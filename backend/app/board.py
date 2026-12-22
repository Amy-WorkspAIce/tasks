"""Board settings (AMY-117): which columns a project's board shows, and how.

A project has a default (set by its owner or a hub admin); each person can keep their own,
which wins. Hidden columns only leave the board: their tasks stay in lists, search, Today and
counts. Settings are partial: what a person leaves out comes from the default, and what the
default leaves out from ``DEFAULTS``.

Empty groups (AMY-192): a row (swimlane) with no card left once filters, hidden columns and
the finished-task window are applied is hidden (``hide_empty``, on by default, like My day's
empty sections); a column is hidden by the same rule only if asked (``hide_empty_columns``),
because empty columns are still steps of the workflow and places to drop cards.
"""

GROUPS = ("none", "epic", "assignee", "priority", "type", "label")
SORTS = ("rank", "priority", "due", "created", "updated", "title")
CARD_PARTS = ("epic", "fields", "labels", "type", "priority", "checklist", "subtasks", "points",
              "due", "assignee")  # fmt: skip

DEFAULTS = {
    "hidden": [],
    "group": "none",
    "sort": "rank",
    "done_days": 14,
    "compact": False,
    "card_hide": [],
    "blocked_column": True,
    "hide_empty": True,
    "hide_empty_columns": False,
}


class BoardError(ValueError):
    pass


def clean(settings: dict, statuses: list[dict]) -> dict:
    """Check partial settings; returns only the keys given, cleaned."""
    if not isinstance(settings, dict):
        raise BoardError('Board settings are an object, like {"hidden": ["done"]}.')
    unknown = set(settings) - set(DEFAULTS)
    if unknown:
        raise BoardError(f"Unknown board settings: {', '.join(sorted(unknown))}. "
                         f"Known: {', '.join(DEFAULTS)}.")  # fmt: skip
    out: dict = {}
    if "hidden" in settings:
        ids = {s["id"] for s in statuses}
        names = {s["name"].lower(): s["id"] for s in statuses}
        hidden = []
        for h in settings["hidden"] or []:
            sid = h if h in ids else names.get(str(h).lower())
            if sid is None:
                raise BoardError(
                    f'There is no column "{h}". Columns: {", ".join(s["name"] for s in statuses)}.'
                )
            if sid not in hidden:
                hidden.append(sid)
        if len(hidden) >= len(statuses):
            raise BoardError("Keep at least one column on the board.")
        out["hidden"] = hidden
    if "group" in settings:
        if settings["group"] not in GROUPS:
            raise BoardError(f"Group by one of: {', '.join(GROUPS)}.")
        out["group"] = settings["group"]
    if "sort" in settings:
        if settings["sort"] not in SORTS:
            raise BoardError(f"Sort by one of: {', '.join(SORTS)}.")
        out["sort"] = settings["sort"]
    if "done_days" in settings:
        try:
            days = int(settings["done_days"])
        except (TypeError, ValueError):
            raise BoardError("done_days is a number of days (0-365).") from None
        if not 0 <= days <= 365:
            raise BoardError("done_days is a number of days (0-365).")
        out["done_days"] = days
    if "compact" in settings:
        out["compact"] = bool(settings["compact"])
    for flag in ("blocked_column", "hide_empty", "hide_empty_columns"):
        if flag in settings:
            out[flag] = bool(settings[flag])
    if "card_hide" in settings:
        parts = list(dict.fromkeys(settings["card_hide"] or []))
        bad = [p for p in parts if p not in CARD_PARTS]
        if bad:
            raise BoardError(f"Card parts are: {', '.join(CARD_PARTS)}.")
        out["card_hide"] = parts
    return out


def effective(default: dict, mine: dict | None, statuses: list[dict]) -> dict:
    """What the board shows: mine over the project's default over DEFAULTS (columns that no
    longer exist are dropped)."""
    out = {**DEFAULTS, **(default or {}), **(mine or {})}
    ids = [s["id"] for s in statuses]
    out["hidden"] = [h for h in out["hidden"] if h in ids]
    if len(out["hidden"]) >= len(ids):
        out["hidden"] = []
    return out
