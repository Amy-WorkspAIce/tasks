# Tasks: design

## One app for to-dos, projects and notes

A to-do list and a Jira-style tracker are the same thing at different sizes: a task with a
due date and a checkbox, or a task with a status column, sprint, points and subtasks. So there
is one task model, and the personal list is just a project (`ME`, created on first start) that
"My day" and quick add default to. Notes live here too, because the notes that matter most
are about the work (meeting notes, plans) and link to tasks by key. See strategy ADR-0012.

## Accounts and sharing (app/access.py)

People sign in through the hub (ADR-0010): the hub generates `AMY_HUB_SECRET` for Tasks (its
manifest declares `identity_env`), and Open passes a token naming the hub account, signed with
it (HMAC-SHA256, two minutes, used once). Tasks checks it and starts its own 30-day session
(`tks_...`, stored hashed). The API key is the *service*: Amy and scripts see everything, and
"me" means the owner for it.

- **Who sees what.** Projects and notes have an `owner`. `shares` gives a person (or `*`,
  everyone signed in) `viewer` or `editor` on a project, a task or a note. A task shared alone
  makes its project's name and columns visible (role `guest`) but no other tasks. Notes are also
  open to whoever can see their project.
- **Where it's enforced.** In the Tracker (`project()`, `task()`, `note()` take the role they
  need, lists filter by `visible()`), so the API and the tools share it. Who the request is for
  is a context variable set by authentication (`access.current()`); outside requests (loops,
  Amy) it's the service.
- **Before accounts.** Old data has no owner. The first hub admin to sign in claims it, and the
  `me` in assignees, watches and notifications becomes their username. Everyone gets a personal
  project (key from their username) the first time they sign in.
- **Events** go only to people who can see them (activity, stream, live changes), and watchers
  who lost access aren't notified. Webhooks and app settings are for hub admins.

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
then "start <date>" (start date), "someday", "due/by <date>" or else the first date phrase
(due date); what's left is the title. "Today" is the server's date, so set `TZ`
on the container.

## Amy (app/tools.py)

Tools take keys (WEB-12, WEB) and status names, not ids, and answer in compact lines like
`WEB-12 [In progress] !high Fix login — @amy, due 2026-12-01, #auth, checklist 1/3`, so a
list of 200 tasks stays readable. `my_day` is the starting point. `create_tasks` takes a list
(planning a project is one call) and says which were created before a failure. Assignee "me"
is the user and "amy" is Amy. Only deleting asks first; everything else is in the activity
log and can be undone by hand.

## Recurring tasks (app/recur.py)

A rule is `{unit: day|week|month|year, every, days?, monthday?, from: due|done}`, stored as
JSON on the task; words ("every monday and thursday", "every month on the last day") parse
into it. Finishing a repeating task creates the next one (same details, checklist reset, next
due date, the reminder shifted by the same number of days) and records it in `next_id`, so
reopening and finishing again doesn't make a second one. On schedule (`from: due`) skips
occurrences already in the past; `from: done` counts from the finishing day. Month days past
a month's end land on its last day (31 means "last day").

## Reminders (app/notify.py)

`remind_at` is a local date and time (`YYYY-MM-DDTHH:MM`, the container's `TZ`). A loop
checks once a minute: due reminders are marked sent, published as a `reminder` event (the
page shows a toast with snooze, and a browser notification when allowed), and pushed to ntfy
if a topic is set (`Title`, a `Click` link back when the app's address is set, bearer token if
given). Changing `remind_at` or snoozing re-arms it. The optional daily digest goes out once
per day at the chosen time, listing overdue and due-today tasks for the user. ntfy because
it's free, open source, self-hostable and has phone apps; no account needed.

## Time, relations, custom fields, links

- `time_entries`: a timer is an entry with `start` and no `end` (one at a time: starting one
  stops the other); stopping sets `minutes`. Manual entries have only `minutes`. Totals sum
  both (running timers count up to now).
- `relations (task_id, kind, other_id)` with kinds blocks, duplicates, relates; "blocked by"
  and "duplicated by" are the same rows read from the other end. A task is `blocked` while a
  task that blocks it is open, or while its `blocked_reason` is set (computed in the task
  query). The board's Blocked column is a view of `blocked`, not a status.
- Custom fields: definitions on the project (`fields`), values on the task (`custom`, by field
  id). Values are checked by type; tools accept field names. Filtering is `field.<name>=value`.
- `links`: `{url, title, kind}`; kind (docs, sheets, slides, link) comes from the address
  (`/w/` is Sheets; ports 8500/8510/8520 or the host name tell the rest).

## Smart views, filters and reusable lists (app/smart.py)

- "Yours" in the smart views: every task in a list you can see, plus project tasks assigned to
  you. Today also takes in started tasks (start date reached) and in-progress ones.
- Today and This evening are per person (`task_plans`: username, task, day, evening), so
  planning a shared task changes nothing for anyone else. A plan from an earlier day stays in
  Today until the task is done or taken out.
- Your own order in Today and This evening is `task_plans.ord`. Dragging a task plans it for
  today at that place and numbers the rest of that part again; tasks that were only there
  because they're due or started get an order-only row (`only_order = 1`) that sorts them
  without counting as a plan, so it never pulls a task into Today. Old order-only rows are
  cleared the next time you reorder. Overdue tasks keep their due-date order.
- Filters can be sorted and grouped (`filters.sort`, `filters.grp`, or `sort:`/`group:` in
  the query, which win). Sorting and grouping never change which tasks match, so counts stay
  the same. Groups come back as ids so each task is sent once.
- Task rows carry `project_name`, and notifications name list tasks by title and list
  ("Milk · Groceries") since they have no key. Phone push titles that aren't plain ASCII are
  sent RFC 2047-encoded, which ntfy decodes.
- Upcoming adds the next occurrences of repeating tasks (from `recur.step`) without storing
  them; only the real next one can be dragged.
- The filter language is parsed in Python (`parse`) and run over the tasks the person can
  see: terms joined by `&` and `|` (and binds tighter), `-` or `not` to negate, plain words
  search titles. Without a word about being done, a filter shows open tasks only.
- List templates store titles, labels, checklists and subtasks (up to three levels, 300
  items); built-in ones live in code. Uncheck all reopens each finished task with the usual
  complete call, so automations and the activity log see it.

## Lists and projects (ADR-0014)

- A project has a `kind`: `list` or `project`. It only changes the face: a list's tasks keep
  their statuses, sprints and points in the database, so switching back loses nothing. Tasks
  carry `project_kind` so rows elsewhere (My day, search) can hide keys for list tasks.
- Turning a list into a project needs no mapping: every list has the default workflow, and
  ticking a task off moves it to the first done status (unticking to the first to-do one).
- The migration that adds `kind` makes personal projects (and a ME from before accounts)
  lists. New people's own list is called Inbox.
- Lists made without a key get one from the name: the first four letters (GROC), then GROC2…

## The list view

- The list and the board share one order: `rank`. The list sorts a project's tasks by rank
  across every status, and the board sorts each column by the same rank, so moving a task in
  one keeps the other in step.
- `reorder` places a task among its siblings (same project and parent), whatever their status;
  `move` places it inside one status column. New tasks from the list's add box go last.
- `reorder` with `parent` moves a task under another one and places it in one change, so the
  history shows one move. Changing the parent any other way (the panel, Amy's update_task)
  puts the task last among its new siblings.
- Tab and Shift+Tab nest only while a title is being typed: elsewhere Tab keeps moving the
  focus, so keyboard users aren't trapped. On a task row Alt+arrows move and nest it, and the
  ⋯ menu does the same for touch and screen readers (a long press already starts a drag).
  Which tasks are folded is remembered per browser (`amy.tasks.listFolded.<KEY>`).

## Start dates, the timeline and history (app/timeline.py)

- `start` is when to begin and `due` the deadline; a start after the due date is refused.
  `someday` parks a task without a date and is cleared when it gets one. My day keeps tasks
  starting later and someday ones out of its groups (`available` in `list_tasks`).
- Milestones are a task type: one date (`due`), drawn as a diamond.
- Nothing extra is stored for history: `started_at` is the first move into an in-progress
  status (or creation, if it was made in progress), and time in each status comes from the
  status changes in the activity log, so older tasks get a timeline too.

## Sprint reports

Rebuilt from the activity log, so nothing extra is stored: a task joined the sprint when it
was created in it or when its sprint changed to it, left when the sprint changed away (or the
sprint closed), and finished at `done_at`. Each day's remaining work is the size (points, or
task count when nothing is estimated) of tasks in the sprint and not done by the end of that
day; the ideal line runs from what was committed at the start to zero at the end. The chart
is our own SVG: one axis, the remaining line in a validated colorblind-safe color per theme,
the ideal as a dashed neutral reference, a legend, a hover readout and a table.

## AI helpers (app/assist.py)

Through the AI Platform's OpenAI-compatible API (`AMY_AI_URL`, `AMY_AI_KEY`; the client is
the suite's shared `amy_common.ai`, asking for the writing model chosen once in the AI Platform). Five jobs: break down a task, draft a description, plan my day, summarize a
sprint, and pull action items out of a note. Each returns suggestions the user reviews before
anything is created. JSON answers are found inside whatever the model wraps them in. The
model is the one picked in Settings, else the first chat model listed.

## Push (app/push.py)

Everything that changes goes through `Tracker._changed`, which builds a typed **event** and
records it once in `event_log`:

```json
{"id": 812, "type": "task.completed", "types": ["task.completed", "task.status_changed", "task.updated"],
 "kind": "task", "by": "amy", "at": "2026-12-12T09:30:00+00:00",
 "task": {"key": "WEB-12", "title": "...", "status_name": "Done", "assignee": "me", "url": "..."},
 "project": {"key": "WEB", "name": "Website"},
 "changes": [{"field": "status", "old": "doing", "new": "done"}]}
```

A change can carry several types, most specific first, so a subscriber to `task.assigned` and
one to `task.*` both get a change that also moved the task. `note.updated` is sent at most once
a minute per note and author (autosaves would flood subscribers). From the log:

- **Watches** (`watches`): a watcher (`me`, `amy`, a name) follows a task or project, optionally
  only some types. Matching events by someone else become `notifications` (an inbox with unread
  counts); the user's also go to ntfy and pop up in open pages. Tasks assigned to `me` are
  watched implicitly (Settings: `watch_assigned`), and whoever a task is assigned to hears about
  it.
- **Webhooks** (`webhooks`, `deliveries`): each matching event becomes a delivery, sent by a
  background loop (woken at once when there's news) as `POST` with the event JSON and headers
  `X-Amy-Event`, `X-Amy-Delivery`, `X-Amy-Timestamp` and `X-Amy-Signature: sha256=<hex>`, the
  HMAC-SHA256 of `<timestamp>.<body>` under the webhook's secret. Any 2xx is success; otherwise
  it's retried after 1 min, 5 min, 30 min, 2 h and 6 h, then given up. Twenty failures in a row
  switch the webhook off (switching it on again resets that). Each delivery is claimed before
  sending, so two senders never send one twice; a restart resends anything caught mid-send.
- **Stream** (`/api/stream`): subscribers get the full events live, with SSE `id:` lines;
  reconnecting with `Last-Event-ID` replays what was missed (it subscribes first, then replays,
  then skips anything replayed).

Event log, deliveries and notifications are kept 30 days.

Verifying a delivery (Python):

```python
import hashlib, hmac
expected = "sha256=" + hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
ok = hmac.compare_digest(expected, request.headers["X-Amy-Signature"])
```

Webhook URLs may point at the local network on purpose (self-hosted automations), so there is
no address filtering; only someone with the app's key can add one.

## Day plan and calendars (app/planner.py)

A time block is `(username, day, start minutes, minutes, task?, title)`: blocks are each
person's own and never shared, and a block on a task the person can no longer see is hidden.
Adding a block to a later day sets the task's plan date, so the day plan and Today agree.
Suggest a plan is pure: it fits the day's tasks (Today's order for today; due, start or plan
date for a later day) into working hours minus blocks and timed events, from now for today,
and returns blocks; only `accept` writes.

Calendar events come from `EventSource`s (`async events(username, first, last)`). The ICS
source keeps each calendar's last body for 15 minutes and expands recurrences with
`recurring-ical-events`. `safe_fetch` (the suite's `amy_common.fetch`, AMY-191) allows http(s)
and webcal only, resolves the host once and refuses any address that isn't public (loopback,
private, link-local, metadata, carrier-grade NAT) unless the host is in `AMY_FETCH_ALLOW_HOSTS`
(or the older `AMY_CALENDAR_ALLOW_HOSTS`), connects to the address it checked (so a DNS answer
that changes between the check and the connect can't reach the network), follows at most 3
redirects checking each hop, and stops at 2 MB or 10 seconds. Links to attach and ntfy topics
go through it too. A future Calendar app is another `EventSource`; nothing else changes.

The feed out is a random token per person in `calendar_feeds`; the public route acts as that
person, so the feed holds only what they can see. A new token replaces the old one.

## Weekly review (app/review.py)

`reviews(username, ISO week)` holds the steps marked done and when it was finished, so a review
can be left and resumed. The steps' items are computed when asked (Inbox = the personal list's
undated, unplanned top-level tasks; lists and projects with open tasks and no change in 14
days). The report counts what the person finished; numbers and trends come only from the
private progress stats, and only when those are on. The reminder rides the notify tick: once a
week, on the chosen day and time, if the review isn't finished.

## Later

- Task templates, reminders for others (needs accounts), calendar view.
- Per-person ntfy settings: today ntfy (reminders, digest, watch pushes) is the main user's;
  others get notifications in the app.
- A timer per person (the running timer is shared).
- Cross-app: show a linked doc's title and status from its app (needs app-to-app keys from the
  hub).
