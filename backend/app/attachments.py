"""Files attached to tasks (AMY-61): screenshots, logs, specs.

Rows live in the ``attachments`` table (removed with their task); the bytes live in
``<data>/attachments/<id>``, so they're in the data volume and its backups. Files whose
row is gone (the task was purged from the trash) are removed by ``sweep``.

Served safely: images, PDFs and plain text open in the browser; everything else downloads,
and nothing is ever served as HTML or SVG from the app's own origin.
"""

import ipaddress
import mimetypes
import re
import socket
import time
from pathlib import Path

import httpx

from app.db import Database, new_id

SCHEMA = """
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    author TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS attachments_by_task ON attachments(task_id, created_at);
"""

MAX_PER_TASK = 100
# Shown in the browser; anything else is sent as a download (application/octet-stream).
INLINE = {
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "application/pdf",
    "text/plain", "video/mp4", "video/webm", "audio/mpeg", "audio/ogg", "audio/wav",
}  # fmt: skip
CHUNK = 1 << 20
LOG = "INSERT INTO activity (task_id, author, field, old, new, at) VALUES (?, ?, ?, ?, ?, ?)"


class AttachmentError(ValueError):
    """Shown to the user (HTTP 400/413)."""


def clean_name(name: str) -> str:
    name = Path(str(name or "").replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f\x7f/]+", "", name).strip(" .")
    return name[:200] or "file"


def guess_type(name: str) -> str:
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def public_url(url: str) -> None:
    """Refuse links that aren't http(s) or that point at this machine or the local network."""
    u = httpx.URL(url)
    if u.scheme not in ("http", "https") or not u.host:
        raise AttachmentError("Only http(s) links can be attached.")
    try:
        infos = socket.getaddrinfo(u.host, u.port or (443 if u.scheme == "https" else 80))
    except OSError:
        raise AttachmentError(f"Can't find {u.host}.") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise AttachmentError(
                f"{u.host} is on this machine or the local network; attach the file instead."
            )


class Attachments:
    def __init__(self, db: Database, root: Path, max_bytes: int):
        self.db = db
        self.root = root
        self.max_bytes = max_bytes
        root.mkdir(parents=True, exist_ok=True)
        with db.connect() as conn:
            conn.executescript(SCHEMA)

    def list(self, tid: str) -> list[dict]:
        return self.db.rows(
            "SELECT * FROM attachments WHERE task_id = ? ORDER BY created_at", (tid,)
        )

    def get(self, tid: str, aid: str) -> dict | None:
        return self.db.one("SELECT * FROM attachments WHERE id = ? AND task_id = ?", (aid, tid))

    def file(self, aid: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", aid):
            raise AttachmentError("No such attachment.")
        return self.root / aid

    async def add(self, tid: str, name: str, mime: str | None, read, author: str) -> dict:
        """Store an upload. ``read(n)`` is an async reader (an UploadFile's read)."""
        if len(self.list(tid)) >= MAX_PER_TASK:
            raise AttachmentError(f"A task can have at most {MAX_PER_TASK} attachments.")
        aid = new_id()
        path = self.file(aid)
        size = 0
        try:
            with path.open("wb") as f:
                while chunk := await read(CHUNK):
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise AttachmentError(
                            f"That file is over the {self.max_bytes // (1 << 20)} MB limit."
                        )
                    f.write(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        mime = (mime or "application/octet-stream").split(";")[0].strip().lower()[:100]
        now = time.time()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO attachments VALUES (?, ?, ?, ?, ?, ?, ?)",
                (aid, tid, clean_name(name), mime, size, author, now),
            )
            conn.execute(
                "UPDATE tasks SET updated_at = ?, updated_by = ? WHERE id = ?", (now, author, tid)
            )
            conn.execute(
                LOG,
                (tid, author, "attachment", None, clean_name(name), now),
            )
        return self.get(tid, aid)

    async def add_bytes(self, tid: str, name: str, mime: str | None, data: bytes, author: str):
        """Store bytes (from Amy's tools or a script) like an upload."""
        pos = 0

        async def read(n: int) -> bytes:
            nonlocal pos
            chunk = data[pos : pos + n]
            pos += len(chunk)
            return chunk

        return await self.add(tid, name, mime or guess_type(name), read, author)

    async def fetch(self, url: str) -> tuple[str, str | None, bytes]:
        """Download a public http(s) file for attaching: (name, type, bytes). Addresses on this
        machine or the local network are refused, so a link can't reach the suite's own
        services; at most 3 redirects, and the upload limit applies."""
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
            for _ in range(4):
                public_url(url)
                async with client.stream("GET", url, headers={"User-Agent": "Amy-Tasks"}) as r:
                    if r.is_redirect and r.headers.get("location"):
                        url = str(r.url.join(r.headers["location"]))
                        continue
                    if r.status_code >= 400:
                        raise AttachmentError(f"That link answered {r.status_code}.")
                    data = bytearray()
                    async for chunk in r.aiter_bytes():
                        data += chunk
                        if len(data) > self.max_bytes:
                            raise AttachmentError(
                                f"That file is over the {self.max_bytes // (1 << 20)} MB limit."
                            )
                    name = clean_name(r.url.path.rsplit("/", 1)[-1]) if r.url.path else "file"
                    return name, r.headers.get("content-type"), bytes(data)
        raise AttachmentError("That link redirects too many times.")

    def delete(self, tid: str, aid: str, author: str) -> dict | None:
        a = self.get(tid, aid)
        if a is None:
            return None
        now = time.time()
        with self.db.connect() as conn:
            conn.execute("DELETE FROM attachments WHERE id = ?", (aid,))
            conn.execute(
                LOG,
                (tid, author, "attachment", a["name"], None, now),
            )
        self.file(aid).unlink(missing_ok=True)
        return a

    def sweep(self) -> int:
        """Remove files whose attachment (or task) is gone; returns how many."""
        known = {r["id"] for r in self.db.rows("SELECT id FROM attachments")}
        gone = 0
        for path in self.root.iterdir():
            if path.is_file() and path.name not in known:
                path.unlink(missing_ok=True)
                gone += 1
        return gone

    @staticmethod
    def serve_as(mime: str) -> tuple[str, bool]:
        """(Content-Type, inline) for a stored type."""
        return (mime, True) if mime in INLINE else ("application/octet-stream", False)
