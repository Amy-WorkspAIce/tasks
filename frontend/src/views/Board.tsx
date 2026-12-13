import { useEffect, useMemo, useRef, useState } from "react";
import { getPref, isMe, person, setPref, type Api, type FieldDef, type Project, type Sprint, type Status, type Task } from "../api";
import { Assignee, Due, Marks, PRIORITIES, PriorityMark, TypeMark } from "../components";
import { Icon } from "../icons";

export type GroupBy = "none" | "epic" | "assignee" | "priority" | "type" | "label";
export type SortBy = "rank" | "priority" | "due" | "created" | "updated" | "title";

export const GROUPS: [GroupBy, string][] = [
  ["none", "No grouping"],
  ["epic", "Epic"],
  ["assignee", "Assignee"],
  ["priority", "Priority"],
  ["type", "Type"],
  ["label", "Label"],
];

export const SORTS: [SortBy, string][] = [
  ["rank", "Board order"],
  ["priority", "Priority"],
  ["due", "Due date"],
  ["created", "Newest"],
  ["updated", "Recently updated"],
  ["title", "Title"],
];

const PRIORITY_ORDER: Record<string, number> = { urgent: 0, high: 1, medium: 2, low: 3, none: 4 };
const TYPE_ORDER = ["story", "task", "bug", "epic"];
const TYPE_NAMES: Record<string, string> = { story: "Stories", task: "Tasks", bug: "Bugs", epic: "Epics" };
const DONE_SHOWN_DAYS = 14;
const NONE = "__none";

/** The board's grouping and sort, remembered per project. */
export function useBoardView(projectKey: string) {
  const [group, setGroupState] = useState<GroupBy>(() => (getPref(`board.${projectKey}.group`) as GroupBy) || "none");
  const [sort, setSortState] = useState<SortBy>(() => (getPref(`board.${projectKey}.sort`) as SortBy) || "rank");
  return {
    group,
    sort,
    setGroup: (g: GroupBy) => {
      setPref(`board.${projectKey}.group`, g);
      setGroupState(g);
    },
    setSort: (s: SortBy) => {
      setPref(`board.${projectKey}.sort`, s);
      setSortState(s);
    },
  };
}

function compare(sort: SortBy) {
  return (a: Task, b: Task): number => {
    switch (sort) {
      case "priority":
        return PRIORITY_ORDER[a.priority] - PRIORITY_ORDER[b.priority] || a.rank - b.rank;
      case "due":
        return (a.due ?? "9999") < (b.due ?? "9999") ? -1 : (a.due ?? "9999") > (b.due ?? "9999") ? 1 : a.rank - b.rank;
      case "created":
        return b.created_at - a.created_at;
      case "updated":
        return b.updated_at - a.updated_at;
      case "title":
        return a.title.localeCompare(b.title, undefined, { sensitivity: "base" });
      default:
        return a.rank - b.rank;
    }
  };
}

type Lane = {
  id: string; // the group value; NONE for "no epic / unassigned / no label"
  title: string;
  epic?: Task;
  tasks: Task[];
};

/** The nearest epic above a task (its parent, grandparent...), if any. */
function epicOf(t: Task, byId: Map<string, Task>): Task | undefined {
  let cur = t.parent_id ? byId.get(t.parent_id) : undefined;
  for (let i = 0; cur && i < 10; i++) {
    if (cur.type === "epic") return cur;
    cur = cur.parent_id ? byId.get(cur.parent_id) : undefined;
  }
  return undefined;
}

function lanesFor(group: GroupBy, tasks: Task[], all: Task[], doneIds: Set<string>): Lane[] {
  const byId = new Map(all.map((t) => [t.id, t]));
  if (group === "none") return [{ id: NONE, title: "", tasks }];
  if (group === "epic") {
    const cards = tasks.filter((t) => t.type !== "epic");
    const lanes = new Map<string, Lane>();
    // Open epics get a lane even when empty (so you can drag work into them); finished ones
    // only while something is still shown under them.
    for (const e of all.filter((t) => t.type === "epic").sort((a, b) => a.rank - b.rank)) {
      if (!doneIds.has(e.status)) lanes.set(e.id, { id: e.id, title: e.title, epic: e, tasks: [] });
    }
    const none: Lane = { id: NONE, title: "No epic", tasks: [] };
    for (const t of cards) {
      const e = epicOf(t, byId);
      if (!e) {
        none.tasks.push(t);
        continue;
      }
      if (!lanes.has(e.id)) lanes.set(e.id, { id: e.id, title: e.title, epic: e, tasks: [] });
      lanes.get(e.id)!.tasks.push(t);
    }
    return [...lanes.values(), none];
  }
  const keyOf = (t: Task): string[] => {
    switch (group) {
      case "assignee":
        return [t.assignee || NONE];
      case "priority":
        return [t.priority];
      case "type":
        return [t.type];
      default:
        return t.labels.length ? t.labels : [NONE];
    }
  };
  const lanes = new Map<string, Lane>();
  for (const t of tasks) {
    for (const k of keyOf(t)) {
      if (!lanes.has(k)) lanes.set(k, { id: k, title: k, tasks: [] });
      lanes.get(k)!.tasks.push(t);
    }
  }
  const out = [...lanes.values()];
  const last = (l: Lane) => (l.id === NONE ? 1 : 0);
  if (group === "assignee") {
    for (const l of out) l.title = l.id === NONE ? "Unassigned" : person(l.id);
    const rank = (l: Lane) => (isMe(l.id) ? 0 : l.id === "amy" ? 2 : 1);
    out.sort((a, b) => last(a) - last(b) || rank(a) - rank(b) || a.title.localeCompare(b.title));
  } else if (group === "priority") {
    for (const l of out) l.title = PRIORITIES.find((p) => p.id === l.id)?.name ?? l.id;
    out.sort((a, b) => PRIORITY_ORDER[a.id] - PRIORITY_ORDER[b.id]);
  } else if (group === "type") {
    for (const l of out) l.title = TYPE_NAMES[l.id] ?? l.id;
    out.sort((a, b) => TYPE_ORDER.indexOf(a.id) - TYPE_ORDER.indexOf(b.id));
  } else {
    for (const l of out) l.title = l.id === NONE ? "No label" : `#${l.id}`;
    out.sort((a, b) => last(a) - last(b) || a.id.localeCompare(b.id));
  }
  return out;
}

/** The field a lane stands for, to set when a card is dropped into (or added to) it. */
function laneFields(group: GroupBy, laneId: string): Partial<Task> | null {
  const v = laneId === NONE ? null : laneId;
  switch (group) {
    case "epic":
      return { parent_id: v };
    case "assignee":
      return { assignee: v ?? "" };
    case "priority":
      return { priority: (v ?? "none") as Task["priority"] };
    case "type":
      return { type: (v ?? "task") as Task["type"] };
    default:
      return null; // labels: a card can be in several lanes; dropping doesn't change them
  }
}

export function Board({ api, project, tasks, allTasks, sprint, group, sort, onError, openTask, reload }: {
  api: Api;
  project: Project;
  tasks: Task[];
  allTasks: Task[]; // unfiltered, to find epics
  sprint?: Sprint;
  group: GroupBy;
  sort: SortBy;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  reload: () => Promise<void>;
}) {
  const [dragging, setDragging] = useState<{ key: string; lane: string } | null>(null);
  const [over, setOver] = useState<{ lane: string; status: string; index: number } | null>(null);
  const [local, setLocal] = useState<Task[]>(tasks);
  const [adding, setAdding] = useState<{ lane: string; status: string } | null>(null);
  const collapseKey = `board.${project.key}.collapsed.${group}`;
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set(JSON.parse(getPref(collapseKey) || "[]") as string[]));
  const cells = useRef<Record<string, HTMLDivElement | null>>({});
  useEffect(() => setLocal(tasks), [tasks]);
  useEffect(() => setCollapsed(new Set(JSON.parse(getPref(collapseKey) || "[]") as string[])), [collapseKey]);

  const doneIds = useMemo(() => new Set(project.statuses.filter((s) => s.category === "done").map((s) => s.id)), [project.statuses]);
  const cutoff = Date.now() / 1000 - DONE_SHOWN_DAYS * 86400;
  const shown = local.filter((t) => !doneIds.has(t.status) || sprint || (t.done_at ?? 0) > cutoff);
  const lanes = lanesFor(group, shown, allTasks, doneIds);
  const byId = useMemo(() => new Map(allTasks.map((t) => [t.id, t])), [allTasks]);
  const cmp = compare(sort);
  const grouped = group !== "none";
  const manual = sort === "rank";

  function toggle(id: string) {
    const next = new Set(collapsed);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setCollapsed(next);
    setPref(collapseKey, JSON.stringify([...next]));
  }

  const cellKey = (lane: string, status: string) => `${lane}|${status}`;
  const inCell = (lane: Lane, s: Status) => lane.tasks.filter((t) => t.status === s.id).sort(cmp);

  function indexAt(lane: string, status: string, y: number): number {
    const cards = [...(cells.current[cellKey(lane, status)]?.querySelectorAll<HTMLElement>(".card-task:not(.dragging)") ?? [])];
    const i = cards.findIndex((c) => y < c.getBoundingClientRect().top + c.offsetHeight / 2);
    return i < 0 ? cards.length : i;
  }

  async function drop(lane: Lane, status: Status) {
    const from = dragging;
    const at = over?.index ?? 0;
    setDragging(null);
    setOver(null);
    if (!from) return;
    const moving = local.find((t) => t.key === from.key);
    if (!moving) return;
    const col = inCell(lane, status).filter((t) => t.key !== from.key);
    // Only board order has a place to drop into; other sorts just change the column.
    const after = manual ? (at > 0 ? col[at - 1] : null) : col.length ? [...col].sort((a, b) => a.rank - b.rank).at(-1)! : null;
    const change = from.lane !== lane.id ? laneFields(group, lane.id) : null;
    const rank = after ? (manual && col[at] ? (after.rank + col[at].rank) / 2 : after.rank + 1) : (col[0]?.rank ?? 0) - 1;
    setLocal((ts) =>
      ts.map((t) => (t.key === from.key ? { ...t, ...change, status: status.id, rank, done_at: status.category === "done" ? (t.done_at ?? Date.now() / 1000) : null } : t)),
    );
    try {
      if (moving.status !== status.id || manual) await api.moveTask(from.key, status.id, after?.key ?? null);
      if (change) await api.updateTask(from.key, change);
    } catch (e) {
      onError(e);
    }
    void reload();
  }

  async function add(lane: Lane, status: Status, title: string) {
    try {
      await api.createTask({ project: project.key, title, status: status.id, sprint_id: sprint?.id ?? null, ...(laneFields(group, lane.id) ?? {}) });
      void reload();
    } catch (e) {
      onError(e);
    }
  }

  function card(t: Task, lane: Lane, done: boolean) {
    const epic = group !== "epic" ? epicOf(t, byId) : undefined;
    return (
      <button
        className={`card-task ${dragging?.key === t.key ? "dragging" : ""}`}
        draggable
        onDragStart={(e) => {
          e.dataTransfer.effectAllowed = "move";
          e.dataTransfer.setData("text/plain", t.key);
          setDragging({ key: t.key, lane: lane.id });
        }}
        onDragEnd={() => {
          setDragging(null);
          setOver(null);
        }}
        onClick={() => openTask(t.key)}
      >
        {epic && <span className="card-epic" title={`Epic ${epic.key}`}>{epic.title}</span>}
        <span className="card-title">{t.title}</span>
        <CardFields fields={project.fields ?? []} task={t} />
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
          <Marks task={t} done={done} />
          {t.estimate !== null && <span className="points">{t.estimate}</span>}
          <span className="spacer" />
          <Due due={t.due} done={done} />
          <Assignee a={t.assignee} />
        </span>
      </button>
    );
  }

  function cell(lane: Lane, s: Status) {
    const items = inCell(lane, s);
    const k = cellKey(lane.id, s.id);
    const here = over?.lane === lane.id && over.status === s.id;
    return (
      <div
        key={k}
        className={`board-cell cat-${s.category} ${here ? "drop" : ""}`}
        ref={(el) => {
          cells.current[k] = el;
        }}
        onDragOver={(e) => {
          if (!dragging) return;
          e.preventDefault();
          const index = indexAt(lane.id, s.id, e.clientY);
          if (!here || over.index !== index) setOver({ lane: lane.id, status: s.id, index });
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(null);
        }}
        onDrop={(e) => {
          e.preventDefault();
          void drop(lane, s);
        }}
      >
        {adding?.lane === lane.id && adding.status === s.id && <NewCard onCancel={() => setAdding(null)} onSubmit={(title) => add(lane, s, title)} />}
        {items.map((t, i) => (
          <div key={t.id}>
            {here && manual && over.index === i && dragging?.key !== t.key && <div className="drop-line" />}
            {card(t, lane, s.category === "done")}
          </div>
        ))}
        {here && manual && over.index >= items.filter((t) => t.key !== dragging?.key).length && <div className="drop-line" />}
      </div>
    );
  }

  const cols = { gridTemplateColumns: `repeat(${project.statuses.length}, minmax(240px, 1fr))` };
  const heads = (
    <div className="board-heads" style={cols}>
      {project.statuses.map((s) => {
        const items = lanes.flatMap((l) => l.tasks).filter((t, i, all) => t.status === s.id && all.indexOf(t) === i);
        const points = items.reduce((n, t) => n + (t.estimate ?? 0), 0);
        return (
          <div key={s.id} className={`column-head cat-${s.category}`}>
            <strong>{s.name}</strong>
            <span className="muted small">
              {items.length}
              {points ? ` · ${points} pts` : ""}
            </span>
            {s.category === "done" && !sprint && <span className="muted small" title={`Done in the last ${DONE_SHOWN_DAYS} days`}>· recent</span>}
            {!grouped && (
              <button className="link small add-card" title={`Add to ${s.name}`} aria-label={`Add a task to ${s.name}`} onClick={() => setAdding({ lane: NONE, status: s.id })}>
                <Icon name="plus" size={14} />
              </button>
            )}
          </div>
        );
      })}
    </div>
  );

  return (
    <div className={`board ${grouped ? "grouped" : ""}`} role="list">
      <div className="board-inner" style={{ minWidth: project.statuses.length * 252 }}>
        {heads}
        {lanes.map((lane) => {
          const shut = grouped && collapsed.has(lane.id);
          const kids = lane.epic ? allTasks.filter((t) => t.type !== "epic" && epicOf(t, byId)?.id === lane.epic!.id) : [];
          const finished = kids.filter((t) => doneIds.has(t.status)).length;
          return (
            <section key={lane.id} className={`lane ${shut ? "shut" : ""}`} role="listitem">
              {grouped && (
                <div className="lane-head">
                  <button className="link lane-toggle" aria-expanded={!shut} onClick={() => toggle(lane.id)}>
                    <Icon name={shut ? "chevronRight" : "chevronDown"} size={14} />
                    {lane.epic && <span className="task-key">{lane.epic.key}</span>}
                    <strong>{lane.title}</strong>
                    <span className="muted small">{lane.tasks.length}</span>
                  </button>
                  {lane.epic && kids.length > 0 && (
                    <span className="lane-progress" title={`${finished} of ${kids.length} done`}>
                      <span className="progress">
                        <span style={{ width: `${(finished / kids.length) * 100}%` }} />
                      </span>
                      <span className="muted small">
                        {finished}/{kids.length}
                      </span>
                    </span>
                  )}
                  <span className="spacer" />
                  {lane.epic && (
                    <button className="link small" onClick={() => openTask(lane.epic!.key)}>
                      Open epic
                    </button>
                  )}
                  {laneFields(group, lane.id) && (
                    <button
                      className="link small"
                      title={`Add a task to ${lane.title}`}
                      aria-label={`Add a task to ${lane.title}`}
                      onClick={() => {
                        if (shut) toggle(lane.id);
                        setAdding({ lane: lane.id, status: project.statuses[0].id });
                      }}
                    >
                      <Icon name="plus" size={14} />
                    </button>
                  )}
                </div>
              )}
              {!shut && (
                <div className="lane-row" style={cols}>
                  {project.statuses.map((s) => cell(lane, s))}
                </div>
              )}
            </section>
          );
        })}
      </div>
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

export function CardFields({ fields, task }: { fields: FieldDef[]; task: Task }) {
  const shown = fields.filter((f) => f.card && task.custom[f.id] !== undefined && task.custom[f.id] !== false);
  if (!shown.length) return null;
  return (
    <span className="card-fields">
      {shown.map((f) => (
        <span key={f.id} className="chip" title={f.name}>
          {f.type === "checkbox" ? f.name : `${f.name}: ${task.custom[f.id]}`}
        </span>
      ))}
    </span>
  );
}
