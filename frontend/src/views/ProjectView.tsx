import { useCallback, useEffect, useMemo, useState } from "react";
import { AutomationsSettings } from "./Automations";
import { FromTemplate, TemplatesSettings } from "./Templates";
import { CalendarView } from "./Calendar";
import { FlowView } from "./FlowView";
import { OverviewView } from "./OverviewView";
import { TimelineView } from "./Timeline";
import { ListView } from "./ListView";
import { WatchButton } from "./PushViews";
import { ShareButton } from "./ShareViews";
import { Board, BoardMenu, GROUPS, SORTS, useBoardView, type GroupBy, type SortBy } from "./Board";
import type { Route } from "../App";
import { hm, person, type Api, type FieldDef, type Project, type Sprint, type SprintReport, type Status, type Task } from "../api";
import { Burndown } from "../Burndown";
import { Markdown, QuickAdd, TaskRow } from "../components";
import { Icon } from "@amy-workspaice/suite/icons";
import { NotesView } from "./NotesView";
import { useFeature } from "@amy-workspaice/suite/theme";
import { confirmDialog } from "@amy-workspaice/suite/dialog";

type Tab = "overview" | "board" | "list" | "backlog" | "calendar" | "timeline" | "insights" | "notes" | "settings";

type Props = {
  api: Api;
  projectKey: string;
  tab?: Tab;
  noteId?: string;
  go: (r: Route) => void;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  onProjectChanged: () => void;
  version: number;
};

/** One project: a board by status, a backlog with sprints, its notes and its settings. */
export function ProjectView({ api, projectKey, tab: asked, noteId, go, onError, openTask, onProjectChanged, version }: Props) {
  const calendarOn = useFeature("calendar");
  const notesOn = useFeature("notes");
  const [project, setProject] = useState<(Project & { sprints: Sprint[]; watching?: boolean; shared?: boolean }) | null>(null);
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [query, setQuery] = useState("");
  const [assignee, setAssignee] = useState("");
  const [status, setStatus] = useState("");
  const [sprintOnly, setSprintOnly] = useState(true);
  const view = useBoardView(api, projectKey, onError);

  const load = useCallback(async () => {
    try {
      const [p, ts] = await Promise.all([api.project(projectKey), api.tasks({ project: projectKey })]);
      setProject(p);
      setTasks(ts);
    } catch (e) {
      onError(e);
    }
  }, [api, projectKey, onError]);

  useEffect(() => {
    void load();
  }, [load, version]);

  const active = project?.sprints.find((s) => s.state === "active");
  const people = useMemo(() => [...new Set((tasks ?? []).map((t) => t.assignee).filter(Boolean))].sort(), [tasks]);
  const filtered = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return (tasks ?? []).filter(
      (t) =>
        (!assignee || (assignee === "none" ? !t.assignee : t.assignee === assignee)) &&
        (!status || t.status === status) &&
        words.every((w) => t.title.toLowerCase().includes(w) || t.key.toLowerCase() === w || t.labels.some((l) => l.includes(w.replace(/^#/, "")))),
    );
  }, [tasks, query, assignee, status]);

  if (!project || !tasks) return <div className="page muted">Loading…</div>;
  const isList = project.kind === "list";
  const tab: Tab = asked ?? (isList ? "list" : "board");

  const tabLink = (t: Tab, icon: Parameters<typeof Icon>[0]["name"], label: string) => (
    <button className={tab === t ? "active" : ""} onClick={() => go({ view: "project", key: project.key, tab: t })}>
      <Icon name={icon} /> {label}
    </button>
  );

  return (
    <div className="project-page">
      <header className="project-head">
        <div className="project-title">
          {isList ? (
            <span className="project-key" title={`A list (key ${project.key})`}>
              <Icon name="listBullet" size={14} />
            </span>
          ) : (
            <span className="project-key">{project.key}</span>
          )}
          <h1>{project.name}</h1>
          {project.role && project.role !== "owner" && (
            <span className="role-badge" title={`${person(project.owner ?? "")}'s project`}>
              {project.role === "editor" ? "Editor" : project.role === "guest" ? "Shared task" : "View only"}
            </span>
          )}
          <WatchButton api={api} target={project.key} watching={!!project.watching} onError={onError} additions={project.kind === "list"} />
          {project.role !== "guest" && <ShareButton api={api} type="project" target={project.key} shared={project.shared} onError={onError} />}
        </div>
        <nav className="tabs" aria-label="Project views">
          {isList ? (
            <>
              {tabLink("list", "listBullet", "List")}
              {tabLink("board", "board", "Board")}
            </>
          ) : (
            <>
              {tabLink("overview", "home", "Overview")}
              {tabLink("board", "board", "Board")}
              {tabLink("list", "listBullet", "List")}
              {tabLink("backlog", "listTask", "Backlog")}
            </>
          )}
          {calendarOn && tabLink("calendar", "calendar", "Calendar")}
          {!isList && tabLink("timeline", "timeline", "Timeline")}
          {!isList && tabLink("insights", "chart", "Insights")}
          {notesOn && tabLink("notes", "note", "Notes")}
          {(project.role === "owner" || project.role === "editor" || !project.role) && tabLink("settings", "settings", "Settings")}
        </nav>
      </header>

      {(tab === "board" || tab === "list" || tab === "backlog" || tab === "calendar" || tab === "timeline") && (
        <div className="filter-bar">
          <label className="search">
            <Icon name="search" />
            <input type="search" placeholder="Filter by title, key or #label" value={query} onChange={(e) => setQuery(e.target.value)} />
          </label>
          <select value={assignee} onChange={(e) => setAssignee(e.target.value)} aria-label="Assignee">
            <option value="">Everyone</option>
            <option value="none">Unassigned</option>
            {people.map((p) => (
              <option key={p} value={p}>
                {person(p)}
              </option>
            ))}
          </select>
          {status && (
            <button className="chip-button" onClick={() => setStatus("")} aria-label="Show every status">
              {project.statuses.find((s) => s.id === status)?.name ?? "Status"} <Icon name="close" size={12} />
            </button>
          )}
          {tab === "board" && (
            <>
              <label className="board-option">
                <span className="muted small">Group</span>
                <select value={view.group} aria-label="Group by" onChange={(e) => view.setGroup(e.target.value as GroupBy)}>
                  {GROUPS.map(([id, name]) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="board-option">
                <span className="muted small">Sort</span>
                <select value={view.sort} aria-label="Sort by" onChange={(e) => view.setSort(e.target.value as SortBy)}>
                  {SORTS.map(([id, name]) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}
          <FromTemplate api={api} project={project} openTask={openTask} reload={load} onError={onError} version={version} />
          {tab === "board" && active && (
            <label className="toggle small">
              <input type="checkbox" checked={sprintOnly} onChange={(e) => setSprintOnly(e.target.checked)} /> Only {active.name}
            </label>
          )}
          {tab === "board" && <BoardMenu project={project} view={view.view} save={view.save} />}
        </div>
      )}

      {tab === "board" && (
        <Board
          api={api}
          project={project}
          tasks={active && sprintOnly ? filtered.filter((t) => t.sprint_id === active.id) : filtered}
          allTasks={tasks}
          settings={view.settings}
          onSettings={(change) => void view.save(change)}
          sprint={active && sprintOnly ? active : undefined}
          onError={onError}
          openTask={openTask}
          reload={load}
        />
      )}
      {tab === "list" && (
        <ListView api={api} project={project} tasks={filtered} onError={onError} openTask={openTask} reload={load} />
      )}
      {tab === "calendar" && (
        <CalendarView api={api} project={project} tasks={filtered} sprints={project.sprints} onError={onError} openTask={openTask} reload={load} />
      )}
      {tab === "timeline" && (
        <TimelineView api={api} project={project} tasks={filtered} onError={onError} openTask={openTask} version={version} />
      )}
      {tab === "overview" && !isList && <OverviewView
          api={api}
          project={project}
          openTask={openTask}
          onError={onError}
          onStatus={(id) => {
            setStatus(id);
            go({ view: "project", key: project.key, tab: "list" });
          }}
        />}
      {tab === "insights" && !isList && <FlowView api={api} project={project} tasks={tasks} onError={onError} />}
      {tab === "backlog" && <Backlog api={api} project={project} tasks={filtered} onError={onError} openTask={openTask} reload={load} />}
      {tab === "notes" && (
        <NotesView api={api} project={project} noteId={noteId} go={go} onError={onError} openTask={openTask} version={version} />
      )}
      {tab === "settings" && (
        <ProjectSettings
          api={api}
          project={project}
          onError={onError}
          onSaved={() => {
            void load();
            onProjectChanged();
          }}
          go={go}
        />
      )}
    </div>
  );
}


function Backlog({ api, project, tasks, onError, openTask, reload }: {
  api: Api;
  project: Project & { sprints: Sprint[]; watching?: boolean };
  tasks: Task[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  reload: () => Promise<void>;
}) {
  const [showDone, setShowDone] = useState(false);
  const doneIds = new Set(project.statuses.filter((s) => s.category === "done").map((s) => s.id));
  const statusName = (t: Task) => project.statuses.find((s) => s.id === t.status)?.name;

  async function act(f: () => Promise<unknown>) {
    try {
      await f();
    } catch (e) {
      onError(e);
    }
    void reload();
  }

  async function complete(s: Sprint) {
    const open = tasks.filter((t) => t.sprint_id === s.id && !doneIds.has(t.status)).length;
    const next = project.sprints.find((x) => x.state === "planned" && x.id !== s.id);
    const where = next ? `"${next.name}"` : "the backlog";
    if (!(await confirmDialog({ title: `Complete ${s.name}?`, text: open ? `Its ${open} unfinished task(s) move to ${where}.` : undefined, ok: "Complete sprint" }))) return;
    await act(() => api.updateSprint(s.id, { state: "closed", move_open_to: next?.id ?? "backlog" }));
  }

  const sections: { sprint: Sprint | null; items: Task[] }[] = [
    ...project.sprints.map((s) => ({ sprint: s, items: tasks.filter((t) => t.sprint_id === s.id) })),
    { sprint: null, items: tasks.filter((t) => !t.sprint_id && (showDone || !doneIds.has(t.status))) },
  ];

  return (
    <div className="page wide">
      {sections.map(({ sprint, items }) => {
        const points = items.reduce((n, t) => n + (t.estimate ?? 0), 0);
        const finished = items.filter((t) => doneIds.has(t.status)).length;
        return (
          <section key={sprint?.id ?? "backlog"} className={`sprint-section ${sprint?.state ?? "backlog"}`}>
            <div className="section-head">
              <div>
                <h2>
                  {sprint ? sprint.name : "Backlog"}
                  {sprint?.state === "active" && <span className="chip active-chip">Active</span>}
                </h2>
                <p className="muted small">
                  {sprint && (sprint.start || sprint.end) && `${sprint.start ?? "?"} → ${sprint.end ?? "?"} · `}
                  {items.length} task{items.length === 1 ? "" : "s"}
                  {sprint && ` · ${finished} done`}
                  {points ? ` · ${points} points` : ""}
                  {sprint?.goal && ` · ${sprint.goal}`}
                </p>
              </div>
              <div className="head-actions">
                {sprint?.state === "planned" && (
                  <button className="secondary" disabled={project.sprints.some((s) => s.state === "active")} title={project.sprints.some((s) => s.state === "active") ? "Complete the active sprint first" : ""} onClick={() => void act(() => api.updateSprint(sprint.id, { state: "active" }))}>
                    <Icon name="play" /> Start
                  </button>
                )}
                {sprint?.state === "active" && (
                  <button className="secondary" onClick={() => void complete(sprint)}>
                    <Icon name="check" /> Complete
                  </button>
                )}
                {!sprint && (
                  <>
                    <label className="toggle small">
                      <input type="checkbox" checked={showDone} onChange={(e) => setShowDone(e.target.checked)} /> Show done
                    </label>
                    <button className="secondary" onClick={() => void act(() => api.createSprint(project.key))}>
                      <Icon name="sprint" /> New sprint
                    </button>
                  </>
                )}
              </div>
            </div>
            {sprint?.state === "active" && <SprintInsight api={api} sprint={sprint} onError={onError} openTask={openTask} />}
            {!sprint && <QuickAdd api={api} project={project.key} onAdded={() => void reload()} onError={onError} placeholder={`Add to ${project.key}: Fix login bug !high #auth`} />}
            {items.length === 0 ? (
              <p className="muted small empty-line">{sprint ? "Plan it: move tasks here from the backlog." : "Nothing in the backlog."}</p>
            ) : (
              <ul className="task-list">
                {items.map((t) => (
                  <div key={t.id} className="backlog-row">
                    <TaskRow
                      task={t}
                      done={doneIds.has(t.status)}
                      onToggle={() => void act(() => api.completeTask(t.key, !doneIds.has(t.status)))}
                      onOpen={() => openTask(t.key)}
                      statusName={statusName(t)}
                    />
                    <select
                      className="row-sprint"
                      aria-label={`Sprint for ${t.key}`}
                      value={t.sprint_id ?? ""}
                      onChange={(e) => void act(() => api.updateTask(t.key, { sprint_id: e.target.value || null }))}
                    >
                      <option value="">Backlog</option>
                      {project.sprints.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </ul>
            )}
          </section>
        );
      })}
      <PastSprints api={api} project={project} onError={onError} openTask={openTask} />
    </div>
  );
}

/** A sprint's burndown and report, with an AI summary on request. */
function SprintInsight({ api, sprint, onError, openTask }: { api: Api; sprint: Sprint; onError: (e: unknown) => void; openTask: (k: string) => void }) {
  const [report, setReport] = useState<SprintReport | null>(null);
  const [open, setOpen] = useState(sprint.state === "active");
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) api.sprintReport(sprint.id).then(setReport).catch(onError);
  }, [api, sprint.id, open, onError]);
  if (!open)
    return (
      <button className="link small" onClick={() => setOpen(true)}>
        <Icon name="chart" size={14} /> Burndown and report
      </button>
    );
  if (!report) return <p className="muted small">Loading the burndown…</p>;
  const keys = (xs: SprintReport["done"]) =>
    xs.map((t, i) => (
      <span key={t.id}>
        {i > 0 && ", "}
        <button className="link small" onClick={() => openTask(t.key)}>
          {t.key}
        </button>
      </span>
    ));
  return (
    <div className="sprint-insight">
      <Burndown report={report} />
      <p className="small">
        <strong>{report.done.length}</strong> done{report.done.length > 0 && <>: {keys(report.done)}</>} · <strong>{report.not_done.length}</strong> not done
        {report.added.length > 0 && (
          <>
            {" "}· <strong>{report.added.length}</strong> added after the start: {keys(report.added)}
          </>
        )}
        {report.minutes > 0 && ` · ${hm(report.minutes)} logged`}
      </p>
      <div className="head-actions">
        <button
          className="link small"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              setSummary((await api.aiSprintSummary(sprint.id)).summary);
            } catch (e) {
              onError(e);
            } finally {
              setBusy(false);
            }
          }}
        >
          <Icon name="sparkle" size={14} /> {busy ? "Summarizing…" : "Summarize with AI"}
        </button>
        {sprint.state !== "active" && (
          <button className="link small" onClick={() => setOpen(false)}>
            Hide
          </button>
        )}
      </div>
      {summary && <Markdown className="ai-answer" text={summary} onTask={openTask} />}
    </div>
  );
}

function PastSprints({ api, project, onError, openTask }: { api: Api; project: Project; onError: (e: unknown) => void; openTask: (k: string) => void }) {
  const [closed, setClosed] = useState<Sprint[]>([]);
  useEffect(() => {
    api
      .sprints(project.key, true)
      .then((all) => setClosed(all.filter((s) => s.state === "closed")))
      .catch(onError);
  }, [api, project.key, onError]);
  if (!closed.length) return null;
  return (
    <details className="past-sprints">
      <summary className="label">Completed sprints ({closed.length})</summary>
      {closed.map((s) => (
        <section key={s.id} className="sprint-section closed">
          <h3>
            {s.name} <span className="muted small">{s.start ?? "?"} → {s.end ?? "?"}</span>
          </h3>
          <SprintInsight api={api} sprint={s} onError={onError} openTask={openTask} />
        </section>
      ))}
    </details>
  );
}


function ProjectSettings({ api, project, onError, onSaved, go }: {
  api: Api;
  project: Project;
  onError: (e: unknown) => void;
  onSaved: () => void;
  go: (r: Route) => void;
}) {
  const [name, setName] = useState(project.name);
  const [description, setDescription] = useState(project.description);
  const [statuses, setStatuses] = useState<Status[]>(project.statuses);
  const [fields, setFields] = useState<(FieldDef & { optionsText?: string })[]>(
    (project.fields ?? []).map((f) => ({ ...f, optionsText: (f.options ?? []).join(", ") })),
  );
  const [github, setGithub] = useState((project.github ?? []).join(", "));
  const [saved, setSaved] = useState(false);
  const isList = project.kind === "list";

  async function switchKind() {
    try {
      await api.updateProject(project.key, { kind: isList ? "project" : "list" });
      onSaved();
      go({ view: "project", key: project.key });
    } catch (e) {
      onError(e);
    }
  }

  async function save() {
    try {
      const defs = fields.map(({ optionsText, ...f }) => ({
        ...f,
        options: f.type === "select" ? (optionsText ?? "").split(",").map((o) => o.trim()).filter(Boolean) : undefined,
      }));
      const repos = github.split(/[\s,]+/).map((x) => x.trim()).filter(Boolean);
      await api.updateProject(project.key, isList ? { name, description, fields: defs } : { name, description, statuses, fields: defs, github: repos });
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
      onSaved();
    } catch (e) {
      onError(e);
    }
  }

  const move = (i: number, d: number) =>
    setStatuses((s) => {
      const n = [...s];
      const j = i + d;
      if (j < 0 || j >= n.length) return s;
      [n[i], n[j]] = [n[j], n[i]];
      return n;
    });

  return (
    <div className="page settings">
      <section className="card setting">
        <label className="field">
          <span className="field-label">Name</span>
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="field">
          <span className="field-label">Description</span>
          <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
        </label>
        {!isList && <p className="muted small">The key {project.key} is part of every task's name ({project.key}-1), so it can't change.</p>}
      </section>
      <section className="card setting">
        <h2>{isList ? "This is a list" : "This is a project"}</h2>
        <p className="muted small">
          {isList
            ? "Turn it into a project for statuses, a board with columns, sprints, story points and a timeline. Nothing is lost."
            : "Turn it into a list for a plain to-do list: tick things off and drag them in order. Its statuses, sprints and points are kept and come back if you make it a project again."}
        </p>
        <button className="secondary" onClick={() => void switchKind()}>
          <Icon name={isList ? "board" : "listBullet"} /> {isList ? "Turn into a project" : "Turn into a list"}
        </button>
      </section>
      {!isList && (
      <>
      <section className="card setting">
        <h2>GitHub</h2>
        <p className="muted small">
          Repos (<code>owner/name</code>) or whole users and orgs (<code>owner</code>) where this project's work happens. Pull requests,
          commits and branches that mention a task's key ({project.key}-12) show on that task. Needs a GitHub token in Settings.
        </p>
        <input value={github} onChange={(e) => setGithub(e.target.value)} placeholder="Amy-WorkspAIce/tasks, Amy-WorkspAIce" aria-label="GitHub repos" />
      </section>
      <section className="card setting">
        <h2>Workflow</h2>
        <p className="muted small">The board's columns, in order. "Done" columns count as finished; removing a status moves its tasks to the first one.</p>
        <ul className="status-edit">
          {statuses.map((s, i) => (
            <li key={s.id}>
              <input value={s.name} aria-label="Status name" onChange={(e) => setStatuses((x) => x.map((y, j) => (j === i ? { ...y, name: e.target.value } : y)))} />
              <select value={s.category} aria-label="Counts as" onChange={(e) => setStatuses((x) => x.map((y, j) => (j === i ? { ...y, category: e.target.value as Status["category"] } : y)))}>
                <option value="todo">To do</option>
                <option value="doing">In progress</option>
                <option value="done">Done</option>
              </select>
              <button className="link" aria-label="Move up" onClick={() => move(i, -1)}>
                <Icon name="up" size={14} />
              </button>
              <button className="link" aria-label="Move down" onClick={() => move(i, 1)}>
                <Icon name="down" size={14} />
              </button>
              <button className="link danger" aria-label={`Remove ${s.name}`} disabled={statuses.length < 2} onClick={() => setStatuses((x) => x.filter((_, j) => j !== i))}>
                <Icon name="close" size={14} />
              </button>
            </li>
          ))}
        </ul>
        <button className="link small" onClick={() => setStatuses((s) => [...s.slice(0, -1), { id: "", name: "New status", category: "doing" }, ...s.slice(-1)])}>
          <Icon name="plus" size={14} /> Add a status
        </button>
      </section>
      </>
      )}
      <section className="card setting">
        <h2>Custom fields</h2>
        <p className="muted small">Extra details every task in {project.name} can have (customer, environment, deal size...). Tick "card" to show it on the board.</p>
        <ul className="status-edit">
          {fields.map((f, i) => {
            const set = (patch: Partial<FieldDef & { optionsText: string }>) => setFields((x) => x.map((y, j) => (j === i ? { ...y, ...patch } : y)));
            return (
              <li key={i} className="field-edit">
                <input value={f.name} aria-label="Field name" onChange={(e) => set({ name: e.target.value })} />
                <select value={f.type} aria-label="Field type" onChange={(e) => set({ type: e.target.value as FieldDef["type"] })}>
                  <option value="text">Text</option>
                  <option value="number">Number</option>
                  <option value="date">Date</option>
                  <option value="select">Choice</option>
                  <option value="checkbox">Yes/no</option>
                </select>
                {f.type === "select" && <input value={f.optionsText ?? ""} placeholder="Options, comma-separated" aria-label="Options" onChange={(e) => set({ optionsText: e.target.value })} />}
                <label className="toggle small">
                  <input type="checkbox" checked={!!f.card} onChange={(e) => set({ card: e.target.checked })} /> card
                </label>
                <button className="link danger" aria-label={`Remove ${f.name}`} onClick={() => setFields((x) => x.filter((_, j) => j !== i))}>
                  <Icon name="close" size={14} />
                </button>
              </li>
            );
          })}
        </ul>
        <button className="link small" onClick={() => setFields((x) => [...x, { id: "", name: "New field", type: "text", optionsText: "" }])}>
          <Icon name="plus" size={14} /> Add a field
        </button>
      </section>
      <TemplatesSettings api={api} project={project} onError={onError} />
      <AutomationsSettings api={api} project={project} onError={onError} />
      <div className="head-actions">
        <button className="primary" onClick={() => void save()}>
          {saved ? "Saved" : "Save"}
        </button>
        <button
          className="secondary danger"
          onClick={async () => {
            if (!(await confirmDialog({ title: `Archive ${project.name}?`, text: "It disappears from the sidebar; its tasks stay and Settings can bring it back.", ok: "Archive" }))) return;
            try {
              await api.updateProject(project.key, { archived: true });
              onSaved();
              go({ view: "today" });
            } catch (e) {
              onError(e);
            }
          }}
        >
          {isList ? "Archive list" : "Archive project"}
        </button>
      </div>
    </div>
  );
}
