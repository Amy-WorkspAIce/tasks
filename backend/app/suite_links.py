"""Linked documents' real titles (AMY-45): ask Docs, Sheets and Slides what a link points to.

The hub wires the apps together: Docs, Sheets and Slides *provide* a service ("docs",
"sheets", "slides"), Tasks *requires* them (optional), so Tasks gets each one's address and
key as AMY_DOCS_URL / AMY_DOCS_KEY and so on. A task's links to those apps then show the
item's current title (and that it was deleted), not whatever was typed when it was linked.
"""

import asyncio
import re
import time
from urllib.parse import urlsplit

import httpx

APPS = {
    "docs": (re.compile(r"^/d/([A-Za-z0-9_-]{1,64})"), "/api/documents/{id}"),
    "sheets": (re.compile(r"^/w/([A-Za-z0-9_-]{1,64})"), "/api/workbooks/{id}"),
    "slides": (re.compile(r"^/d/([A-Za-z0-9_-]{1,64})"), "/api/decks/{id}"),
}
CACHE_SECONDS = 60


class SuiteTitles:
    def __init__(self, apps: dict[str, tuple[str | None, str | None]], http: httpx.AsyncClient):
        """apps: kind -> (url, key), from the environment the hub sets."""
        self.apps = {k: (u.rstrip("/"), key) for k, (u, key) in apps.items() if u and key}
        self.http = http
        self._cache: dict[tuple[str, str], tuple[float, dict]] = {}

    def connected(self) -> list[str]:
        return sorted(self.apps)

    def forget(self, kind: str, item_id: str) -> None:
        """The item changed (the hub said so, AMY-264): read its title again next time."""
        self._cache.pop((kind, item_id), None)

    async def _title(self, kind: str, item_id: str) -> dict:
        hit = self._cache.get((kind, item_id))
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
        url, key = self.apps[kind]
        path = APPS[kind][1].format(id=item_id)
        try:
            resp = await self.http.get(
                url + path, headers={"Authorization": f"Bearer {key}"}, timeout=5
            )
        except httpx.HTTPError:
            return {}
        if resp.status_code == 404:
            out = {"missing": True}
        elif resp.is_success:
            title = str((resp.json() or {}).get("title") or "").strip()
            out = {"live_title": title[:200]} if title else {}
        else:
            return {}
        self._cache[(kind, item_id)] = (time.time(), out)
        return out

    async def enrich(self, links: list[dict]) -> list[dict]:
        """The links, each from a connected app with ``live_title`` (or ``missing``)."""
        jobs, where = [], []
        for i, link in enumerate(links or []):
            kind = link.get("kind")
            if kind not in self.apps:
                continue
            m = APPS[kind][0].match(urlsplit(link.get("url") or "").path)
            if m:
                jobs.append(self._title(kind, m.group(1)))
                where.append(i)
        if not jobs:
            return links
        out = [dict(x) for x in links]
        for i, extra in zip(where, await asyncio.gather(*jobs), strict=True):
            out[i].update(extra)
        return out
