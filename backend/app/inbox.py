"""Tasks in the suite's one inbox (AMY-261, ADR-0023).

Home's inbox lists what Tasks tells each person: changes to what they watch (kept in the
``notifications`` table, as before) and reminders (kept in ``Notices``). Read and done go
both ways: done in Home is done here, and the Tasks bell shows the same read state. New ones
reach the phone through the hub's one setting per person; without the hub, through the
person's own ntfy topic set here.
"""

from pathlib import Path

from amy_common.notify import Courier, Elsewhere, Notices

WATCH = "w"


class Watches(Elsewhere):
    """The watch notifications, in the suite's notice shape (ids ``w<id>``)."""

    def __init__(self, push) -> None:
        self.push = push

    @staticmethod
    def shown(row: dict) -> dict:
        key = row.get("task_key")
        return {"id": f"{WATCH}{row['id']}", "kind": "watch", "title": row["title"],
                "body": row["message"], "link": f"/browse/{key}" if key else "/",
                "importance": "normal", "group": key or "", "created": row["created_at"],
                "read": row["read_at"] is not None, "done": row.get("done_at") is not None,
                "actions": []}  # fmt: skip

    def listing(self, user: str, unread: bool, limit: int) -> list[dict]:
        return [self.shown(r) for r in self.push.notifications(user, unread, limit)]

    def unread(self, user: str) -> int:
        return self.push.unread(user)

    @staticmethod
    def _ids(ids: list[str]) -> list[int]:
        return [int(i[1:]) for i in ids if i.startswith(WATCH) and i[1:].isdigit()]

    def read(self, user: str, ids: list[str] | None) -> None:
        self.push.mark_read(user, None if ids is None else self._ids(ids))

    def done(self, user: str, notice_id: str, done: bool) -> bool:
        found = self._ids([notice_id])
        return bool(found) and self.push.set_done(user, found[0], done)


def make(data_dir: Path, courier: Courier | None = None, fallback=None) -> Notices:
    """Reminders in the inbox. Tasks sends them itself (``Notifier.push``), so no courier."""
    return Notices(data_dir / "notices.db", "tasks", courier=courier, fallback=fallback)
