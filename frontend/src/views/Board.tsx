import { useEffect, useMemo, useRef, useState } from "react";
import { getPref, isMe, person, setPref, type Api, type BoardSettings, type BoardView, type CardPart, type Column, type FieldDef, type Project, type Sprint, type Task } from "../api";
import { Assignee, blockedAge, Due, Marks, staleBlock, PRIORITIES, PriorityMark, TypeMark } from "../components";
import { useDrag } from "@amy-workspaice/suite/drag";
import { Icon } from "@amy-workspaice/suite/icons";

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
const TYPE_ORDER = ["story", "task", "bug", "milestone", "epic"];
const TYPE_NAMES: Record<string, string> = { story: "Stories", task: "Tasks", bug: "Bugs", milestone: "Milestones", epic: "Epics" };
const NONE = "__none";

export const CARD_PARTS: [CardPart, string][] = [
  ["epic", "Epic"],
  ["fields", "Custom fields"],
  ["labels", "Labels"],
  ["type", "Type"],
  ["priority", "Priority"],
  ["checklist", "Checklist progress"],
  ["subtasks", "Subtask count"],
  ["points", "Points"],
  ["due", "Due date"],
  ["assignee", "Assignee"],
];

const FALLBACK: BoardSettings = { hidden: [], group: "none", sort: "rank", done_days: 14, compact: false, card_hide: [], blocked_column: true, hide_empty: true, hide_empty_columns: false };
const BLOCKED: Column = { id: "__blocked", name: "Blocked", category: "blocked" };

/** The board's settings for you, saved on the server (so every device shows the same board):
 * the project's default, with your own changes on top. */
export function useBoardView(api: Api, projectKey: string, onError: (e: unknown) => void) {
  const [view, setView] = useState<BoardView | null>(null);
  useEffect(() => {
    let live = true;
    api
      .boardSettings(projectKey)
      .then(async (v) => {
        const group = getPref(`board.${projectKey}.group`) as GroupBy;
        const sort = getPref(`board.${projectKey}.sort`) as SortBy;
        if (!v.mine && ((group && group !== "none") || (sort && sort !== "rank"))) {
          v = await api.setBoardSettings(projectKey, { ...(group ? { group } : {}), ...(sort ? { sort } : {}) });
        }
        setPref(`board.${projectKey}.group`, "");
        setPref(`board.${projectKey}.sort`, "");
        if (live) setView(v);
      })
      .catch(onError);
    return () => {
      live = false;
    };
  }, [api, projectKey, onError]);
  const settings = view?.effective ?? FALLBACK;
  async function save(change: Partial<BoardSettings> | null, which: "mine" | "default" = "mine") {
    if (view && change) setView({ ...view, effective: { ...view.effective, ...change } });
    try {
      const body = which === "mine" && change ? { ...(view?.mine ?? {}), ...change } : change;
      setView(await api.setBoardSettings(projectKey, body, which));
    } catch (e) {
      onError(e);
    }
  }
  return {
    view,
    settings,
    group: settings.group,
    sort: settings.sort,
    setGroup: (g: GroupBy) => void save({ group: g }),
    setSort: (s: SortBy) => void save({ sort: s }),
    save,
  };
}

/** The gear on the board: columns to show, and how cards look. */
export function BoardMenu({ project, view, save }: { project: Project; view: BoardView | null; save: (c: Partial<BoardSettings> | null, which?: "mine" | "default") => Promise<void> }) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const close = (e: Event) => {
      const el = ref.current;
      if (!el?.open) return;
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !el.contains(e.target as Node)) el.open = false;
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", close);
    };
  }, []);
  if (!view) return null;
  const s = view.effective;
  const hidden = s.hidden.length;
  const toggleColumn = (id: string, show: boolean) => void save({ hidden: show ? s.hidden.filter((h) => h !== id) : [...s.hidden, id] });
  const toggleCard = (part: CardPart, show: boolean) => void save({ card_hide: show ? s.card_hide.filter((p) => p !== part) : [...s.card_hide, part] });
  const open = () => ref.current && (ref.current.open = true);
  return (
    <>
      {hidden > 0 && (
        <button className="chip hidden-chip" onPointerDown={(e) => e.stopPropagation()} onClick={open} title={project.statuses.filter((x) => s.hidden.includes(x.id)).map((x) => x.name).join(", ")}>
          {hidden} hidden
        </button>
      )}
      <details className="menu board-menu" ref={ref}>
        <summary className="link" aria-label="Board settings" title="Board settings">
          <Icon name="settings" />
        </summary>
        <div className="menu-items board-settings">
          <strong className="small">Columns</strong>
          {project.statuses.map((st) => {
            const shown = !s.hidden.includes(st.id);
            const last = shown && project.statuses.length - hidden <= 1;
            return (
              <label key={st.id} className="toggle small">
                <input type="checkbox" checked={shown} disabled={last} onChange={(e) => toggleColumn(st.id, e.target.checked)} /> {st.name}
              </label>
            );
          })}
          <label className="toggle small" title="Tasks waiting on another task, or on something you wrote down, gather here until they're unblocked">
            <input type="checkbox" checked={s.blocked_column} onChange={(e) => void save({ blocked_column: e.target.checked })} /> Blocked
          </label>
          <p className="muted small">Hidden columns only leave the board: their tasks still show in lists, search and Today.</p>
          <strong className="small">Empty groups</strong>
          <label className="toggle small" title="Rows (when the board is grouped) with no card left after filters and hidden columns">
            <input type="checkbox" checked={s.hide_empty} onChange={(e) => void save({ hide_empty: e.target.checked })} /> Hide empty rows
          </label>
          <label className="toggle small" title="Columns with no card left after filters. Off by default: empty columns are still places to drop cards">
            <input type="checkbox" checked={s.hide_empty_columns} onChange={(e) => void save({ hide_empty_columns: e.target.checked })} /> Hide empty columns
          </label>
          <label className="small board-days">
            Show finished tasks for
            <input type="number" min={0} max={365} value={s.done_days} onChange={(e) => void save({ done_days: Math.max(0, Math.min(365, Number(e.target.value) || 0)) })} />
            days
          </label>
          <label className="toggle small">
            <input type="checkbox" checked={s.compact} onChange={(e) => void save({ compact: e.target.checked })} /> Compact cards (title and key)
          </label>
          {!s.compact && (
            <>
              <strong className="small">On cards</strong>
              <div className="card-parts">
                {CARD_PARTS.map(([id, name]) => (
                  <label key={id} className="toggle small">
                    <input type="checkbox" checked={!s.card_hide.includes(id)} onChange={(e) => toggleCard(id, e.target.checked)} /> {name}
                  </label>
                ))}
              </div>
            </>
          )}
          <div className="board-menu-foot">
            {view.mine ? (
              <button className="link small" onClick={() => void save(null)} title="Forget your own settings for this board">
                Use the project's default
              </button>
            ) : (
              <span className="muted small">Using the project's default</span>
            )}
            {view.can_set_default && view.mine && (
              <button className="link small" onClick={() => void save(s, "default")} title="Everyone without their own settings sees this">
                Make this the default
              </button>
            )}
          </div>
        </div>
      </details>
    </>
  );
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
  id: string;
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
      return null;
  }
}

export function Board({ api, project, tasks, allTasks, sprint, settings, onError, openTask, reload, onSettings }: {
  api: Api;
  project: Project;
  tasks: Task[];
  allTasks: Task[];
  sprint?: Sprint;
  settings: BoardSettings;
  onSettings?: (change: Partial<BoardSettings>) => void;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  reload: () => Promise<void>;
}) {
  const [dragging, setDragging] = useState<{ key: string; lane: string } | null>(null);
  const [over, setOver] = useState<{ lane: string; status: string; index: number } | null>(null);
  const [local, setLocal] = useState<Task[]>(tasks);
  const [adding, setAdding] = useState<{ lane: string; status: string } | null>(null);
  const { group, sort, hidden, compact } = settings;
  const off = new Set(settings.card_hide);
  const blockedCol = settings.blocked_column !== false;
  const allColumns: Column[] = useMemo(() => {
    const shownCols: Column[] = project.statuses.filter((s) => !hidden.includes(s.id));
    if (!blockedCol) return shownCols;
    const at = shownCols.findIndex((s) => s.category === "done");
    return at < 0 ? [...shownCols, BLOCKED] : [...shownCols.slice(0, at), BLOCKED, ...shownCols.slice(at)];
  }, [project.statuses, hidden, blockedCol]);
  const [blocking, setBlocking] = useState<{ key: string; reason: string } | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [moved, setMoved] = useState<{ key: string; title: string; from: string; to: string } | null>(null);
  const before = useRef(new Map<string, string>());
  useEffect(() => {
    const was = before.current;
    for (const t of tasks) {
      const old = was.get(t.id);
      if (old && old !== t.status && hidden.includes(t.status) && !hidden.includes(old)) {
        setMoved({ key: t.key, title: t.title, from: old, to: t.status });
        setTimeout(() => setMoved((m) => (m?.key === t.key ? null : m)), 8000);
      }
    }
    before.current = new Map(tasks.map((t) => [t.id, t.status]));
  }, [tasks, hidden]);
  const collapseKey = `board.${project.key}.collapsed.${group}`;
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set(JSON.parse(getPref(collapseKey) || "[]") as string[]));
  const cells = useRef<Record<string, HTMLDivElement | null>>({});
  useEffect(() => setLocal(tasks), [tasks]);
  useEffect(() => setCollapsed(new Set(JSON.parse(getPref(collapseKey) || "[]") as string[])), [collapseKey]);

  const doneIds = useMemo(() => new Set(project.statuses.filter((s) => s.category === "done").map((s) => s.id)), [project.statuses]);
  const cutoff = Date.now() / 1000 - settings.done_days * 86400;
  const shown = local.filter((t) => !doneIds.has(t.status) || sprint || (t.done_at ?? 0) > cutoff);
  const allLanes = lanesFor(group, shown, allTasks, doneIds);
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
  const isBlocked = (t: Task) => blockedCol && t.blocked && !doneIds.has(t.status);
  const inCell = (lane: Lane, s: Column) =>
    (s.id === BLOCKED.id ? lane.tasks.filter(isBlocked) : lane.tasks.filter((t) => t.status === s.id && !isBlocked(t))).sort(cmp);
  const visibleIn = (lane: Lane, cols: Column[]) => cols.reduce((n, s) => n + inCell(lane, s).length, 0);
  const lanes = allLanes.filter((l) => !grouped || !settings.hide_empty || adding?.lane === l.id || visibleIn(l, allColumns) > 0);
  const kept = allColumns.filter((s) => !settings.hide_empty_columns || adding?.status === s.id || lanes.some((l) => inCell(l, s).length > 0));
  const statuses = kept.length ? kept : allColumns.slice(0, 1);
  const emptyRows = allLanes.length - lanes.length;
  const emptyCols = allColumns.length - statuses.length;

  function indexAt(lane: string, status: string, y: number): number {
    const cards = [...(cells.current[cellKey(lane, status)]?.querySelectorAll<HTMLElement>(".card-task:not(.dragging)") ?? [])];
    const i = cards.findIndex((c) => y < c.getBoundingClientRect().top + c.offsetHeight / 2);
    return i < 0 ? cards.length : i;
  }

  const split = (id: string) => {
    const cut = id.lastIndexOf("|");
    return { lane: id.slice(0, cut), status: id.slice(cut + 1) };
  };
  const drag = useDrag<{ key: string; lane: string }>({
    onStart: (item) => setDragging(item),
    onMove: (_item, target) => {
      if (!target) return setOver(null);
      const { lane, status } = split(target.id);
      const index = indexAt(lane, status, target.y);
      setOver((o) => (o?.lane === lane && o.status === status && o.index === index ? o : { lane, status, index }));
    },
    onDrop: (item, target) => {
      const where = target ? split(target.id) : null;
      const lane = where && lanes.find((l) => l.id === where.lane);
      const status = where && statuses.find((s) => s.id === where.status);
      if (lane && status) void drop(lane, status, item, indexAt(lane.id, status.id, target!.y));
      else {
        setDragging(null);
        setOver(null);
      }
    },
    onCancel: () => {
      setDragging(null);
      setOver(null);
    },
  });

  function say(text: string) {
    setNote(text);
    setTimeout(() => setNote((n) => (n === text ? null : n)), 8000);
  }

  async function block(key: string, reason: string) {
    setBlocking(null);
    if (!reason.trim()) return;
    setLocal((ts) => ts.map((t) => (t.key === key ? { ...t, blocked: true, blocked_reason: reason.trim() } : t)));
    try {
      await api.updateTask(key, { blocked_reason: reason.trim() });
    } catch (e) {
      onError(e);
    }
    void reload();
  }

  async function drop(lane: Lane, status: Column, from: { key: string; lane: string }, at: number) {
    setDragging(null);
    setOver(null);
    const moving = local.find((t) => t.key === from.key);
    if (!moving) return;
    if (status.id === BLOCKED.id) {
      if (!isBlocked(moving)) setBlocking({ key: moving.key, reason: "" });
      return;
    }
    if (isBlocked(moving)) {
      setLocal((ts) => ts.map((t) => (t.key === from.key ? { ...t, blocked: false, blocked_reason: null, status: status.id } : t)));
      try {
        let after = moving.blocked_reason ? await api.updateTask(from.key, { blocked_reason: "" }) : moving;
        if (moving.status !== status.id) after = await api.updateTask(from.key, { status: status.id });
        if (after.blocked) say(`${from.key} is still blocked by an unfinished task. Finish it, or remove the link in ${from.key}'s Linked tasks.`);
      } catch (e) {
        onError(e);
      }
      void reload();
      return;
    }
    const col = inCell(lane, status).filter((t) => t.key !== from.key);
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

  async function add(lane: Lane, status: Column, title: string) {
    try {
      await api.createTask({ project: project.key, title, status: status.id, sprint_id: sprint?.id ?? null, ...(laneFields(group, lane.id) ?? {}) });
      void reload();
    } catch (e) {
      onError(e);
    }
  }

  function card(t: Task, lane: Lane, done: boolean, inBlocked = false) {
    const epic = group !== "epic" ? epicOf(t, byId) : undefined;
    return (
      <button
        data-task-key={t.key}
        data-task-id={t.id}
        data-task-done={done ? "1" : "0"}
        className={`card-task ${dragging?.key === t.key ? "dragging" : ""}`}
        {...drag.source({ key: t.key, lane: lane.id })}
        onClick={() => openTask(t.key)}
      >
        {epic && !compact && !off.has("epic") && <span className="card-epic" title={`Epic ${epic.key}`}>{epic.title}</span>}
        <span className="card-title">{t.title}</span>
        {compact ? (
          <span className="card-foot">
            {project.kind !== "list" && <span className="task-key">{t.key}</span>}
          </span>
        ) : (
          cardBody(t, done, inBlocked)
        )}
      </button>
    );
  }

  function cardBody(t: Task, done: boolean, inBlocked: boolean) {
    return (
      <>
        {inBlocked && (
          <span className="card-blocked">
            <Icon name="block" size={12} /> {t.blocked_reason || "Waiting on another task"}
            {blockedAge(t) && <span className={`blocked-age${staleBlock(t) ? " stale" : ""}`}>{blockedAge(t)}</span>}
          </span>
        )}
        {!off.has("fields") && <CardFields fields={project.fields ?? []} task={t} />}
        {t.labels.length > 0 && !off.has("labels") && (
          <span className="card-labels">
            {t.labels.map((l) => (
              <span key={l} className="label">
                #{l}
              </span>
            ))}
          </span>
        )}
        <span className="card-foot">
          {project.kind !== "list" && <span className="task-key">{t.key}</span>}
          {!off.has("type") && <TypeMark t={t.type} />}
          {!off.has("priority") && <PriorityMark p={t.priority} />}
          {t.checklist.length > 0 && !off.has("checklist") && (
            <span className="muted small">
              <Icon name="listTask" size={12} /> {t.checklist.filter((c) => c.done).length}/{t.checklist.length}
            </span>
          )}
          {t.subtasks > 0 && !off.has("subtasks") && <span className="muted small">{t.subtasks} sub</span>}
          <Marks task={inBlocked ? { ...t, blocked: false } : t} done={done} />
          {t.estimate !== null && !off.has("points") && project.kind !== "list" && <span className="points">{t.estimate}</span>}
          <span className="spacer" />
          {!off.has("due") && <Due due={t.due} done={done} />}
          {!off.has("assignee") && <Assignee a={t.assignee} />}
        </span>
      </>
    );
  }

  function cell(lane: Lane, s: Column) {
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
        data-drop={k}
      >
        {adding?.lane === lane.id && adding.status === s.id && <NewCard onCancel={() => setAdding(null)} onSubmit={(title) => add(lane, s, title)} />}
        {items.map((t, i) => (
          <div key={t.id}>
            {here && manual && over.index === i && dragging?.key !== t.key && <div className="drop-line" />}
            {card(t, lane, s.category === "done", s.id === BLOCKED.id)}
          </div>
        ))}
        {here && manual && over.index >= items.filter((t) => t.key !== dragging?.key).length && <div className="drop-line" />}
      </div>
    );
  }

  const cols = { "--cols": statuses.length } as React.CSSProperties;
  const heads = (
    <div className="board-heads" style={cols}>
      {statuses.map((s) => {
        const items = lanes.flatMap((l) => inCell(l, s)).filter((t, i, all) => all.indexOf(t) === i);
        const points = items.reduce((n, t) => n + (t.estimate ?? 0), 0);
        return (
          <div key={s.id} className={`column-head cat-${s.category}`}>
            <strong>{s.name}</strong>
            <span className="muted small">
              {items.length}
              {points && project.kind !== "list" ? ` · ${points} pts` : ""}
            </span>
            {s.category === "done" && !sprint && <span className="muted small" title={`Done in the last ${settings.done_days} days`}>· recent</span>}
            {!grouped && s.id !== BLOCKED.id && (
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
    <div className={`board ${grouped ? "grouped" : ""} ${compact ? "compact" : ""}`} role="list">
      {note && (
        <div className="toast" role="status">
          {note}
        </div>
      )}
      {blocking && (
        <form
          className="toast block-form"
          onSubmit={(e) => {
            e.preventDefault();
            void block(blocking.key, blocking.reason);
          }}
        >
          <label htmlFor="block-reason">What is {blocking.key} waiting on?</label>
          <input id="block-reason" autoFocus maxLength={300} value={blocking.reason} placeholder="e.g. Waiting on the vendor" onChange={(e) => setBlocking({ ...blocking, reason: e.target.value })} onKeyDown={(e) => e.key === "Escape" && setBlocking(null)} />
          <button type="submit" disabled={!blocking.reason.trim()}>
            Mark blocked
          </button>
          <button type="button" className="link" onClick={() => setBlocking(null)}>
            Cancel
          </button>
          <span className="muted small">If it's waiting on another task, link them instead (Linked tasks → is blocked by).</span>
        </form>
      )}
      {moved && (
        <div className="toast" role="status">
          {moved.key} moved to {project.statuses.find((s) => s.id === moved.to)?.name ?? moved.to} (hidden).{" "}
          <button
            className="link"
            onClick={async () => {
              setMoved(null);
              try {
                await api.moveTask(moved.key, moved.from, null);
                void reload();
              } catch (e) {
                onError(e);
              }
            }}
          >
            Undo
          </button>
        </div>
      )}
      <div className="board-inner" style={{ minWidth: statuses.length * 252 }}>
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
                    {(() => {
                      const seen = visibleIn(lane, statuses);
                      const away = lane.tasks.length - seen;
                      return (
                        <span className="muted small" title={away > 0 ? `${away} more in hidden columns` : undefined}>
                          {seen}
                        </span>
                      );
                    })()}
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
                        setAdding({ lane: lane.id, status: statuses[0].id });
                      }}
                    >
                      <Icon name="plus" size={14} />
                    </button>
                  )}
                </div>
              )}
              {!shut && (
                <div className="lane-row" style={cols}>
                  {statuses.map((s) => cell(lane, s))}
                </div>
              )}
            </section>
          );
        })}
        {grouped && lanes.length === 0 && <p className="muted board-empty">No cards match on this board.</p>}
        {(emptyRows > 0 || emptyCols > 0) && (
          <p className="muted small board-hidden-note">
            {[emptyRows > 0 && `${emptyRows} empty ${emptyRows === 1 ? "row" : "rows"}`, emptyCols > 0 && `${emptyCols} empty ${emptyCols === 1 ? "column" : "columns"}`].filter(Boolean).join(" and ")} hidden
            {onSettings && (
              <>
                {" · "}
                <button className="link small" onClick={() => onSettings({ ...(emptyRows > 0 ? { hide_empty: false } : {}), ...(emptyCols > 0 ? { hide_empty_columns: false } : {}) })}>
                  Show them
                </button>
              </>
            )}
          </p>
        )}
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
