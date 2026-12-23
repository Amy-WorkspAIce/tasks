# Notes for AI coding assistants

**Tasks** is an Amy-WorkspAIce app: to-dos, a Jira-style tracker and notes in one, that Amy can
work in (ADR-0012 in the strategy repo). Read `docs/design.md` first.

- Same stack as the other suite apps: Python/FastAPI backend, React/Vite/TS frontend, SQLite in
  `/data` (relational tables, see `app/db.py`), one container, port 8530.
- All rules live in `app/service.py` (Tracker), shared by the API and the tools. Every task
  change goes through it so the activity log stays complete (sprint reports are rebuilt from
  it). Recurrence is `app/recur.py`, reminders and ntfy `app/notify.py`, AI helpers
  `app/assist.py` (AI suggestions are always reviewed by the user before anything is made).
- New task columns go in `db.MIGRATIONS` so older databases get them on start.
- Amy reaches Tasks through MCP at `/mcp` (`amy_common.mcp`, a small server of our own, not the
  SDK; `app/tools.py` holds the tools). The hub registers it with the AI Platform because
  `amy-app.json` has `"mcp": "/mcp"`. Keep tool results short and errors written as advice to
  the model.
- Any AI inside the app goes through the AI Platform's API at `AMY_AI_URL` with `AMY_AI_KEY`
  (optional). Never load models here.
- Shared code comes from `amy-common` (https://github.com/Amy-WorkspAIce/common), pinned to a
  release tag in `backend/pyproject.toml`: `ai`, `mcp`. Fix bugs there, not with a local
  copy; while working on both, `pip install -e ../common` into this venv.
- Brand: follow https://github.com/Amy-WorkspAIce/brand (tokens, fonts and logos are vendored
  in `frontend/src/brand` and `frontend/public/brand`). Name: `Amy-WorkspAIce`.
- Checks: `ruff check . && ruff format --check . && pytest` in `backend/`; `npm run build` in
  `frontend/`.
- License is AGPL-3.0-or-later (public repo); only add dependencies with compatible licenses.
- **No comments in code** (ADR-0018). Explain with clear names, and Python docstrings or JSDoc
  on declarations. A workaround, to-do or known limit goes on a card in the AMY backlog, never
  in a comment. Linter directives (`# noqa`, `# type: ignore`, `// @ts-expect-error`) are fine.
  CI enforces it: `python scripts/no_comments.py` (Python, YAML, TOML, shell, Dockerfiles) and
  `node ../scripts/no-comments.mjs` from `frontend/` (TS, JS, CSS, HTML).
- Scripts print UTF-8 (AMY-186): every Python script's entry point calls `utf8_output()` first, which reconfigures stdout and stderr to UTF-8 with `errors="replace"` (copy it from `scripts/no_comments.py`), so non-ASCII text can't crash on a Windows console or a pipe. Node scripts already write UTF-8.
- **Browser tests** (AMY-201): a new screen or flow ships with a Playwright spec in `frontend/e2e/`, using `@amy-workspaice/suite/testing` (`screenTests` for "opens cleanly and fits a phone", plus a flow test for what it does). CI runs them at desktop and phone sizes through common's shared `e2e.yml` workflow; screenshots are a CI artifact. Run them locally with the app on its port: `node e2e/seed.mjs && npx playwright test`.
