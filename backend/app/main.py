"""Application entrypoint: ``uvicorn app.main:create_app --factory``."""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

import httpx
from amy_common.activity import RippleMiddleware, ripple_hook
from amy_common.ai import AIClient
from amy_common.backup import apply_pending_restore, backup_router
from amy_common.directory import DirectoryPeople
from amy_common.fetch import allow_hosts
from amy_common.files import files_router
from amy_common.links import LinkClient, links_router
from amy_common.mcp import McpServer
from amy_common.notify import Courier
from amy_common.people import account_events
from amy_common.search import search_router
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__, export, routes, suite_api, tools
from app.access import Access
from app.assist import Assistant
from app.attachments import Attachments
from app.automations import Automations
from app.config import Settings, get_settings
from app.db import Database
from app.file_api import TasksFiles
from app.github import GitHub
from app.habits import Habits
from app.inbox import Watches
from app.inbox import make as make_inbox
from app.jira_import import Importer
from app.link_sync import LinkSync
from app.notify import Notifier, NotifyError
from app.organize import Organize
from app.overview import Overview
from app.planner import Planner
from app.push import Push
from app.review import Review
from app.scopes import SCOPES
from app.search_api import finder
from app.security import load_or_create_api_key, require_api_key
from app.service import Events, Tracker
from app.smart import Smart
from app.suite_links import SuiteTitles
from app.templates import Templates

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, http: httpx.AsyncClient | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pushing = app.state.push.run(lambda: app.state.http, _pusher(app))
        loops = [asyncio.create_task(_empty_trash_daily(app)),
                 asyncio.create_task(app.state.notifier.run()),
                 asyncio.create_task(pushing),
                 asyncio.create_task(app.state.link_sync.run())]  # fmt: skip
        yield
        for loop in loops:
            loop.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await loop
        await app.state.http.aclose()

    apply_pending_restore(settings.data_dir)
    app = FastAPI(title="Tasks", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.api_key = load_or_create_api_key(settings)
    app.state.http = http or httpx.AsyncClient(timeout=30)
    hooks = app.state.http.event_hooks
    app.state.http.event_hooks = {**hooks, "request": [*hooks.get("request", []),
                                                       ripple_hook("tasks")]}  # fmt: skip
    app.state.tracker = Tracker(Database(settings.data_dir / "tasks.db"), Events())
    app.state.titles = SuiteTitles(
        {k: (getattr(settings, f"{k}_url"), getattr(settings, f"{k}_key"))
         for k in ("docs", "sheets", "slides")},
        app.state.http,
    )  # fmt: skip
    app.state.templates = Templates(app.state.tracker.db, app.state.tracker)
    app.state.tracker.templates = app.state.templates
    app.state.tracker.automations = Automations(app.state.tracker.db, app.state.tracker)
    app.state.tracker.smart = Smart(app.state.tracker.db, app.state.tracker)
    app.state.tracker.organize = Organize(app.state.tracker.db, app.state.tracker)
    allow = allow_hosts(extra=settings.calendar_allow_hosts)
    app.state.tracker.planner = Planner(app.state.tracker.db, app.state.tracker,
                                        lambda: app.state.http, allow,
                                        (settings.calendar_url, settings.calendar_key))  # fmt: skip
    app.state.tracker.review = Review(app.state.tracker.db, app.state.tracker)
    app.state.tracker.habits = Habits(app.state.tracker)
    app.state.tracker.overview = Overview(app.state.tracker.db, app.state.tracker)
    app.state.github = GitHub(settings.data_dir, app.state.http, settings.github_token)
    app.state.tracker.attachments = Attachments(
        app.state.tracker.db,
        settings.data_dir / "attachments",
        settings.max_upload_mb << 20,
        allow,
    )
    app.state.jira = Importer(
        app.state.tracker, app.state.tracker.attachments, settings.max_upload_mb << 20, allow
    )
    events = app.state.tracker.events
    app.state.push = Push(app.state.tracker.db, app.state.tracker.settings, events.publish,
                          lambda e: events.publish_to("stream", e))  # fmt: skip
    app.state.tracker.push = app.state.push
    access = Access(app.state.tracker.db, settings.hub_secret, scopes=SCOPES)
    app.state.access = app.state.tracker.access = access
    app.state.push.is_person = access.is_person
    app.state.push.can_notify = access.can_notify
    app.state.push.me = access.me
    app.state.tracker.ensure_default()
    access.name_old_history()
    access.share_what_bots_own()
    app.state.notifier = Notifier(app.state.tracker, lambda: app.state.http, allow)
    app.state.notifier.courier = Courier.from_env(access.id)
    app.state.links = LinkClient.from_env(access.id)
    app.state.link_sync = LinkSync(app.state.tracker, access, app.state.links)
    app.state.link_sync.titles = app.state.titles
    app.state.notices = app.state.notifier.notices = make_inbox(settings.data_dir, None, None)
    app.state.link_sync.notices = app.state.notices
    app.state.link_sync.courier = app.state.notifier.courier
    app.state.ai = AIClient(settings.ai_url, settings.ai_key, app.state.http, app="Tasks")
    app.state.assistant = Assistant(app.state.tracker, app.state.ai)
    app.state.mcp = McpServer(
        "Tasks", __version__, tools.INSTRUCTIONS, tools.tools(app.state.tracker), scopes=SCOPES
    )

    app.add_middleware(GZipMiddleware, minimum_size=2048)
    app.add_middleware(RippleMiddleware)
    exporter = export.exporter(app.state.tracker.db, settings.data_dir / "attachments")
    app.include_router(backup_router(settings.data_dir, "tasks", __version__, exporter=exporter))
    app.include_router(routes.public)
    app.include_router(account_events(access.id, databases=[settings.data_dir / "tasks.db"]))
    directory = DirectoryPeople(settings.directory_url, settings.directory_key)
    app.include_router(directory.router(require_api_key, identity=access.id))
    app.include_router(suite_api.router)
    app.include_router(routes.router)
    app.include_router(app.state.notices.router(require_api_key, routes._me,
                                                Watches(app.state.push)))  # fmt: skip
    app.include_router(files_router(TasksFiles(app.state.tracker), require_api_key))
    app.include_router(links_router(app.state.links, access.id, app.state.link_sync.hooks(),
                                    require_api_key, routes._me))  # fmt: skip
    app.include_router(
        search_router("Tasks", finder(app.state.tracker), require_api_key, "/api/search/items")
    )
    app.include_router(routes.mcp)
    _mount_frontend(app, settings)
    return app


async def _empty_trash_daily(app: FastAPI) -> None:
    while True:
        try:
            gone = app.state.tracker.db.purge_older_than(app.state.settings.trash_days * 86400)
            if gone:
                log.info("Emptied %d task(s) and note(s) from the trash", gone)
            app.state.tracker.attachments.sweep()
            app.state.push.prune()
        except Exception:  # noqa: BLE001
            log.exception("Emptying the trash failed")
        await asyncio.sleep(86400)


def _pusher(app: FastAPI):
    """Notifications for the user also go to their phone through ntfy (when it's set up)."""

    async def push_note(n: dict) -> None:
        notifier = app.state.notifier
        if not notifier.can_push(n["watcher"]):
            return
        base = (app.state.tracker.settings().get("app_url") or "").rstrip("/")
        click = f"{base}/?task={n['task_key']}" if base and n["task_key"] else ""
        link = f"/browse/{n['task_key']}" if n["task_key"] else "/"
        try:
            await notifier.push(n["title"], n["message"], tags="eyes", click=click,
                                to=n["watcher"], kind="watch", link=link)  # fmt: skip
        except NotifyError as exc:
            log.warning("Notification push failed: %s", exc)

    return push_note


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serve the built React app, falling back to index.html for client-side routes."""
    static = settings.static_dir
    index = static / "index.html"
    if not index.exists():
        return

    if (static / "assets").is_dir():
        app.mount("/assets", ImmutableStaticFiles(directory=static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path.split("/", 1)[0] in ("api", "mcp"):
            raise HTTPException(404, "Not found")
        candidate = (static / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(static.resolve()):
            return FileResponse(candidate, headers=NO_CACHE)
        return FileResponse(index, headers=NO_CACHE)


NO_CACHE = {"Cache-Control": "no-cache"}


class ImmutableStaticFiles(StaticFiles):
    """Vite bundles have content hashes in their names, so they can be cached forever."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response
