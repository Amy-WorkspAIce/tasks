# Tasks: design

## One app for to-dos, projects and notes

A to-do list and a Jira-style tracker are the same thing at different sizes: a task with a
due date and a checkbox, or a task with a status column, sprint, points and subtasks. So there
is one task model, and the personal list is just a project (`ME`, created on first start) that
"My day" and quick add default to. Notes live here too, because the notes that matter most
are about the work (meeting notes, plans) and link to tasks by key. See strategy ADR-0012.

## Storage (app/db.py)

One SQLite database (`/data/tasks.db`), relational rather than JSON blobs, because the views
are queries (due this week, assigned to Amy, in this sprint):

- `projects` (key, name, `statuses` JSON: `[{id, name, category: todo|doing|done}]`,
  `next_number`), `sprints` (planned → active → closed, one active per project).
- `tasks`, numbered per project (WEB-12); `rank` orders a status column; `done_at` is set
  when a task enters a done-category status and cleared when it leaves, so "open" never
  depends on status names. Labels and the checklist are JSON columns.
- `comments`, and `activity`: every field change (who, old, new), which is how the UI shows
  what Amy did.
- `notes` with `note_revisions` (the user's edits coalesce for 10 minutes; Amy's always start
  a new revision; 100 kept).

Deleted tasks and notes keep a `deleted_at` (the trash) and are purged after 30 days.

## Board order

Moving a card sends `{status, after}`; the server gives it a rank halfway between its new
neighbours (or one past the end), so a move touches one row. New tasks go to the top of
their column.

## Quick add (app/quick.py)

Tokens are taken out of the line in order: `!priority`, `#labels`, `@assignee`, `+PROJECT`,
then the first date phrase; what's left is the title. "Today" is the server's date, so set `TZ`
on the container.

## Amy (app/tools.py)

Tools take keys (WEB-12, WEB) and status names, not ids, and answer in compact lines like
`WEB-12 [In progress] !high Fix login — @amy, due 2026-12-01, #auth, checklist 1/3`, so a
list of 200 tasks stays readable. `my_day` is the starting point. `create_tasks` takes a list
(planning a project is one call) and says which were created before a failure. Assignee "me"
is the user and "amy" is Amy. Only deleting asks first; everything else is in the activity
log and can be undone by hand.

## Later

- Recurring tasks, reminders (through the AI Platform's notifications), time tracking.
- Task relations (blocks, duplicates), custom fields, burndown charts.
- Links into Docs, Sheets and Slides; in-app AI ("break this down", "summarize the sprint").
