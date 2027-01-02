# Tasks

To-dos, a project tracker and notes for [Amy-WorkspAIce](https://github.com/Amy-WorkspAIce), in
one app: a personal to-do list like Todoist and a board with sprints like Jira, plus Markdown
notes. **Amy works in it too**: ask in chat ("what's due this week?", "break the launch into
tasks and put them in a sprint", "take notes from this meeting", "mark WEB-12 done") and Amy
plans, updates and checks off your work. Everything Amy changes shows in the task's activity.

## Plan the day, review the week (v0.30)

One loop: plan the day in time blocks, do the work, then look back over the week.

- **Day plan** (AMY-104): turn on **Day plan** on Today for an hour grid next to your list.
  Drag a task onto an hour (on a phone, hold it first), press **Add**, or ask for **Suggest a
  plan**: it fits the day's tasks into your working hours around your calendar and shows the
  blocks to accept or discard. Move a block by dragging it, make it longer from its bottom edge,
  or use the keyboard (Alt+Up/Down moves, Alt+Shift+Up/Down resizes, Delete removes). A block is
  30 minutes, or the task's estimate if your estimates are hours (Settings). Putting a task on a
  later day plans it for that day.
- **Your calendars in the plan:** paste a calendar's private ICS address (Google, Outlook,
  Apple, Nextcloud) in Settings → Calendars and day plan. Tasks only reads it, keeps a copy for
  15 minutes, and fetches it safely: http(s) only, 2 MB and 10 seconds at most, redirects
  checked, and never an address inside your network unless an admin lists the host in
  `AMY_FETCH_ALLOW_HOSTS`. Each person's calendars are their own.
- **Your tasks in your phone's calendar:** turn on the feed for a private address with your
  dated tasks (all day) and time blocks. Anyone with the address can read it; make a new one to
  cut off the old. Set the app's address (Settings → Reminders) for a full link.
- **Weekly review** (AMY-106): five steps, each with what needs a decision and one-tap actions:
  empty your Inbox, deal with what's overdue, look at the week ahead, go over Someday, and lists
  and projects quiet for 14 days. Leave and come back where you were; a dot in the sidebar says
  when it's due, and ntfy can remind you on the day and time you pick.
- **Your week** (AMY-164): what you finished in the last 7 days; numbers (the week before,
  your streak, by project) only when your private progress stats are on; and, with AI connected,
  **Summarize my week** writes a short report.
- **Amy** can `plan_my_day` (a suggestion first, saved only when you say so), `list_blocks`,
  `add_block`, run through `week_review` and tell you `my_progress`. The morning ntfy list now
  has the day's blocks, and Home's My day shows today's plan and your week in one line.
- **Code in Markdown** (AMY-187): code blocks in descriptions, comments and notes are
  highlighted, and `mermaid` blocks are drawn as diagrams.
- **Ready for a Calendar app:** calendar events come through one small source interface
  (`EventSource` in `planner.py`), so a future Amy Calendar can plug in beside the ICS feeds.

## Bots that work for someone (v0.28)

- **No scopes, no access** (AMY-129): a hub service account may only do what its scopes list. A
  grant from an Admin Dashboard too old to send scopes may do nothing (a 403 asks to update the
  Admin Dashboard), and a key given only a role gets least privilege: a viewer reads, an editor
  reads and writes, never `projects:admin`.
- **A bot makes only what its grant names** (AMY-182): a hub service account may create a
  project or list only if its Tasks grant names the key, even before it exists
  (`amy.py request --app tasks:SBE:editor`); anything else is refused, naming the grant to add.
  A project someone makes later with that key is shared with the bot at its role.
- **Making that project needs no admin right** (AMY-249): with an editor grant, "Change tasks"
  (`tasks:write`) is enough to make a project the grant names, and only that one. Its sponsor
  then owns it and the bot is its editor, so changing its settings or sharing it still needs
  `projects:admin`. A viewer grant can't make it. The hub's note for a project that doesn't
  exist yet says whether the bot may make it or what it lacks.
- **Load a board in one call** (AMY-250): `POST /api/tasks/batch` (and Amy's `create_tasks`)
  makes up to 500 tasks at once, all or nothing, with epics, stories and subtasks pointing at
  each other by `ref`. `dry_run` lists every problem, or the keys the tasks would get.
- **What a bot makes is shared with its sponsor** (AMY-183): the person who made or approved the
  account in the hub gets editor on the projects and notes the bot creates (the install's owner
  if there is none); the response says who (`shared_with`). The bot stays the owner, unless
  it made a project without `projects:admin` (AMY-249).
- **Answering forms has its own scope** (AMY-185): `forms:answer` opens and sends members-only
  forms; managing them stays with `projects:admin`.

## Phones and customizing (v0.18)

- **Phones:** the board shows one column at a time and snaps as you swipe; long project names
  wrap; menus open as bottom sheets; the calendar lists the day you tap (with a date field to
  move a task); every screen is checked at 360, 390 and 430 px wide (and sideways) in CI, with
  screenshots kept as a build artifact (`frontend/e2e`, AMY-118).
- **Drag and drop on phones:** hold a card for a moment, then drag it to another column or
  day; the board scrolls when you reach its edge. The mouse works as before (AMY-84).
- **Admins can turn parts off** in the Admin Dashboard (Apps → Customize): the calendar,
  notes, activity and AI help (AMY-87).

## Features (v0.17)

- **Notes for Home** (v0.17): `GET/PATCH/DELETE /api/files` lists the notes you can see, with
  projects as folders, for the Home app. Home also shows your tasks due and your notifications
  on its My day page. It calls Tasks with a 5-minute access token from the hub, as you.
- **Board settings** (v0.16): the gear on the board picks which **columns** it shows (hide Done,
  say), how long finished tasks stay, **compact cards**, and which parts cards show; group and
  sort are saved with them. Settings are kept on the server, so every device shows the same
  board. The project's owner (or a hub admin) sets its **default**; anyone can keep their own
  and go back to the default later. A "N hidden" chip opens the menu, and a task moved into a
  hidden column says so, with **Undo**. Hidden columns only leave the board: their tasks stay
  in lists, search, Today and counts.
- **Empty groups** (v0.33): on a grouped board, a row with no card left once filters, hidden
  columns and the finished-task window are applied is hidden (on by default; **Hide empty
  rows** in the gear), so grouping by epic with Done hidden shows only epics with work left.
  **Hide empty columns** does the same for columns (off by default: an empty column is still a
  step to drop cards into). A line under the board says how many are hidden, with **Show
  them**. Row counts count only the cards you can see (the rest are "in hidden columns" on
  hover). My day already hides its empty sections; search and saved views only make groups
  that have tasks.
- **Scopes for service accounts** (v0.16): every API route and Amy tool belongs to a scope
  (`tasks:read`, `tasks:write`, `notes:read`, `projects:admin`...; the list is in
  `amy-app.json` and `GET /api/scopes`). A service account only gets what its scopes allow, on
  the projects it was given; key, account and backup routes are never open to one. A refusal
  names the missing scope. Keys from before keep what their role allowed (viewer: reads;
  editor: everything).
- **Accounts on amy-common** (v0.16): sign-in, sessions, service keys and shares come from the
  suite's shared `amy_common.identity` (as in Docs); the tables and data are unchanged.
- **Calendar** (v0.12): each project has a **Calendar** tab, a month of its tasks by due date
  (the board's filters apply). Drag a task to another day to reschedule it, click to open it.
  Today is marked, overdue tasks have a red edge, finished ones are struck through, the active
  and planned sprints are shaded, and the week starts on your locale's first day.
- **Templates and intake forms** (v0.11): a project's **Templates and forms** (in its settings)
  fill in new tasks: type, priority, status, assignee, labels, description and checklist. Pick
  one from **New from template** on the board. Add questions and turn the template's **form** on
  (for hub members, or anyone with the link), and people ask for things without seeing the
  board: each answer goes where the question says (title, description, due date, priority, a
  label or a custom field), the task lands on the board, and the person gets its key and a
  private link to follow its status. Public forms are rate limited and have a bot trap; a new
  link can replace a leaked one.
- **Linked documents' real titles** (v0.10): links to Docs, Sheets and Slides show the item's
  current title from its app (a title you typed stays in front of it), and are struck through
  when the item was deleted. The hub connects Tasks to the apps installed next to it (update
  Docs, Sheets and Slides, then Tasks).
- **GitHub links** (v0.9): list a project's repos (`owner/name`) or whole users/orgs (`owner`) in
  its settings, and each task shows the pull requests (open, draft, merged, closed), branches and
  commits that mention its key (WEB-12) in a title, body, branch name or commit message. Tasks
  asks GitHub when the task is opened (cached 5 minutes), so no webhook is needed. Public repos
  work without a token; for private ones an admin adds a GitHub token in Settings (or
  `AMY_GITHUB_TOKEN`).
- **Attachments** (v0.8): add files to a task with **Add files**, by dropping them on the task, or
  by pasting a screenshot anywhere in it. Images show as thumbnails; everything else as a file
  you open or download. Up to `AMY_MAX_UPLOAD_MB` (25 MB) each, kept in the data volume (and its
  backups), in the task's history, and removed when the task is emptied from the trash. Amy sees
  them listed on the task, and can attach files herself (`attach_file`).
- **Pictures inside descriptions and comments** (v0.13): `![caption](attachment:<id>)` shows an
  attached picture in place (click it for full size); `[name](attachment:<id>)` links any other
  attached file. Paste or drop a picture or file into the description or a comment while
  writing: it's attached and the reference is put where the cursor was.
- **Service keys** for scripts and AI agents (Settings, admins): each key acts as a named
  **bot** (e.g. "Claude", "CI") shared as viewer or editor on the projects you pick. It sees
  nothing else, everything it changes is credited to it, and it's listed in those projects'
  sharing. Rotate or revoke any time; works for the API and `/mcp`.
- **Hub service accounts** (v0.7): accounts made in the hub (one `amy_...` key for every app)
  show up here too, marked "from the hub". The hub sends their name, key hash and projects;
  their keys are rotated and revoked in the hub.
- **Board views.** Group the board into swimlanes by **epic** (each epic a collapsible lane with
  its progress; drag a card into another lane to move it to that epic), assignee, priority, type
  or label, and sort cards by board order, priority, due date, newest, recently updated or title.
  Your choice is remembered per project. Cards show their epic when not grouped by it.
- **Task view.** Opening a card shows a wide two-column view: title, description, checklist,
  subtasks, links and comments/history on the left; status, details (assignee, priority, type,
  epic, labels, custom fields), planning (sprint, due, estimate, reminder, repeat) and time on the
  right, with the epic in the breadcrumb.
- **People from Directory.** With Directory installed, assignees and comment authors show the
  name and photo from their own card there, and clicking a name opens the card.
- **Accounts and sharing.** Open Tasks from the hub and you're signed in with your hub account
  (hub v0.6+). Everyone gets their own to-do list; projects, single tasks and notes belong to
  whoever made them and can be **shared** (the Share button) with other hub users, or everyone,
  as **viewer** (read only) or **editor**. Only owners share, rename or archive. Everything
  shared with you is under **Shared with me**. Data from before accounts goes to the first hub
  admin who signs in. The API key (Amy, scripts) still sees everything.
- **Push: watch, get told, hook in.** Every change is an event (`task.status_changed`,
  `task.assigned`, `task.commented`, `sprint.started`... see `/api/event-types`), kept for 30 days:
  - **Watch** a task or a whole project (the eye button): when someone else (like Amy) changes
    it, the bell shows it, open pages pop a notice, and ntfy pushes it to your phone. Tasks
    assigned to you are watched without asking.
  - **Activity**: a feed of everything that changed, by project.
  - **Webhooks** (Settings): other systems get matching events POSTed as JSON, signed with a
    secret, retried with backoff until accepted, with a delivery log, resend and a test button.
  - **Stream** (`/api/stream`): live server-sent events for programs, filtered by project, task
    or event type, that pick up where they left off after a disconnect.

- **Smart views** (v0.26), across every list and project you can see (every task in your
  lists, plus project tasks assigned to you):
  - **Today** (was My day): overdue, due or starting today, in progress, and what you added to
    Today; the moon button moves a task to **This evening**. For you or for Amy. Drag tasks
    (or Alt+Up/Down) to put Today and This evening in your own order (v0.27): everyone sharing
    a list keeps their own order.
  - **Upcoming**: an agenda by day for the coming weeks, with the next times repeating tasks
    come round. Drag a task to another day to move it.
  - **Anytime**: everything open you can start now, by list and project; the sun button adds a
    task to your Today. **Someday**: parked tasks. **Logbook**: what you finished, by day.
  - Adding a task to *your* Today or evening is yours alone: it changes nothing for others.
- **Saved filters** (v0.26): type a filter like `due < next week & #home`, `@me p1`,
  `list:groceries | no date` or `done > last week` and see the matching tasks as you type, with
  what it was understood to mean. Save it with a name and color; pinned ones sit in the sidebar
  with a count. Sort results (due date, priority, newest, last changed, title) and group them
  (by list or project, due day, assignee, priority); a saved filter remembers both, and
  `sort:due` or `group:list` in the filter work too (v0.27). Amy can find tasks with a filter
  and save filters.
- **Which list a task is in** (v0.27): list tasks show no key, so rows in Today, the smart
  views, filters and search show the list's name, and notifications name the list ("Milk ·
  Groceries").
- **Reusable lists** (v0.26): **Uncheck all** reopens a list to use it again (groceries,
  packing). **Save as template** keeps a list (with subtasks, labels and checklists) to start
  new lists from; a few examples come built in (weekly groceries, packing for a trip, morning
  routine, moving house). In a shared list you see who added or ticked off each task, and
  **Notify me** tells you when someone adds to it.
- **Quick add**: one line becomes a task. `Pay rent friday !high #home @me +HOME` sets the due
  date, priority, label, assignee and project. Dates: today, tomorrow, a weekday, "in 3 days",
  "next week", "dec 5", "5 dec", 2026-12-05. `every monday`, `weekdays`, `every 2 weeks`,
  `every month on the 1st`, `every 3 days after done` make it repeat; `remind 9am` or
  `at 3pm` sets a reminder.
- **Recurring tasks**: finishing one schedules the next (fresh checklist, next due date, the
  reminder moved along), either on schedule or counted from when it was done.
- **Reminders**: a toast with snooze (10 min, 1 hour, tomorrow) and a browser notification
  when it's time, and a push to your phone. Under the hub, pushes follow each person's one
  setting for the suite in Home → Notifications (a topic set here before moves over by itself),
  and reminders and watch notifications also show in Home's one inbox, with read and done
  shared both ways (AMY-261). Installed alone, set an [ntfy](https://ntfy.sh) topic in
  Settings. Optional daily digest of what's overdue and due today.
- **Time tracking**: a timer per task (one at a time, shown in the sidebar) and time logged by
  hand; totals per task, sprint and project.
- **Progress** (v0.21, private, off until you turn it on): tasks you finished per day and per
  week, by project and label, today / this week vs last week / per day, and your streak. It
  counts tasks you finished and tasks assigned to you when they were done. Only you see it.
- **Automations** (v0.22, project Settings): "when a task moves to a status / is created
  (optionally only from a form) / is completed / passes its due date, and it has this label or
  title, then assign it, add a label, move it, set its priority, comment, or create a linked
  follow-up". Each rule can be switched off and has a log of what it did. Changes made by
  automations never start other automations, so rules can't loop. Owners and admins manage
  them; Amy can list and create them.
- **Lists and projects** (v0.25): one model, two faces. A **list** (groceries, errands) is a
  plain to-do list: it opens on the List view and hides statuses, sprints, points, the backlog,
  the timeline and task keys. A **project** is everything else Tasks does. The new dialog asks
  "a list or a project?" (lists need no key; one is made from the name), and a list or project's
  Settings can turn it into the other at any time without losing anything. Your own ME is a
  list, and new people start with an **Inbox** list. Amy can make lists and switch them too.
- **List view** (v0.24, a project tab next to Board): the project as a to-do list. Tick a
  task off, type in the box at the bottom and press Enter to add the next one, click a title to
  rename it, and drag tasks to reorder them (hold a task first on a phone, or press Alt+↑ /
  Alt+↓). Subtasks sit indented under their task and fold away; finished tasks fold into
  "N done" at the bottom. The order is the board's order, so each column keeps it too.
  (v0.32) While typing a title, **Tab** makes the task a subtask of the one above and
  **Shift+Tab** moves it back out; on a task, Alt+→ / Alt+← do the same. Drop a task on the
  middle of another to put it under it, or between the subtasks of another task to move it
  there. Each row's **⋯** menu (always shown on phones) moves, nests, un-nests and copies a link.
- **Links and keys** (v0.32): every task panel has **Copy link** (the share sheet on phones)
  and **Copy key**, also on plain-http addresses. Lists hide keys, but they still work: in
  links, search, Amy and quick add. In descriptions, comments and notes a key like `GROC-3`
  shows the task's title on lists (and on hover elsewhere); write `[[WEB-12]]` to show a
  project task's title next to its key.
- **Start dates and Someday** (v0.23): a start date says when to begin. Until then the task
  sits folded under **Starts later** in My day, and it shows in Today on the day it starts.
  **Someday** parks a task without a date. Quick add understands "start monday", "starts dec 5",
  "due fri", "by dec 30" and "someday". The calendar shows start days too, and you can drag them.
  A repeating task moves its start along with its due date.
- **Timeline** (v0.23, a project tab): tasks as bars from start to due, grouped under their
  epics (an epic without dates spans its tasks). Under each bar a thin line shows when the task
  was really worked on, taken from its history. Milestones (a task type) are diamonds, a line
  marks today, and arrows show what blocks what (red when the plan has a task starting before
  its blocker ends). Overdue bars are outlined in red and blocked ones are striped. Drag a bar
  to move it, drag its ends to change the start or due date, or drag across an empty row to
  schedule a task. Zoom by weeks, months or quarters; the board's filters apply.
- **History** (v0.23, the task's History tab): when it was created, started and finished, how
  long it waited and how long it took, how long it spent in each status, and each move. Amy's
  get_task includes the same summary.
- **Linked tasks**: blocks / blocked by / duplicates / relates to.
- **Blocked column** (v0.20): a task is blocked while an unfinished task blocks it, or when
  someone writes what it's waiting on (**Mark blocked…** in the task, or drag it into Blocked).
  Blocked tasks gather in a **Blocked** column before Done and keep their status, so they go
  back to their column once unblocked. Dragging one out clears what it was waiting on (a task
  blocker stays until that task is done or unlinked). The column can be turned off in the gear.
- **Custom fields** per project (text, number, date, choice, yes/no), shown on the board if
  you like and filterable.
- **Documents and links** on tasks; links to Docs, Sheets and Slides get their icon.
- **Burndown** for the active sprint (and every completed one) with a sprint report: done,
  not done, added after the start, time logged.
- **AI helpers** through the AI Platform: break a task down into subtasks, draft a
  description with acceptance criteria, plan my day, summarize a sprint, and turn a note's
  action items into tasks. Suggestions are shown for review before anything is created.
- **Projects** with keys (WEB, so tasks are WEB-1, WEB-2...) and their own workflow
  (statuses, each counted as to do, in progress or done).
- **Board**: columns by status; drag cards between and within columns; add cards in place;
  filter by words, label or assignee; show only the active sprint.
- **Overview and Insights**: the Overview has a ring of cards by status (click a status to list
  its cards); Insights shows opened vs closed per week, so you can see whether closing keeps up
  with new work (a reopen counts as opened again), with the close rate, plus cycle and lead
  time, where time goes and a cumulative flow chart. Filter by period, type, epic or assignee.
  The same numbers are in the API (`GET /api/projects/{key}/flow`, `keeping_up`; `GET
  /api/projects/{key}/overview`, `by_status`) and Amy's `flow_stats` tool.
- **Backlog and sprints**: plan sprints, move tasks in, start one, complete it (unfinished
  tasks move to the next sprint or back to the backlog). Points add up per sprint.
- **Tasks**: title, Markdown description, status, priority, type (task, bug, story, epic),
  assignee (you, Amy or a name), due date, labels, estimate, sprint, parent (epics and
  subtasks), checklist, comments and an activity log of every change.
- **Notes**: Markdown pages, on their own or in a project, pinned, saved as you type, with
  history. Task keys in notes (WEB-12) link to the task.
- **Import from Jira** (Settings): projects with their statuses, epics, issues and sub-tasks,
  comments, links, sprints, story points and (from Jira Cloud) attachments, from a Jira Cloud
  site (email and API token, used only while it runs) or a CSV export ("Export Excel CSV (all
  fields)", for Jira Server and Data Center too). Issues keep their numbers, and their Jira keys
  stay as aliases: `PH-12` in the API and Amy's tools, and `/browse/PH-12` on this site, still
  find the task under any project key. Running it again picks up where it stopped. People
  with an account of the same name get their tasks; others keep their Jira name.
- **Search** across tasks and notes; **trash** keeps deleted ones for 30 days. Live: changes
  from Amy or another tab show up right away.
- **Amy's tools (MCP)** at `/mcp`: `my_day`, `list_projects`, `create_project`, `list_tasks`,
  `get_task`, `create_tasks`, `update_task` (fields and checklist), `complete_task`,
  `add_comment`, `attach_file` (a link, text or base64), `list_attachments`, `delete_task` (asks first), `list_sprints`, `create_sprint`, `update_sprint`
  (start, complete), `sprint_report` (burndown and outcome), `link_tasks`, `unlink_tasks`,
  `log_time`, `start_timer`, `stop_timer`, `list_notes`, `read_note`, `create_note`,
  `edit_note` (find/replace, append, rewrite), `delete_note` (asks first), `recent_activity`,
  `watch`, `unwatch`, `notifications`, `list_webhooks`, `create_webhook`, `delete_webhook` (asks
  first). Tasks take `repeat`, `remind_at`, `custom_fields` and `links` too.

## Install

From the **hub**: install the AI Platform first, then Tasks. The hub connects Tasks to the AI
Platform (it appears under *Settings → Connected apps* there), and **Open** signs you in.

Standalone:

```bash
docker run -d --name amy-tasks -p 8530:8530 -v amy-tasks-data:/data ghcr.io/amy-workspaice/tasks
docker logs amy-tasks   # prints the generated API key once
```

Then connect it in the AI Platform: *Settings → Connected apps → Add*, URL
`http://<host>:8530/mcp`, and Tasks' API key.

| Variable | Default | |
|---|---|---|
| `AMY_API_KEY` | generated into `/data/secrets/api_key` | Key for the web UI, API and MCP. |
| `AMY_DATA_DIR` | `/data` | SQLite database and secrets. |
| `AMY_TRASH_DAYS` | `30` | Days deleted tasks and notes are kept. |
| `AMY_DOCS_URL`, `AMY_DOCS_KEY` (and `SHEETS`, `SLIDES`) | *(set by the hub)* | Docs, Sheets and Slides, for linked items' titles. |
| `AMY_GITHUB_TOKEN` | *(none)* | GitHub token for GitHub links on tasks (private repos); usually set in Settings instead. |
| `AMY_MAX_UPLOAD_MB` | `25` | Largest file that can be attached to a task. |
| `TZ` | UTC | Sets what "today" means for due dates, reminders and Amy's `my_day`. |
| `AMY_AI_URL`, `AMY_AI_KEY` | | The AI Platform, for the AI helpers (the hub sets them). |
| `AMY_FETCH_ALLOW_HOSTS` | *(none)* | Comma-separated hosts inside your network that calendar addresses, ntfy topics and attached links may point at (names, addresses or ranges like `192.168.50.0/24`; for example a Nextcloud or ntfy on your LAN). Suite-wide; the older `AMY_CALENDAR_ALLOW_HOSTS` still works. |

## API

All under `/api`, with `Authorization: Bearer <key>`, or a session from signing in through the
hub (an optional `X-Client` header tags the change events a tab causes). People see and change
only what they own or what was shared with them; the key sees everything:

| Method | Path | |
|---|---|---|
| POST | `/api/auth/hub` | `{token}` (from the hub's Open, `#amy-id=`): starts a session. No key needed. `POST /api/auth/sign-out` ends it. |
| GET | `/api/me`, `/api/users` | Who you are (`username, role, owner, accounts, personal_project`); people who've signed in. |
| GET/POST | `/api/service-keys` | (Admins) List service keys; create one `{name, projects: [keys], role: viewer\|editor}`: returns the `tsk_` key once. |
| PUT/DELETE | `/api/service-keys/{id}` | Change its projects, role and `scopes`; revoke it (its bot loses all access). |
| POST | `/api/service-keys/{id}/rotate` | A new key for the same bot; the old one stops working. |
| PUT/DELETE | `/api/service-keys/hub/{id}` | (The hub, with the API key) Add or update a hub service account `{name, key_hash, grants: {projects?, role?, scopes?}}`; remove it. Unknown scopes come back in `notes`. |
| GET | `/api/scopes` | Everything a service account can be given. |
| GET | `/api/service-accounts/me` | Who this key is, its `scopes` (null: not limited) and projects. |
| GET/PUT | `/api/projects/{key}/board-settings` | The board's view: `default`, `mine`, `effective`. PUT `{settings, which: mine\|default}`; `settings: null` goes back to the default. Settings: `hidden` (columns), `group`, `sort`, `done_days`, `compact`, `card_hide`, `blocked_column`, `hide_empty` (rows, default true), `hide_empty_columns` (default false). |
| GET | `/api/shared` | Projects, tasks and notes others shared with you. |
| GET/PUT/DELETE | `/api/shares/{project\|task\|note}/{ref}` | Who has it; `{username or "everyone", role: viewer\|editor}` to share; `?username=` to stop. |
| POST | `/api/shares/{project\|note}/{ref}/transfer` | `{username}`: give it away (you stay an editor). |
| GET/POST | `/api/projects` | List (`?archived=true`) or create (`{key?, name, kind?, description?, statuses?}`); `kind` is `list` or `project` (default). Without a key, one is made from the name. |
| GET/PATCH | `/api/projects/{key}` | One project with its open sprints; change name, description, statuses, `archived`, `kind`. |
| GET/POST | `/api/projects/{key}/sprints` | Sprints (`?closed=true` includes finished ones); plan one. |
| PATCH | `/api/sprints/{id}` | Rename, re-date, `state: active` (start) or `closed` (complete, `move_open_to`). |
| GET/PUT | `/api/me/progress?days=` | Your progress stats; `{enabled}` turns them on or off. People only. |
| GET/POST | `/api/projects/{key}/automations` | Automations; `{trigger: {on, status?, from_form?}, conditions?, actions: [{do, value}]}`. |
| PATCH/DELETE | `/api/automations/{id}` | Change (e.g. `{enabled: false}`) or delete; `GET .../runs` is its log. |
| GET/POST | `/api/tasks` | Find (`project, status, assignee, sprint=id\|active\|backlog, q, due=overdue\|today\|week\|none, label, priority, parent, blocked, available, field.<name>=value, include_done`) or create. Tasks have `start` and `someday`; `available=true` is what can be worked on now. |
| GET | `/api/projects/{key}/timeline` | Tasks in time: `start`, `due`, `started_at` and `done_at` (from the history), milestones and `links` (what blocks what). `?include_done=false` leaves finished ones out. |
| GET | `/api/tasks/{ref}/history` | The task's story: `created_at`, `started_at`, `done_at`, `waited`, `worked`, `in_status` (seconds per status) and `events` (created, started, moved, done, reopened, scheduled). |
| POST | `/api/import/jira/projects` | `{site, email, token}`: the projects on a Jira Cloud site, each with the key it would get here (`suggested`; `resume` if imported before). |
| POST | `/api/import/jira/csv` | A Jira CSV export (multipart `file`): its projects, and a `file` id to import within an hour. |
| POST | `/api/import/jira` | `{cloud: {site, email, token} \| file, projects: [{jira, key}], attachments?, people?: {jira name: username}}`: starts an import (202). |
| GET | `/api/import/jira/{id}` | How it's going: `state` (running, done, failed), `done`/`total`, per-project counts, `warnings`, `kept_names`. |
| POST | `/api/quick` | `{text, project?}`: quick add. |
| GET/PATCH/DELETE | `/api/tasks/{key}` | Details (comments, activity, subtasks), change fields, move to trash (`?forever=true` from the trash). |
| POST | `/api/tasks/batch` | Many new tasks in one call (AMY-250): `{tasks: [...], project?, dry_run?}`, at most 500. Each item has a task's fields plus `ref` (your own name for it in this call), `project`, `parent` (a ref, the key another item will get, or an existing key, in the same project), `section` (made if new), `sprint` and `relations` (`[{relation, task: ref or key}]`). Everything is checked first: 422 with every problem (`problems: [{index, ref, title, error}]`) and nothing saved; `dry_run` gives 200 with the keys the tasks would get; otherwise 201 and all of it is saved in one transaction, then events and webhooks follow for each task. |
| POST | `/api/tasks/{key}/move` | `{status, after}`: place on the board after another task (top if null). |
| GET | `/api/views/{name}` | `today`, `upcoming` (`?days=28`), `anytime`, `someday` or `logbook`, across every list and project; `?who=amy` for Amy's. |
| PUT | `/api/tasks/{key}/plan` | `{day, evening, after}`: put a task in your own Today (`day`: today, tomorrow or a date), its evening part, or out (`day: null`). `after` (a task key, `""` for the top) places it in your own order of Today or This evening. |
| GET | `/api/find?q=&sort=&group=` | Tasks matching a filter, with `description` (what it was understood to mean) and `count`; `sort` (due, priority, created, updated, title) orders them and `group` (list, due, assignee, priority) adds `groups` (`[{id, name, ids}]`). |
| GET/POST | `/api/filters` | Your saved filters (with counts) / save one `{name, query, color?, pinned?}`. |
| PATCH/DELETE | `/api/filters/{id}` | Change or delete a saved filter. |
| POST | `/api/projects/{key}/uncheck` | Reopen every finished task in a list. |
| POST | `/api/projects/{key}/list-template` | `{name}`: save a list as a list template. |
| GET | `/api/list-templates` | Built-in and your saved list templates; `POST /api/projects` takes `template` to start a list from one. `DELETE /api/list-templates/{id}` removes yours. |
| POST | `/api/tasks/{key}/reorder` | `{after, before, last, parent}`: place in the list after (or before) another task with the same parent, first if neither, last if `last`; the status stays. `parent` (a key, or null for the top level) moves it under another task in the same change, logged in the history. |
| GET | `/api/tasks/titles?keys=A-1,B-2` | Titles of tasks by key, for showing references by name; keys you can't see are left out. |
| POST | `/api/tasks/{key}/complete` | Done (`?done=false` reopens). |
| POST/DELETE | `/api/tasks/{key}/comments[/{id}]` | Comment, or remove one. |
| GET/POST | `/api/projects/{key}/templates` | A project's templates; make one (`{name, intro, defaults, questions, form}`; editors). |
| PATCH/DELETE | `/api/templates/{id}` | Change (`new_link: true` replaces the form's link) or delete a template. |
| POST | `/api/templates/{id}/tasks` | A task from the template (`{answers, fields}`). |
| GET/POST | `/api/forms/{token}` | A members-only (or public) form for someone signed in; answer it. |
| GET/POST | `/api/public/forms/{token}` | A public form, no key needed; answer it (`{answers, name}`; 10 per 10 minutes per address). Returns `{key, title, status_url}`. |
| GET | `/api/public/forms/{token}/status/{secret}` | Where a submitted request is now (key, title, status, done). |
| GET | `/api/tasks/{key}/github` | Pull requests, branches and commits that mention the task, from the places its project lists (`github` on the project, set with `PATCH /api/projects/{key}`). |
| GET/PUT/DELETE | `/api/github` | Whether a GitHub token is set; set (`{"token"}`, checked with GitHub) or remove it (admins). |
| POST | `/api/tasks/{key}/attachments` | Attach a file (multipart, field `file`; 413 over the limit). Editors only. Listed as `attachments` on the task. |
| GET/DELETE | `/api/tasks/{key}/attachments/{id}` | The file (images, PDFs, text and media inline, anything else as a download, `?download=true` forces one; never served as HTML/SVG), or remove it. |
| GET/POST | `/api/notes` | List (`project, q, trash`) or create. |
| GET/PATCH/DELETE | `/api/notes/{id}` | Read, change (`title, body, pinned, project`), trash. |
| GET/POST | `/api/notes/{id}/revisions[/{rev}/restore]` | History; restore a version. |
| POST | `/api/tasks/{key}/snooze` | `{minutes}` or `{until: "tomorrow"}`. |
| POST/DELETE | `/api/tasks/{key}/relations[/{id}]` | `{relation: blocks\|blocked_by\|duplicates\|duplicated_by\|relates, other}`. |
| GET, POST | `/api/timer`, `/api/tasks/{key}/timer`, `/api/timer/stop` | The running timer; start one; stop it. |
| POST/DELETE | `/api/tasks/{key}/time[/{id}]` | Log `{minutes, note?, day?}`; remove an entry. `GET /api/time?project=&sprint=` totals. |
| GET | `/api/sprints/{id}/report` | Burndown per day (remaining, ideal), done, not done, added, time. |
| GET/PUT | `/api/settings` | ntfy topic (+ write-only token), daily digest, app address, AI model. `POST /api/settings/ntfy/test`. |
| GET, POST | `/api/ai/models`, `/api/ai/breakdown`, `/describe`, `/sprint-summary`, `/plan-day`, `/note-tasks` | AI helpers (suggestions only). |
| GET | `/api/search?q=`, `/api/trash` | Tasks and notes that match; what's in the trash. |
| GET | `/api/events` | Server-sent events for the app's own pages: `{kind, type, id, project, by, client, event_id, types}`. |
| GET | `/api/stream` | Server-sent events for integrations: each event's full payload with `id:` and `event: <type>`. Filters: `project`, `task`, `types` (comma-separated, patterns like `task.*`), `notifications=me`. Resumes from `Last-Event-ID` or `?after=`. |
| GET | `/api/activity` | The event log: `project`, `task`, `types`, `after` (oldest first) or `before` (newest first), `limit`. |
| GET | `/api/event-types` | Every event type and what it means. |
| GET/POST/DELETE | `/api/watches` | Watches: `{target: "WEB-12" or "WEB", watcher: "me", events?}`; delete with `?target=&watcher=`. |
| GET | `/api/notifications` | `?watcher=me&unread=true`: notifications and the unread count. |
| POST | `/api/notifications/read` | `{watcher, ids?}`: mark some (or all) read. |
| GET | `/api/inbox` | The suite's notice shape for Home's one inbox: reminders and watch notifications (`w<id>`). `POST /api/inbox/read`, `/api/inbox/{id}/done` (`{done}`, undo with false). `amy_common.notify`, AMY-261. |
| GET/POST | `/api/webhooks` | Webhooks; create with `{name, url, events, project?, task?}` (the answer has the secret, once). |
| GET/PATCH/DELETE | `/api/webhooks/{id}` | One webhook with its recent deliveries (`?reveal=true` shows the secret); change, switch on/off, `rotate_secret`; delete. |
| POST | `/api/webhooks/{id}/test` | Send a `ping` now and return how it went. |
| POST | `/api/deliveries/{id}/redeliver` | Send a delivery again. |
| GET | `/api/planner?day=` | The day plan: `{day, blocks, events, unscheduled, prefs, calendars}` (`day` is `today`, `tomorrow` or a date). `GET /api/planner/blocks?first&last` lists blocks. |
| POST/PATCH/DELETE | `/api/planner/blocks`, `/api/planner/blocks/{id}` | Add `{day, start, minutes?, task?, title?}` (`start` as `09:30` or minutes); move, resize or remove one. |
| POST | `/api/planner/suggest?day=`, `/api/planner/accept` | A suggested plan `{blocks, left_over}` (nothing saved); save `{day, blocks}`. |
| GET/PUT | `/api/me/planner` | Your working hours `{work_start, work_end}` and `estimate_hours`. |
| GET/POST | `/api/me/calendars` | Your ICS calendars; add `{url, name?, color?}`. `PATCH`/`DELETE /api/me/calendars/{id}`; `POST .../{id}/refresh`. |
| GET | `/api/me/calendar-items?start=&end=&show=assigned,watching,projects` | Your Tasks for a calendar, live: dated tasks `{key, title, start, end, status, done, overdue, blocked, progress, milestone, why, path}` and your time blocks. Calendar reads it for each person with Tasks' key and `X-Amy-As: <username>` (an app key narrowed to one person); Home's My day can too. |
| GET/POST/DELETE | `/api/me/calendar-feed` | Your private feed address; make a new one; turn it off. Sign-in only (no API keys). |
| GET | `/api/public/calendar/{token}.ics` | The feed itself, no sign-in: dated tasks and time blocks as iCalendar. |
| GET | `/api/review`, `/api/review/summary` | This week's review `{week, steps, progress, report, prefs, due}`; the one-line summary and whether it's due. |
| PUT/POST | `/api/review/steps/{step}`, `/api/review/finish` | Mark a step `{done}`; finish (or reopen) the review. `PUT /api/me/review` sets the reminder `{day, time, remind}`. |
| POST | `/api/ai/week-summary` | Amy's short report on your week (AI connected). |
| POST | `/mcp` | MCP (Streamable HTTP, JSON responses). |

## Develop

```bash
cd backend && pip install -e ".[dev]" && ruff check . && ruff format --check . && pytest
AMY_DATA_DIR=./data AMY_API_KEY=dev AMY_STATIC_DIR=../frontend/dist uvicorn app.main:create_app --factory --port 8530
cd frontend && npm ci && npm run dev   # proxies /api and /mcp to :8530
```

Design notes: [docs/design.md](docs/design.md). Decision: strategy ADR-0012.

## License

[AGPL-3.0-or-later](LICENSE). You may self-host, modify, and redistribute it. If you
offer a modified version to users over a network, you must publish your changes.
