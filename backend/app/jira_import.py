"""Import from Jira (AMY-57): projects, epics, issues, sub-tasks, comments, statuses, links,
sprints and attachments, from Jira Cloud (site address, email and API token) or from a Jira
CSV export ("Export Excel CSV (all fields)").

Each Jira project becomes a new Tasks project with the same statuses. Issues keep their
numbers, so with the same project key PH-12 stays PH-12; whatever the key, the Jira key is
kept as an alias, so "PH-12" (in the API, Amy's tools and /browse/PH-12 links) still opens the
task. Running an import again picks up where it stopped: issues imported before are skipped.

The API token is only held in memory while the import runs; it is never stored.
"""

import asyncio
import csv
import datetime as dt
import io
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from app.db import new_id
from app.jira_text import adf_to_md, wiki_to_md

SCHEMA = """
CREATE TABLE IF NOT EXISTS jira_imports (
    source TEXT NOT NULL,          -- the Jira site's host, or "csv"
    jira_key TEXT NOT NULL,        -- the Jira project key
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    PRIMARY KEY (source, jira_key)
);
"""

ISSUE_KEY = re.compile(r"^([A-Z][A-Z0-9_]*)-(\d+)$")
TYPES = {"epic": "epic", "bug": "bug", "story": "story", "user story": "story"}
PRIORITIES = {
    "highest": "urgent",
    "blocker": "urgent",
    "critical": "urgent",
    "urgent": "urgent",
    "high": "high",
    "major": "high",
    "medium": "medium",
    "normal": "medium",
    "low": "low",
    "minor": "low",
    "lowest": "low",
    "trivial": "low",
}
CATEGORIES = {
    "new": "todo",
    "indeterminate": "doing",
    "done": "done",
    "to do": "todo",
    "in progress": "doing",
}
SPRINT_STATES = {"active": "active", "closed": "closed", "future": "planned"}
MAX_CSV_BYTES = 200 << 20
PAGE = 100


class JiraError(ValueError):
    """Shown to the person importing (HTTP 400)."""


# ---- what an import reads: the same shape from the API and from a CSV export ----


@dataclass
class Issue:
    key: str
    id: str = ""
    title: str = ""
    description: object = None  # ADF (dict) from the API, wiki markup (str) from a CSV
    jira_type: str = "Task"
    status: str = ""
    status_category: str = ""
    priority: str = ""
    assignee: str = ""
    reporter: str = ""
    labels: list = field(default_factory=list)
    due: str | None = None
    estimate: float | None = None
    created: float | None = None
    updated: float | None = None
    resolved: float | None = None
    parent: str = ""  # an issue key, or "id:<issue id>" from a CSV
    links: list = field(default_factory=list)  # [(relation, other key)]
    comments: list = field(default_factory=list)  # [{author, body, created}]
    attachments: list = field(default_factory=list)  # [{name, mime, size, url}]
    sprints: list = field(default_factory=list)  # [{name, state, start, end, goal}]

    @property
    def number(self) -> int:
        m = ISSUE_KEY.match(self.key)
        return int(m[2]) if m else 0


@dataclass
class Project:
    key: str
    name: str
    description: str = ""
    statuses: list = field(default_factory=list)  # [{name, category}] in board order
    issues: list = field(default_factory=list)


def _time(value) -> float | None:
    if not value:
        return None
    v = str(value).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return dt.datetime.strptime(v, fmt).timestamp()
        except ValueError:
            pass
    # CSV exports: "02/Jan/24 3:04 PM" by default, other formats if the site changed them.
    for fmt in (
        "%d/%b/%y %I:%M %p",
        "%d/%b/%Y %I:%M %p",
        "%d/%b/%y %H:%M",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%m/%d/%Y %H:%M",
        "%d.%m.%Y %H:%M",
        "%Y-%m-%d",
    ):
        try:
            return dt.datetime.strptime(v, fmt).timestamp()
        except ValueError:
            pass
    return None


def _day(value) -> str | None:
    if not value:
        return None
    v = str(value).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return v[:10]
    ts = _time(v) or _time(v + " 12:00 AM")
    if ts is None:
        for fmt in ("%d/%b/%y", "%d/%b/%Y"):
            try:
                return dt.datetime.strptime(v, fmt).date().isoformat()
            except ValueError:
                pass
        return None
    return dt.datetime.fromtimestamp(ts).date().isoformat()


def _number(value) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _category(name: str, category: str = "") -> str:
    c = CATEGORIES.get((category or "").strip().lower())
    if c:
        return c
    low = name.strip().lower()
    if low in (
        "done",
        "closed",
        "resolved",
        "complete",
        "completed",
        "finished",
        "won't do",
        "cancelled",
        "canceled",
    ):
        return "done"
    if low in ("to do", "todo", "open", "backlog", "new", "selected for development"):
        return "todo"
    return "doing"


def _relation(link_type: str, outward: bool) -> str:
    """A Jira link type, seen from the issue it's listed on, as a Tasks relation."""
    t = (link_type or "").lower()
    if "block" in t:
        return "blocks" if outward else "blocked_by"
    if "duplicat" in t:
        return "duplicates" if outward else "duplicated_by"
    return "relates"


# ---- Jira Cloud ----


def clean_site(site: str) -> str:
    """https://<name>.atlassian.net, from whatever was pasted (a board link, no https...)."""
    s = (site or "").strip()
    if not s:
        raise JiraError("Give your Jira site's address, like https://yourteam.atlassian.net.")
    if "://" not in s:
        s = "https://" + s
    u = urlsplit(s)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.atlassian\.net", host):
        raise JiraError(
            "Importing over the API works with Jira Cloud sites (https://<name>.atlassian.net). "
            "For Jira Server or Data Center, export a CSV and import that."
        )
    return f"https://{host}"


class JiraCloud:
    def __init__(self, site: str, email: str, token: str, transport=None):
        self.site = clean_site(site)
        email, token = (email or "").strip(), (token or "").strip()
        if not email or not token:
            raise JiraError("Give the email you sign in to Jira with and an API token.")
        self.client = httpx.AsyncClient(
            base_url=self.site,
            auth=(email, token),
            timeout=60,
            transport=transport,
            headers={"Accept": "application/json", "User-Agent": "Amy-Tasks"},
        )
        self.fields: dict[str, str] = {}

    @property
    def source(self) -> str:
        return urlsplit(self.site).hostname or "jira"

    async def close(self) -> None:
        await self.client.aclose()

    async def _call(self, method: str, path: str, **kwargs):
        for attempt in range(6):
            try:
                r = await self.client.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                if attempt == 5:
                    raise JiraError(f"Couldn't reach {self.site}: {exc}") from None
                await asyncio.sleep(2**attempt)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == 5:
                    raise JiraError(f"Jira kept answering {r.status_code}; try again later.")
                wait = _number(r.headers.get("retry-after")) or 2**attempt
                await asyncio.sleep(min(wait, 60))
                continue
            if r.status_code in (401, 403):
                raise JiraError(
                    "Jira didn't accept that email and API token "
                    f"({r.status_code}). Make a token at id.atlassian.com → Security → API tokens."
                )
            if r.status_code == 404:
                raise JiraError(f"Jira has no {path.split('?')[0]} (404).")
            if r.status_code >= 400:
                raise JiraError(f"Jira answered {r.status_code}: {r.text[:300]}")
            return r.json()
        raise JiraError("Jira didn't answer.")

    async def projects(self) -> list[dict]:
        out, start = [], 0
        while True:
            page = await self._call(
                "GET", "/rest/api/3/project/search", params={"startAt": start, "maxResults": 50}
            )
            for p in page.get("values") or []:
                out.append({"key": p["key"], "name": p.get("name") or p["key"]})
            if page.get("isLast", True) or not page.get("values"):
                return out
            start += len(page["values"])

    async def count(self, key: str) -> int:
        """About how many issues the project has (for the progress bar)."""
        try:
            r = await self._call(
                "POST", "/rest/api/3/search/approximate-count", json={"jql": f'project = "{key}"'}
            )
            return int(r.get("count") or 0)
        except (JiraError, TypeError, ValueError):
            return 0

    async def top(self, key: str) -> int:
        """The project's highest issue number."""
        body = {
            "jql": f'project = "{key}" ORDER BY key DESC',
            "fields": ["summary"],
            "maxResults": 1,
        }
        page = await self._call("POST", "/rest/api/3/search/jql", json=body)
        issues = page.get("issues") or []
        m = ISSUE_KEY.match(issues[0]["key"]) if issues else None
        return int(m[2]) if m else 0

    async def _find_fields(self) -> None:
        if self.fields:
            return
        for f in await self._call("GET", "/rest/api/3/field"):
            name = (f.get("name") or "").lower()
            custom = ((f.get("schema") or {}).get("custom")) or ""
            if custom.endswith(":gh-sprint"):
                self.fields.setdefault("sprint", f["id"])
            elif custom.endswith(":gh-epic-link"):
                self.fields.setdefault("epic", f["id"])
            elif name in ("story points", "story point estimate"):
                self.fields.setdefault("points", f["id"])
        self.fields.setdefault("_", "")

    async def project(self, key: str) -> Project:
        info = await self._call("GET", f"/rest/api/3/project/{key}")
        p = Project(
            key=info["key"], name=info.get("name") or key, description=info.get("description") or ""
        )
        seen = set()
        for kind in await self._call("GET", f"/rest/api/3/project/{key}/statuses"):
            for s in kind.get("statuses") or []:
                if s["name"].lower() in seen:
                    continue
                seen.add(s["name"].lower())
                cat = (s.get("statusCategory") or {}).get("key", "")
                p.statuses.append({"name": s["name"], "category": _category(s["name"], cat)})
        order = {"todo": 0, "doing": 1, "done": 2}
        p.statuses.sort(key=lambda s: order[s["category"]])
        return p

    async def issues(self, key: str):
        """Every issue in the project, oldest first, a page at a time."""
        await self._find_fields()
        fields = [
            "summary",
            "description",
            "issuetype",
            "status",
            "priority",
            "assignee",
            "reporter",
            "labels",
            "components",
            "duedate",
            "created",
            "updated",
            "resolutiondate",
            "parent",
            "issuelinks",
            "comment",
            "attachment",
            *[v for k, v in self.fields.items() if v and k != "_"],
        ]
        token = None
        while True:
            body = {
                "jql": f'project = "{key}" ORDER BY key ASC',
                "fields": fields,
                "maxResults": PAGE,
            }
            if token:
                body["nextPageToken"] = token
            page = await self._call("POST", "/rest/api/3/search/jql", json=body)
            for raw in page.get("issues") or []:
                yield await self._issue(raw)
            token = page.get("nextPageToken")
            if not token or page.get("isLast") or not page.get("issues"):
                return

    async def _issue(self, raw: dict) -> Issue:
        f = raw.get("fields") or {}
        name = lambda v: (v or {}).get("displayName") or ""  # noqa: E731
        status = f.get("status") or {}
        issue = Issue(
            key=raw["key"],
            id=str(raw.get("id") or ""),
            title=f.get("summary") or raw["key"],
            description=f.get("description"),
            jira_type=(f.get("issuetype") or {}).get("name") or "Task",
            status=status.get("name") or "",
            status_category=(status.get("statusCategory") or {}).get("key", ""),
            priority=(f.get("priority") or {}).get("name") or "",
            assignee=name(f.get("assignee")),
            reporter=name(f.get("reporter")),
            labels=[*(f.get("labels") or []), *[c.get("name") for c in f.get("components") or []]],
            due=_day(f.get("duedate")),
            estimate=_number(f.get(self.fields.get("points", "-"))),
            created=_time(f.get("created")),
            updated=_time(f.get("updated")),
            resolved=_time(f.get("resolutiondate")),
            parent=(f.get("parent") or {}).get("key") or f.get(self.fields.get("epic", "-")) or "",
        )
        for link in f.get("issuelinks") or []:
            kind = (link.get("type") or {}).get("name", "")
            if link.get("outwardIssue"):
                issue.links.append((_relation(kind, True), link["outwardIssue"]["key"]))
            elif link.get("inwardIssue"):
                issue.links.append((_relation(kind, False), link["inwardIssue"]["key"]))
        box = f.get("comment") or {}
        comments = box.get("comments") or []
        if (box.get("total") or 0) > len(comments):
            comments = await self._all_comments(raw["key"])
        issue.comments = [
            {
                "author": name(c.get("author")) or "Jira",
                "body": c.get("body"),
                "created": _time(c.get("created")),
            }
            for c in comments
        ]
        issue.attachments = [
            {
                "name": a.get("filename") or "file",
                "mime": a.get("mimeType"),
                "size": a.get("size") or 0,
                "url": a.get("content"),
            }
            for a in f.get("attachment") or []
        ]
        for s in f.get(self.fields.get("sprint", "-")) or []:
            if isinstance(s, dict) and s.get("name"):
                issue.sprints.append(
                    {
                        "name": s["name"],
                        "state": s.get("state", "closed"),
                        "start": _day(s.get("startDate")),
                        "end": _day(s.get("endDate")),
                        "goal": s.get("goal") or "",
                    }
                )
        return issue

    async def _all_comments(self, key: str) -> list[dict]:
        out, start = [], 0
        while True:
            page = await self._call(
                "GET",
                f"/rest/api/3/issue/{key}/comment",
                params={"startAt": start, "maxResults": 100},
            )
            out += page.get("comments") or []
            if not page.get("comments") or len(out) >= (page.get("total") or 0):
                return out
            start = len(out)

    async def download(self, url: str, limit: int) -> bytes | None:
        """An attachment's bytes, or None if it's over the limit. Only from this site; Jira
        redirects to its media service, which gets no credentials (httpx drops them)."""
        if not url.startswith(self.site + "/"):
            return None
        async with self.client.stream("GET", url, follow_redirects=True) as r:
            if r.status_code >= 400:
                raise JiraError(f"Jira answered {r.status_code} for an attachment.")
            data = bytearray()
            async for chunk in r.aiter_bytes():
                data += chunk
                if len(data) > limit:
                    return None
            return bytes(data)


# ---- CSV export ----


def read_csv(data: bytes) -> list[Project]:
    """The projects in a Jira CSV export (all fields), with their issues."""
    if len(data) > MAX_CSV_BYTES:
        raise JiraError(f"That file is over {MAX_CSV_BYTES >> 20} MB; export fewer issues at once.")
    text = data.decode("utf-8-sig", errors="replace")
    csv.field_size_limit(min(MAX_CSV_BYTES, 2**31 - 1))
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        raise JiraError("That file is empty.")
    head = [h.strip() for h in rows[0]]
    cols: dict[str, list[int]] = {}
    for i, h in enumerate(head):
        cols.setdefault(h.lower(), []).append(i)
    if "issue key" not in cols or "summary" not in cols:
        raise JiraError(
            "That doesn't look like a Jira CSV export (no Issue key and Summary columns). "
            "In Jira, search for the issues, then Export → Export Excel CSV (all fields)."
        )

    def one(row, name):
        for i in cols.get(name.lower(), []):
            if i < len(row) and row[i].strip():
                return row[i].strip()
        return ""

    def many(row, name):
        return [
            row[i].strip() for i in cols.get(name.lower(), []) if i < len(row) and row[i].strip()
        ]

    people: dict[str, str] = {}
    for row in rows[1:]:
        for who in ("Assignee", "Reporter", "Creator"):
            if one(row, f"{who} Id") and one(row, who):
                people[one(row, f"{who} Id")] = one(row, who)

    link_cols = []
    for h, idx in cols.items():
        m = re.match(r"(outward|inward) issue link \((.+)\)", h)
        if m:
            link_cols.append((m[1] == "outward", m[2], idx))
    points_col = next(
        (
            h
            for h in cols
            if h in ("custom field (story points)", "custom field (story point estimate)")
        ),
        "",
    )

    projects: dict[str, Project] = {}
    for row in rows[1:]:
        key = one(row, "Issue key")
        if not ISSUE_KEY.match(key):
            continue
        pkey = one(row, "Project key") or ISSUE_KEY.match(key)[1]
        p = projects.setdefault(
            pkey,
            Project(
                key=pkey,
                name=one(row, "Project name") or pkey,
                description=one(row, "Project description"),
            ),
        )
        status = one(row, "Status")
        issue = Issue(
            key=key,
            id=one(row, "Issue id"),
            title=one(row, "Summary") or key,
            description=one(row, "Description"),
            jira_type=one(row, "Issue Type") or "Task",
            status=status,
            status_category=one(row, "Status Category"),
            priority=one(row, "Priority"),
            assignee=one(row, "Assignee"),
            reporter=one(row, "Reporter"),
            labels=[*many(row, "Labels"), *many(row, "Component/s")],
            due=_day(one(row, "Due date") or one(row, "Due Date")),
            estimate=_number(one(row, points_col)) if points_col else None,
            created=_time(one(row, "Created")),
            updated=_time(one(row, "Updated")),
            resolved=_time(one(row, "Resolved")),
        )
        parent = one(row, "Parent key") or one(row, "Parent") or one(row, "Parent id")
        epic = one(row, "Custom field (Epic Link)")
        parent = parent or epic
        if parent:
            issue.parent = parent if ISSUE_KEY.match(parent) else f"id:{parent}"
        for outward, kind, idx in link_cols:
            for i in idx:
                other = row[i].strip() if i < len(row) else ""
                if ISSUE_KEY.match(other):
                    issue.links.append((_relation(kind, outward), other))
        for c in many(row, "Comment"):
            parts = c.split(";", 2)
            if len(parts) == 3 and _time(parts[0]) is not None:
                author = people.get(parts[1], parts[1] if " " in parts[1] else "Jira")
                issue.comments.append(
                    {"author": author, "body": parts[2], "created": _time(parts[0])}
                )
            else:
                issue.comments.append({"author": "Jira", "body": c, "created": None})
        for a in many(row, "Attachment"):
            parts = a.split(";")
            url = next((x for x in parts if x.startswith("http")), "")
            if url:
                name = parts[2] if len(parts) >= 4 else url.rsplit("/", 1)[-1]
                issue.attachments.append({"name": name, "mime": None, "size": 0, "url": url})
        for name in many(row, "Sprint"):
            issue.sprints.append(
                {"name": name, "state": "closed", "start": None, "end": None, "goal": ""}
            )
        if status and status.lower() not in {s["name"].lower() for s in p.statuses}:
            p.statuses.append(
                {"name": status, "category": _category(status, issue.status_category)}
            )
        p.issues.append(issue)
    if not projects:
        raise JiraError("That export has no issues in it.")
    order = {"todo": 0, "doing": 1, "done": 2}
    for p in projects.values():
        p.statuses.sort(key=lambda s: order[s["category"]])
        p.issues.sort(key=lambda i: i.number)
        # A CSV doesn't say which sprints are finished. The last sprint an issue lists is the
        # one it's in now; a sprint whose issues aren't all done is treated as still to come.
        open_sprints = {
            i.sprints[-1]["name"]
            for i in p.issues
            if i.sprints and _category(i.status, i.status_category) != "done"
        }
        for i in p.issues:
            for s in i.sprints:
                s["state"] = "future" if s["name"] in open_sprints else "closed"
    return list(projects.values())


# ---- writing it into Tasks ----


@dataclass
class Job:
    id: str
    by: str
    source: str
    state: str = "running"  # running | done | failed
    step: str = "Starting"
    done: int = 0
    total: int = 0
    projects: list = field(default_factory=list)  # [{jira, key, name, imported, skipped}]
    warnings: list = field(default_factory=list)
    kept_names: list = field(default_factory=list)  # people with no account here
    error: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def public(self) -> dict:
        return {
            "id": self.id,
            "state": self.state,
            "step": self.step,
            "done": self.done,
            "total": self.total,
            "projects": self.projects,
            "warnings": self.warnings[:200],
            "kept_names": sorted(set(self.kept_names)),
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }

    def warn(self, text: str) -> None:
        if len(self.warnings) < 1000:
            self.warnings.append(text)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


class Importer:
    def __init__(self, tracker, attachments=None, max_bytes: int = 25 << 20):
        self.tracker = tracker
        self.db = tracker.db
        self.attachments = attachments
        self.max_bytes = max_bytes
        self.jobs: dict[str, Job] = {}
        self.staged: dict[str, tuple[float, str, list[Project]]] = {}
        self.running: Job | None = None
        with self.db.connect() as conn:
            conn.executescript(SCHEMA)

    # -- choosing what to import --

    def _previous(self, source: str, jira_key: str) -> dict | None:
        row = self.db.one(
            "SELECT project_id FROM jira_imports WHERE source = ? AND jira_key = ?",
            (source, jira_key),
        )
        return self.db.project(row["project_id"]) if row else None

    def suggest(self, source: str, jira_key: str) -> dict:
        """The Tasks key to use: the project it went into before, else the Jira key if it's
        free (and fits Tasks' keys), else that key with a number."""
        prev = self._previous(source, jira_key)
        if prev:
            return {"suggested": prev["key"], "resume": True}
        base = re.sub(r"[^A-Z0-9]", "", jira_key.upper())[:10]
        if not base or not base[0].isalpha():
            base = ("J" + base)[:10]
        if len(base) < 2:
            base = (base + "X")[:10]
        key, n = base, 2
        while self.db.project(key):
            key = f"{base[: 10 - len(str(n))]}{n}"
            n += 1
        return {"suggested": key, "resume": False}

    async def preview_cloud(self, site: str, email: str, token: str, transport=None) -> dict:
        jira = JiraCloud(site, email, token, transport)
        try:
            projects = await jira.projects()
        finally:
            await jira.close()
        return {
            "source": jira.source,
            "projects": [{**p, **self.suggest(jira.source, p["key"])} for p in projects],
        }

    def stage_csv(self, data: bytes, by: str) -> dict:
        projects = read_csv(data)
        now = time.time()
        self.staged = {k: v for k, v in self.staged.items() if now - v[0] < 3600}
        sid = new_id()
        self.staged[sid] = (now, by, projects)
        return {
            "source": "csv",
            "file": sid,
            "projects": [
                {
                    "key": p.key,
                    "name": p.name,
                    "issues": len(p.issues),
                    "statuses": [s["name"] for s in p.statuses],
                    **self.suggest("csv", p.key),
                }
                for p in projects
            ],
        }

    # -- running --

    def job(self, jid: str) -> Job | None:
        return self.jobs.get(jid)

    def start(
        self,
        by: str,
        plan: list[dict],
        *,
        cloud: dict | None = None,
        file: str | None = None,
        attachments: bool = True,
        people: dict | None = None,
        transport=None,
    ) -> Job:
        if self.running is not None and self.running.state == "running":
            raise JiraError("An import is already running; wait for it to finish.")
        plan = [p for p in plan if p.get("jira")]
        if not plan:
            raise JiraError("Pick at least one project to import.")
        for p in plan:
            p["key"] = str(p.get("key") or p["jira"]).strip().upper()
        if len({p["key"] for p in plan}) < len(plan):
            raise JiraError("Give each project its own key.")
        if cloud is not None:
            reader = JiraCloud(
                cloud.get("site", ""), cloud.get("email", ""), cloud.get("token", ""), transport
            )
            source = reader.source
        else:
            staged = self.staged.get(file or "")
            if staged is None or staged[1] != by:
                raise JiraError("That file has expired; choose it again.")
            reader, source = {p.key: p for p in staged[2]}, "csv"
            missing = [p["jira"] for p in plan if p["jira"] not in reader]
            if missing:
                raise JiraError(f"The file has no project {', '.join(missing)}.")
        for p in plan:  # a new key must be free; a resumed import goes back where it went
            prev = self._previous(source, p["jira"])
            if prev is None and self.db.project(p["key"]):
                raise JiraError(f"There is already a project with the key {p['key']}.")
        job = Job(id=new_id(), by=by, source=source)
        self.jobs[job.id] = job
        self.running = job
        asyncio.get_running_loop().create_task(
            self._run(job, reader, plan, attachments=attachments, people=people or {})
        )
        return job

    async def _run(
        self, job: Job, reader, plan: list[dict], *, attachments: bool, people: dict
    ) -> None:
        cloud = isinstance(reader, JiraCloud)
        try:
            self._people = self._matcher(people, job)
            pending: list[tuple[str, Issue]] = []  # (project id, issue) for parents and links
            ids: dict[str, str] = {}  # Jira issue id -> key, for CSV parents
            for item in plan:
                job.step = f"Reading {item['jira']}"
                if cloud:
                    proj = await reader.project(item["jira"])
                    job.total += await reader.count(item["jira"])
                    top = await reader.top(item["jira"])
                    issues = reader.issues(item["jira"])
                else:
                    proj = reader[item["jira"]]
                    job.total += len(proj.issues)
                    top = max((i.number for i in proj.issues), default=0)
                    issues = _aiter(proj.issues)
                p = self._target(job, proj, item)
                row = {
                    "jira": proj.key,
                    "key": p["key"],
                    "name": p["name"],
                    "imported": 0,
                    "skipped": 0,
                }
                job.projects.append(row)
                job.step = f"Importing {proj.key} into {p['key']}"
                numbers = self._reserve_numbers(p, top)
                sprints: dict[str, str] = {}
                async for issue in issues:
                    ids[issue.id] = issue.key
                    try:
                        added = await self._add(
                            job, p, issue, reader if cloud else None, attachments, sprints, numbers
                        )
                    except JiraError:
                        raise
                    except Exception as exc:  # one odd issue shouldn't stop the rest
                        job.warn(f"{issue.key}: not imported ({exc}).")
                        added = None
                    row["imported" if added else "skipped"] += 1
                    pending.append((p["id"], issue))
                    job.done += 1
                    await asyncio.sleep(0)
                self._bump_numbers(p)
            job.step = "Linking parents and related issues"
            self._connect(job, pending, ids)
            for row in job.projects:
                p = self.db.project(row["key"])
                if p:
                    self.tracker._changed("project", "changed", p, job.by)
            job.state, job.step = "done", "Done"
        except JiraError as exc:
            job.state, job.error = "failed", str(exc)
        except Exception as exc:  # noqa: BLE001 - shown to the person, never lost silently
            job.state, job.error = "failed", f"The import stopped: {exc}"
        finally:
            job.finished_at = time.time()
            if cloud:
                await reader.close()

    def _matcher(self, overrides: dict, job: Job):
        """Jira people to usernames here: what the person chose, else an account with the same
        name (or the email's name), else their Jira name as written."""
        users = []
        if self.tracker.access is not None:
            users = [u["username"] for u in self.tracker.access.users()]
        by_norm = {_norm(u): u for u in users}
        firsts: dict[str, list[str]] = {}
        for u in users:
            firsts.setdefault(_norm(u.split(".")[0].split(" ")[0]), []).append(u)

        def person(name: str) -> str:
            if not name:
                return ""
            if name in overrides:
                return str(overrides[name] or name)[:60]
            n = _norm(name)
            hit = by_norm.get(n) or by_norm.get(_norm(name.split("@")[0]))
            if not hit:
                first = firsts.get(_norm(name.split(" ")[0]), [])
                hit = first[0] if len(first) == 1 and " " not in name.strip() else None
            if hit:
                return hit
            job.kept_names.append(name)
            return name[:60]

        return person

    def _target(self, job: Job, proj: Project, item: dict) -> dict:
        prev = self._previous(job.source, proj.key)
        if prev is not None:
            return self.tracker.project(prev["id"], "editor")
        statuses = proj.statuses or [
            {"name": "To Do", "category": "todo"},
            {"name": "Done", "category": "done"},
        ]
        if not any(s["category"] == "done" for s in statuses):
            statuses = [*statuses, {"name": "Done", "category": "done"}]
        name = str(item.get("name") or proj.name or proj.key)
        desc = proj.description if isinstance(proj.description, str) else ""
        p = self.tracker.create_project(item["key"], name, desc, statuses, by=job.by)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO jira_imports VALUES (?, ?, ?, ?)",
                (job.source, proj.key, p["id"], time.time()),
            )
        return p

    def _reserve_numbers(self, p: dict, top: int) -> set[int]:
        """Numbers already used in the project; new tasks that can't keep their Jira number
        go after every Jira number, so a later issue's number is never taken."""
        used = {
            r["number"]
            for r in self.db.rows("SELECT number FROM tasks WHERE project_id = ?", (p["id"],))
        }
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE projects SET next_number = max(next_number, ?) WHERE id = ?",
                (top + 1, p["id"]),
            )
        return used

    def _bump_numbers(self, p: dict) -> None:
        with self.db.connect() as conn:
            # Kept numbers moved the counter on too; new tasks follow the highest one used.
            conn.execute(
                "UPDATE projects SET next_number = (SELECT coalesce(max(number), 0) + 1 "
                "FROM tasks WHERE project_id = ?) WHERE id = ?",
                (p["id"], p["id"]),
            )

    def _alias(self, key: str) -> str | None:
        row = self.db.one("SELECT task_id FROM task_aliases WHERE alias = ?", (key,))
        return row["task_id"] if row else None

    def _status(self, p: dict, issue: Issue) -> str:
        name = issue.status.strip().lower()
        for s in p["statuses"]:
            if s["name"].lower() == name:
                return s["id"]
        cat = _category(issue.status, issue.status_category)
        return next(
            (s["id"] for s in p["statuses"] if s["category"] == cat), p["statuses"][0]["id"]
        )

    def _sprint(self, p: dict, s: dict, cache: dict[str, str]) -> str:
        name = str(s["name"])[:120]
        if name in cache:
            return cache[name]
        row = self.db.one(
            "SELECT id FROM sprints WHERE project_id = ? AND name = ?", (p["id"], name)
        )
        if row is None:
            sp = self.db.insert_sprint(
                p["id"], name, str(s.get("goal") or "")[:2000], s.get("start"), s.get("end")
            )
            state = SPRINT_STATES.get(str(s.get("state") or "").lower(), "closed")
            if state == "active" and self.db.one(
                "SELECT id FROM sprints WHERE project_id = ? AND state = 'active'", (p["id"],)
            ):
                state = "planned"
            fields = {"state": state}
            if state == "closed":
                fields["closed_at"] = _time(s.get("end")) or time.time()
            self.db.update_sprint(sp["id"], fields)
            row = sp
        cache[name] = row["id"]
        return row["id"]

    async def _add(
        self,
        job: Job,
        p: dict,
        issue: Issue,
        jira: JiraCloud | None,
        attachments: bool,
        sprints: dict,
        used: set[int],
    ) -> bool:
        if self._alias(issue.key):
            return False
        from app.service import _labels

        person = self._people
        jtype = issue.jira_type.strip()
        kind = TYPES.get(jtype.lower(), "task")
        plain = kind != "task" or jtype.lower() in ("task", "sub-task", "subtask")
        extra = [] if plain else [jtype]  # Spike, Improvement...: kept as a label
        status = self._status(p, issue)
        done = self.tracker.category(p, status) == "done"
        now = time.time()
        created = issue.created or now
        fields = {
            "title": re.sub(r"\s+", " ", issue.title).strip()[:300] or issue.key,
            "description": "",
            "type": kind,
            "status": status,
            "priority": PRIORITIES.get(issue.priority.strip().lower(), "none"),
            "assignee": person(issue.assignee),
            "labels": _labels([*issue.labels, *extra]),
            "due": issue.due,
            "estimate": issue.estimate,
            "rank": float(issue.number or 0) or None,
            "done_at": (issue.resolved or issue.updated or created) if done else None,
        }
        if issue.number and issue.number not in used:
            fields["number"] = issue.number
        if issue.sprints:
            fields["sprint_id"] = self._sprint(p, issue.sprints[-1], sprints)
            for s in issue.sprints[:-1]:
                self._sprint(p, s, sprints)
        if not jira:  # a CSV's attachments are links into Jira (they need a Jira sign-in)
            links = [
                {"url": a["url"], "title": f"{a['name']} (in Jira)", "kind": "link"}
                for a in issue.attachments[:50]
                if a["url"].startswith("http")
            ]
            if links:
                fields["links"] = links
        author = person(issue.reporter) or job.by
        t = self.db.insert_task(p["id"], fields, author)
        used.add(t["number"])
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO task_aliases VALUES (?, ?, ?, ?)",
                (issue.key, t["id"], job.source, now),
            )
            conn.execute(
                "INSERT INTO activity (task_id, author, field, old, new, at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (t["id"], job.by, "imported", None, f"Jira {issue.key}", now),
            )

        files: dict[str, str] = {}
        if jira and attachments and self.attachments is not None:
            for a in issue.attachments:
                if a["size"] and a["size"] > self.max_bytes:
                    job.warn(
                        f"{issue.key}: {a['name']} is over the attachment size limit; left in Jira."
                    )
                    continue
                try:
                    data = await jira.download(a["url"] or "", self.max_bytes)
                except (JiraError, httpx.HTTPError) as exc:
                    job.warn(f"{issue.key}: couldn't download {a['name']} ({exc}).")
                    continue
                if data is None:
                    job.warn(f"{issue.key}: {a['name']} couldn't be downloaded; left in Jira.")
                    continue
                try:
                    att = await self.attachments.add_bytes(
                        t["id"], a["name"], a["mime"], data, author
                    )
                except ValueError as exc:
                    job.warn(f"{issue.key}: {a['name']} not attached ({exc}).")
                    continue
                files.setdefault(a["name"], att["id"])

        site = jira.site if jira else None
        convert = adf_to_md if jira else wiki_to_md
        description = convert(issue.description, files, site)[:50_000]
        with self.db.connect() as conn:
            for c in issue.comments:
                body = convert(c["body"], files, site).strip()[:20_000]
                if body:
                    conn.execute(
                        "INSERT INTO comments VALUES (?, ?, ?, ?, ?)",
                        (
                            new_id(),
                            t["id"],
                            person(c["author"]) or "Jira",
                            body,
                            c["created"] or created,
                        ),
                    )
            conn.execute(
                "UPDATE tasks SET description = ?, created_at = ?, updated_at = ?, "
                "updated_by = ? WHERE id = ?",
                (description, created, issue.updated or created, author, t["id"]),
            )
        return True

    def _connect(self, job: Job, pending: list[tuple[str, Issue]], ids: dict[str, str]) -> None:
        """Parents and links, once every issue is in (an issue can point at a later one)."""
        from app.service import RELATIONS

        for pid, issue in pending:
            tid = self._alias(issue.key)
            if tid is None:
                continue
            parent = issue.parent
            if parent.startswith("id:"):
                parent = ids.get(parent[3:], "")
            if parent:
                ptid = self._alias(parent)
                pt = self.db.task(ptid) if ptid else None
                if pt is None:
                    job.warn(f"{issue.key}: its parent {parent} wasn't imported.")
                elif pt["project_id"] == pid and pt["id"] != tid:
                    with self.db.connect() as conn:
                        conn.execute(
                            "UPDATE tasks SET parent_id = ? WHERE id = ? AND parent_id IS NULL",
                            (pt["id"], tid),
                        )
                else:  # Tasks keeps a task's parent in its own project
                    a, b = sorted((tid, pt["id"]))
                    self.db.add_relation(a, "relates", b, job.by)
            for relation, other_key in issue.links:
                other = self._alias(other_key)
                if other is None or other == tid:
                    continue
                kind, direction = RELATIONS.get(relation, ("relates", 1))
                a, b = (tid, other) if direction == 1 else (other, tid)
                if kind == "relates":
                    a, b = sorted((a, b))
                self.db.add_relation(a, kind, b, job.by)


async def _aiter(items):
    for item in items:
        yield item
