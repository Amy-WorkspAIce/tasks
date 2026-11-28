"""Application entrypoint: ``uvicorn app.main:create_app --factory``."""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__, routes, tools
from app.ai import AIClient
from app.assist import Assistant
from app.config import Settings, get_settings
from app.db import Database
from app.mcp import McpServer
from app.notify import Notifier
from app.security import load_or_create_api_key
from app.service import Events, Tracker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, http: httpx.AsyncClient | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        loops = [asyncio.create_task(_empty_trash_daily(app)),
                 asyncio.create_task(app.state.notifier.run())]  # fmt: skip
        yield
        for loop in loops:
            loop.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await loop
        await app.state.http.aclose()

    app = FastAPI(title="Tasks", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.api_key = load_or_create_api_key(settings)
    app.state.http = http or httpx.AsyncClient(timeout=30)
    app.state.tracker = Tracker(Database(settings.data_dir / "tasks.db"), Events())
    app.state.tracker.ensure_default()
    app.state.notifier = Notifier(app.state.tracker, lambda: app.state.http)
    app.state.ai = AIClient(settings.ai_url, settings.ai_key, app.state.http)
    app.state.assistant = Assistant(app.state.tracker, app.state.ai)
    app.state.mcp = McpServer(
        "Tasks", __version__, tools.INSTRUCTIONS, tools.tools(app.state.tracker)
    )

    app.add_middleware(GZipMiddleware, minimum_size=2048)
    app.include_router(routes.public)
    app.include_router(routes.router)
    app.include_router(routes.mcp)
    _mount_frontend(app, settings)
    return app


async def _empty_trash_daily(app: FastAPI) -> None:
    while True:
        try:
            gone = app.state.tracker.db.purge_older_than(app.state.settings.trash_days * 86400)
            if gone:
                log.info("Emptied %d task(s) and note(s) from the trash", gone)
        except Exception:  # noqa: BLE001 - never stop the loop
            log.exception("Emptying the trash failed")
        await asyncio.sleep(86400)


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
