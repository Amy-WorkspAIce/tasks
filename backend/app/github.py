"""GitHub links on tasks (AMY-60): pull requests, commits and branches that name a task's key.

Each project lists where to look (``owner/repo``, or ``owner`` for a whole user or org). When
a task is opened, Tasks asks GitHub's search for its key (``AMY-12``) there. That's polling
on demand rather than a webhook, because a home server usually can't be reached by GitHub.
Answers are cached for a few minutes, which keeps well inside search's rate limit (30/min).

The token is one per Tasks install, set by an admin in Settings (or AMY_GITHUB_TOKEN), and
kept in ``<data>/secrets/github.json`` with owner-only permissions.
"""

import asyncio
import json
import os
import re
import time
from pathlib import Path

import httpx

API = "https://api.github.com"
SOURCE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:/[A-Za-z0-9_.-]{1,100})?$")
MAX_SOURCES = 10
CACHE_SECONDS = 300


class GitHubError(ValueError):
    """Shown to the user."""


def clean_sources(v) -> list[str]:
    """Where a project looks: owner/repo or owner, from URLs too."""
    if v in (None, ""):
        return []
    if isinstance(v, str):
        v = re.split(r"[\s,]+", v)
    if not isinstance(v, list):
        raise GitHubError('github is a list of repos or owners: ["Amy-WorkspAIce/tasks"].')
    out: list[str] = []
    for item in v:
        s = str(item or "").strip()
        s = re.sub(r"^(https?://)?(www\.)?github\.com/", "", s).removeprefix("orgs/").strip("/")
        s = s.removesuffix(".git")
        if not s:
            continue
        if not SOURCE.match(s):
            raise GitHubError(f'"{item}" isn\'t a GitHub repo (owner/name) or owner.')
        if s.lower() not in {x.lower() for x in out}:
            out.append(s)
    if len(out) > MAX_SOURCES:
        raise GitHubError(f"A project can look in at most {MAX_SOURCES} places on GitHub.")
    return out


def mentions(key: str):
    """A regex for the key as a whole word (AMY-12, amy_12, but not AMY-120)."""
    project, number = key.split("-", 1)
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(project)}[-_ ]?{number}(?![0-9])", re.I)


class GitHub:
    def __init__(self, data_dir: Path, http: httpx.AsyncClient, env_token: str | None = None):
        self.file = data_dir / "secrets" / "github.json"
        self.http = http
        self.env_token = env_token
        self._cache: dict[tuple, tuple[float, dict]] = {}

    # ---- the token ----

    def auth(self) -> dict:
        if self.env_token:
            return {"token": self.env_token, "login": None, "source": "env"}
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            return {"token": data.get("token"), "login": data.get("login"), "source": "ui"}
        except (OSError, ValueError):
            return {"token": None, "login": None, "source": None}

    def status(self) -> dict:
        a = self.auth()
        return {"token_set": bool(a["token"]), "login": a["login"], "source": a["source"]}

    async def set_token(self, token: str) -> dict:
        if self.env_token:
            raise GitHubError("The token is set by AMY_GITHUB_TOKEN in the container config.")
        token = token.strip()
        resp = await self._get("/user", token=token)
        login = resp.json().get("login")
        self.file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"token": token, "login": login}, f)
        self._cache.clear()
        return self.status()

    def clear_token(self) -> dict:
        if self.env_token:
            raise GitHubError("The token is set by AMY_GITHUB_TOKEN in the container config.")
        self.file.unlink(missing_ok=True)
        self._cache.clear()
        return self.status()

    async def _get(self, path: str, params=None, token: str | None = None) -> httpx.Response:
        token = token or self.auth()["token"]
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            resp = await self.http.get(API + path, params=params, headers=headers, timeout=20)
        except httpx.HTTPError as exc:
            raise GitHubError(f"Couldn't reach GitHub: {exc}") from exc
        if resp.status_code == 401:
            raise GitHubError("GitHub rejected the token: replace it in Settings.")
        if resp.status_code == 403 and resp.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubError("GitHub's rate limit was hit; try again in a minute.")
        if resp.is_error:
            try:
                message = resp.json().get("message", "")
            except ValueError:
                message = ""
            raise GitHubError(f"GitHub returned {resp.status_code} {message}".strip())
        return resp

    # ---- links for a task ----

    async def links(self, key: str, sources: list[str]) -> dict:
        """Pull requests, commits and branches naming ``key`` in ``sources``."""
        if not sources:
            return {"sources": [], "pulls": [], "commits": [], "branches": []}
        cache_key = (key.upper(), tuple(s.lower() for s in sources))
        hit = self._cache.get(cache_key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
        scope = " ".join(f"repo:{s}" if "/" in s else f"user:{s}" for s in sources)
        word = mentions(key)
        pulls_resp, commits_resp, *branch_resps = await asyncio.gather(
            self._get("/search/issues", {"q": f'"{key}" is:pr {scope}', "per_page": 30}),
            self._get(
                "/search/commits",
                {"q": f'"{key}" {scope}', "per_page": 30, "sort": "committer-date"},
            ),  # fmt: skip
            *(self._get(f"/repos/{s}/branches", {"per_page": 100}) for s in sources if "/" in s),
            return_exceptions=True,
        )
        errors = [r for r in (pulls_resp, commits_resp, *branch_resps) if isinstance(r, Exception)]
        if errors and len(errors) == 2 + len(branch_resps):
            raise errors[0] if isinstance(errors[0], GitHubError) else GitHubError(str(errors[0]))

        pulls = []
        if not isinstance(pulls_resp, Exception):
            for i in pulls_resp.json().get("items", []):
                if not word.search(f"{i.get('title', '')}\n{i.get('body') or ''}"):
                    continue  # search matched it elsewhere (a comment); keep only real mentions
                pr = i.get("pull_request") or {}
                state = "merged" if pr.get("merged_at") else i["state"]
                if state == "open" and i.get("draft"):
                    state = "draft"
                pulls.append({
                    "repo": i["repository_url"].split("/repos/", 1)[-1],
                    "number": i["number"], "title": i["title"], "state": state,
                    "author": (i.get("user") or {}).get("login"), "url": i["html_url"],
                    "updated_at": i.get("updated_at"),
                })  # fmt: skip
        commits = []
        if not isinstance(commits_resp, Exception):
            for c in commits_resp.json().get("items", []):
                message = (c.get("commit") or {}).get("message", "")
                if not word.search(message):
                    continue
                commits.append({
                    "repo": (c.get("repository") or {}).get("full_name"),
                    "sha": c["sha"][:7], "message": message.splitlines()[0][:200],
                    "author": (c.get("author") or {}).get("login")
                    or ((c.get("commit") or {}).get("author") or {}).get("name"),
                    "date": ((c.get("commit") or {}).get("committer") or {}).get("date"),
                    "url": c["html_url"],
                })  # fmt: skip
        branches = []
        repos = [s for s in sources if "/" in s]
        for repo, resp in zip(repos, branch_resps, strict=True):
            if isinstance(resp, Exception):
                continue
            for b in resp.json():
                if word.search(b["name"]):
                    url = f"https://github.com/{repo}/tree/{b['name']}"
                    branches.append({"repo": repo, "name": b["name"], "url": url})
        out = {
            "sources": sources,
            "pulls": pulls,
            "commits": commits,
            "branches": branches,
            "partial": bool(errors),
        }
        self._cache[cache_key] = (time.time(), out)
        return out
