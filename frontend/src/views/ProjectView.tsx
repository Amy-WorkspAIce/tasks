import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Route } from "../App";
import { person, type Api, type Project, type Sprint, type Status, type Task } from "../api";
import { Assignee, Due, PriorityMark, QuickAdd, TaskRow, TypeMark } from "../components";
import { Icon } from "../icons";
import { NotesView } from "./NotesView";

type Tab = "board" | "backlog" | "notes" | "settings";

type Props = {
  api: Api;
  projectKey: string;
  tab: Tab;
  noteId?: string;
  go: (r: Route) => void;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  onProjectChanged: () => void;
  version: number;
};

const DONE_SHOWN_DAYS = 14;

/** One project: a board by status, a backlog with sprints, its notes and its settings. */
export function ProjectView({ api, projectKey, tab, noteId, go, onError, openTask, onProjectChanged, version }: Props) {
  const [project, setProject] = useState<(Project & { sprints: Sprint[] }) | null>(null);
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [query, setQuery] = useState("");
  const [assignee, setAssignee] = useState("");
  const [sprintOnly, setSprintOnly] = useState(true);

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
        words.every((w) => t.title.toLowerCase().includes(w) || t.key.toLowerCase() === w || t.labels.some((l) => l.includes(w.replace(/^#/, "")))),
    );
  }, [tasks, query, assignee]);

  if (!project || !tasks) return <div className="page muted">Loading…</div>;

  const tabLink = (t: Tab, icon: Parameters<typeof Icon>[0]["name"], label: string) => (
    <button className={tab === t ? "active" : ""} onClick={() => go({ view: "project", key: project.key, tab: t })}>
      <Icon name={icon} /> {label}
    </button>
  );

  return (
    <div className="project-page">
      <header className="project-head">
        <div className="project-title">
          <span className="project-key">{project.key}</span>
          <h1>{project.name}</h1>
        </div>
        <nav className="tabs" aria-label="Project views">
          {tabLink("board", "board", "Board")}
          {tabLink("backlog", "listTask", "Backlog")}
          {tabLink("notes", "note", "Notes")}
          {tabLink("settings", "settings", "Settings")}
        </nav>
      </header>

      {(tab === "board" || tab === "backlog") && (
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
          {tab === "board" && active && (
            <label className="toggle small">
              <input type="checkbox" checked={sprintOnly} onChange={(e) => setSprintOnly(e.target.checked)} /> Only {active.name}
            </label>
          )}
        </div>
      )}

      {tab === "board" && (
        <Board
          api={api}
          project={project}
          tasks={active && sprintOnly ? filtered.filter((t) => t.sprint_id === active.id) : filtered}
          sprint={active && sprintOnly ? active : undefined}
          onError={onError}
          openTask={openTask}
          reload={load}
        />
      )}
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

// ---- board ----

function Board({ api, project, tasks, sprint, onError, openTask, reload }: {
  api: Api;
  project: Project;
  tasks: Task[];
  sprint?: Sprint;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  reload: () => Promise<void>;
}) {
  const [dragging, setDragging] = useState<string | null>(null);
  const [over, setOver] = useState<{ status: string; index: number } | null>(null);
  const [local, setLocal] = useState<Task[]>(tasks);
  const [adding, setAdding] = useState<string | null>(null);
  const columns = useRef<Record<string, HTMLDivElement | null>>({});
  useEffect(() => setLocal(tasks), [tasks]);

  const cutoff = Date.now() / 1000 - DONE_SHOWN_DAYS * 86400;
  const byStatus = (s: Status) =>
    local
      .filter((t) => t.status === s.id && (s.category !== "done" || sprint || (t.done_at ?? 0) > cutoff))
      .sort((a, b) => a.rank - b.rank);

  function indexAt(status: string, y: number): number {
    const cards = [...(columns.current[status]?.querySelectorAll<HTMLElement>(".card-task:not(.dragging)") ?? [])];
    const i = cards.findIndex((c) => y < c.getBoundingClientRect().top + c.offsetHeight / 2);
    return i < 0 ? cards.length : i;
  }

  async function drop(status: Status) {
    const key = dragging;
    const at = over?.index ?? 0;
    setDragging(null);
    setOver(null);
    if (!key) return;
    const moving = local.find((t) => t.key === key);
    if (!moving) return;
    const col = byStatus(status).filter((t) => t.key !== key);
    const after = at > 0 ? col[at - 1] : null;
    // Show it in place at once; the server decides the exact rank.
    const rank = after ? (col[at] ? (after.rank + col[at].rank) / 2 : after.rank + 1) : (col[0]?.rank ?? 0) - 1;
    setLocal((ts) => ts.map((t) => (t.key === key ? { ...t, status: status.id, rank, done_at: status.category === "done" ? (t.done_at ?? Date.now() / 1000) : null } : t)));
    try {
      await api.moveTask(key, status.id, after?.key ?? null);
    } catch (e) {
      onError(e);
    }
    void reload();
  }

  return (
    <div className="board" role="list">
      {project.statuses.map((s) => {
        const items = byStatus(s);
        const points = items.reduce((n, t) => n + (t.estimate ?? 0), 0);
        return (
          <div
            key={s.id}
            role="listitem"
            className={`column cat-${s.category} ${over?.status === s.id ? "drop" : ""}`}
            onDragOver={(e) => {
              if (!dragging) return;
              e.preventDefault();
              const index = indexAt(s.id, e.clientY);
              if (over?.status !== s.id || over.index !== index) setOver({ status: s.id, index });
            }}
            onDragLeave={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(null);
            }}
            onDrop={(e) => {
              e.preventDefault();
              void drop(s);
            }}
          >
            <div className="column-head">
              <strong>{s.name}</strong>
              <span className="muted small">
                {items.length}
                {points ? ` · ${points} pts` : ""}
              </span>
              {s.category === "done" && !sprint && <span className="muted small" title={`Done in the last ${DONE_SHOWN_DAYS} days`}>· recent</span>}
              <button className="link small add-card" title={`Add to ${s.name}`} aria-label={`Add a task to ${s.name}`} onClick={() => setAdding(s.id)}>
                <Icon name="plus" size={14} />
              </button>
            </div>
            <div className="column-cards" ref={(el) => {
                columns.current[s.id] = el;
              }}>
              {adding === s.id && (
                <NewCard
                  onCancel={() => setAdding(null)}
                  onSubmit={async (title) => {
                    try {
                      await api.createTask({ project: project.key, title, status: s.id, sprint_id: sprint?.id ?? null });
                      void reload();
                    } catch (e) {
                      onError(e);
                    }
                  }}
                />
              )}
              {items.map((t, i) => (
                <div key={t.id}>
                  {over?.status === s.id && over.index === i && dragging !== t.key && <div className="drop-line" />}
                  <button
                    className={`card-task ${dragging === t.key ? "dragging" : ""}`}
                    draggable
                    onDragStart={(e) => {
                      e.dataTransfer.effectAllowed = "move";
                      e.dataTransfer.setData("text/plain", t.key);
                      setDragging(t.key);
                    }}
                    onDragEnd={() => {
                      setDragging(null);
                      setOver(null);
                    }}
                    onClick={() => openTask(t.key)}
                  >
                    <span className="card-title">{t.title}</span>
                    {t.labels.length > 0 && (
                      <span className="card-labels">
                        {t.labels.map((l) => (
                          <span key={l} className="label">
                            #{l}
                          </span>
                        ))}
                      </span>
                    )}
                    <span className="card-foot">
                      <span className="task-key">{t.key}</span>
                      <TypeMark t={t.type} />
                      <PriorityMark p={t.priority} />
                      {t.checklist.length > 0 && (
                        <span className="muted small">
                          <Icon name="listTask" size={12} /> {t.checklist.filter((c) => c.done).length}/{t.checklist.length}
                        </span>
                      )}
                      {t.subtasks > 0 && <span className="muted small">{t.subtasks} sub</span>}
                      {t.estimate !== null && <span className="points">{t.estimate}</span>}
                      <span className="spacer" />
                      <Due due={t.due} done={s.category === "done"} />
                      <Assignee a={t.assignee} />
                    </span>
                  </button>
                </div>
              ))}
              {over?.status === s.id && over.index >= items.filter((t) => t.key !== dragging).length && <div className="drop-line" />}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function NewCard({ onSubmit, onCancel }: { onSubmit: (title: string) => Promise<void>; onCancel: () => void }) {
  const [title, setTitle] = useState("");
  return (
    <form
      className="new-card"
      onSubmit={async (e) => {
        e.preventDefault();
        if (title.trim()) {
          await onSubmit(title.trim());
          setTitle("");
        }
      }}
    >
      <textarea
        autoFocus
        rows={2}
        value={title}
        placeholder="What needs doing?"
        onChange={(e) => setTitle(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            e.currentTarget.form?.requestSubmit();
          } else if (e.key === "Escape") onCancel();
        }}
        onBlur={() => !title.trim() && onCancel()}
      />
    </form>
  );
}

// ---- backlog and sprints ----

function Backlog({ api, project, tasks, onError, openTask, reload }: {
  api: Api;
  project: Project & { sprints: Sprint[] };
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
    if (!confirm(`Complete ${s.name}?${open ? ` Its ${open} unfinished task(s) move to ${where}.` : ""}`)) return;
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
    </div>
  );
}

// ---- settings ----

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
  const [saved, setSaved] = useState(false);

  async function save() {
    try {
      await api.updateProject(project.key, { name, description, statuses });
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
        <p className="muted small">The key {project.key} is part of every task's name ({project.key}-1), so it can't change.</p>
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
      <div className="head-actions">
        <button className="primary" onClick={() => void save()}>
          {saved ? "Saved" : "Save"}
        </button>
        <button
          className="secondary danger"
          onClick={async () => {
            if (!confirm(`Archive ${project.name}? It disappears from the sidebar; its tasks stay and Settings can bring it back.`)) return;
            try {
              await api.updateProject(project.key, { archived: true });
              onSaved();
              go({ view: "today" });
            } catch (e) {
              onError(e);
            }
          }}
        >
          Archive project
        </button>
      </div>
    </div>
  );
}
