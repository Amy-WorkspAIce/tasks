import { useEffect, useMemo, useRef, useState } from "react";
import type { Api, Project, Task } from "../api";
import { Assignee, Due, Marks, PriorityMark, QuickAdd, TypeMark } from "../components";
import { useDrag, type DropTarget } from "../drag";
import { Icon } from "../icons";

type Props = {
  api: Api;
  project: Project;
  tasks: Task[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  reload: () => Promise<void>;
};

type Over = { key: string; after: boolean };

const foldKey = (project: string) => `amy.tasks.listFolded.${project}`;

/** A to-do list of a project (AMY-91): checkboxes, add as you type, edit titles in place, drag to
 * reorder, subtasks under their parent, and finished tasks folded at the bottom. */
export function ListView({ api, project, tasks, onError, openTask, reload }: Props) {
  const [local, setLocal] = useState(tasks);
  const [folded, setFolded] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(localStorage.getItem(foldKey(project.key)) ?? "[]"));
    } catch {
      return new Set();
    }
  });
  const [showDone, setShowDone] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [over, setOver] = useState<Over | null>(null);
  const addBox = useRef<HTMLDivElement>(null);
  useEffect(() => setLocal(tasks), [tasks]);

  const doneIds = useMemo(() => new Set(project.statuses.filter((s) => s.category === "done").map((s) => s.id)), [project.statuses]);
  const statusOf = (t: Task) => project.statuses.find((s) => s.id === t.status);
  const isDone = (t: Task) => doneIds.has(t.status);

  const { top, children } = useMemo(() => {
    const ids = new Set(local.map((t) => t.id));
    const sorted = [...local].sort((a, b) => a.rank - b.rank || a.created_at - b.created_at);
    const children = new Map<string, Task[]>();
    const top: Task[] = [];
    for (const t of sorted) {
      if (t.parent_id && ids.has(t.parent_id)) {
        const list = children.get(t.parent_id) ?? [];
        list.push(t);
        children.set(t.parent_id, list);
      } else top.push(t);
    }
    return { top, children };
  }, [local]);
  const parentOf = (t: Task) => (t.parent_id && local.some((x) => x.id === t.parent_id) ? t.parent_id : null);
  const open = top.filter((t) => !isDone(t));
  const done = top.filter(isDone);

  function siblings(t: Task): Task[] {
    const p = parentOf(t);
    const list = p ? (children.get(p) ?? []) : top;
    return list.filter((x) => !isDone(x));
  }

  function fold(id: string) {
    setFolded((f) => {
      const next = new Set(f);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      localStorage.setItem(foldKey(project.key), JSON.stringify([...next]));
      return next;
    });
  }

  async function act(f: () => Promise<unknown>) {
    try {
      await f();
    } catch (e) {
      onError(e);
    }
    await reload();
  }

  function toggle(t: Task) {
    const target = isDone(t)
      ? (project.statuses.find((s) => s.category === "todo") ?? project.statuses[0])
      : project.statuses.find((s) => s.category === "done");
    if (target) setLocal((ts) => ts.map((x) => (x.id === t.id ? { ...x, status: target.id } : x)));
    void act(() => api.completeTask(t.key, !isDone(t)));
  }

  function rename(t: Task, title: string) {
    setEditing(null);
    const clean = title.trim();
    if (!clean || clean === t.title) return;
    setLocal((ts) => ts.map((x) => (x.id === t.id ? { ...x, title: clean } : x)));
    void act(() => api.updateTask(t.key, { title: clean }));
  }

  /** Put ``t`` right after ``after`` among its siblings (first if null). */
  function place(t: Task, after: Task | null) {
    if (after?.id === t.id) return;
    const sib = siblings(t);
    const rest = sib.filter((x) => x.id !== t.id);
    const at = after ? rest.findIndex((x) => x.id === after.id) + 1 : 0;
    const before = rest[at];
    const lo = after ? after.rank : before ? before.rank - 1 : 0;
    const hi = before ? before.rank : lo + 2;
    setLocal((ts) => ts.map((x) => (x.id === t.id ? { ...x, rank: (lo + hi) / 2 } : x)));
    void act(() => api.reorderTask(t.key, after?.key ?? null));
  }

  function shift(t: Task, by: -1 | 1) {
    const sib = siblings(t);
    const i = sib.findIndex((x) => x.id === t.id);
    const j = i + by;
    if (i < 0 || j < 0 || j >= sib.length) return;
    place(t, by < 0 ? (sib[j - 1] ?? null) : sib[j]);
  }

  function spot(key: string, target: DropTarget | null): Over | null {
    const moving = local.find((t) => t.key === key);
    const there = target && local.find((t) => t.key === target.id);
    if (!moving || !there || there.id === moving.id || parentOf(there) !== parentOf(moving)) return null;
    const r = target.el.getBoundingClientRect();
    return { key: there.key, after: target.y > r.top + r.height / 2 };
  }

  const drag = useDrag<string>({
    onMove: (key, target) => {
      const s = spot(key, target);
      setOver((o) => (o?.key === s?.key && o?.after === s?.after ? o : s));
    },
    onDrop: (key, target) => {
      setOver(null);
      const s = spot(key, target);
      const moving = local.find((t) => t.key === key);
      const there = s && local.find((t) => t.key === s.key);
      if (!moving || !there || !s) return;
      const sib = siblings(moving).filter((x) => x.id !== moving.id);
      const i = sib.findIndex((x) => x.id === there.id);
      place(moving, s.after ? there : (sib[i - 1] ?? null));
    },
    onCancel: () => setOver(null),
  });

  function row(t: Task, depth: number, last: boolean) {
    const kids = children.get(t.id) ?? [];
    const kidsDone = kids.filter(isDone).length;
    const shut = folded.has(t.id);
    const finished = isDone(t);
    const status = statusOf(t);
    const mark = over?.key === t.key ? (over.after ? "drop-after" : "drop-before") : "";
    return (
      <li key={t.id} className="list-item">
        <div
          className={`list-row ${finished ? "done" : ""} ${mark} ${drag.dragging === t.key ? "dragging" : ""}`}
          style={{ paddingLeft: `calc(var(--space-2) + ${depth * 28}px)` }}
          data-drop={finished ? undefined : t.key}
          {...(finished || editing === t.id ? {} : drag.source(t.key))}
          tabIndex={-1}
          onKeyDown={(e) => {
            if (!e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown") || finished) return;
            e.preventDefault();
            shift(t, e.key === "ArrowUp" ? -1 : 1);
          }}
        >
          {kids.length > 0 ? (
            <button className="list-fold" data-no-drag aria-label={shut ? `Show ${t.title}'s subtasks` : `Hide ${t.title}'s subtasks`} aria-expanded={!shut} onClick={() => fold(t.id)}>
              <Icon name={shut ? "chevronRight" : "chevronDown"} size={14} />
            </button>
          ) : (
            <span className="list-fold" />
          )}
          <button className={`check ${finished ? "on" : ""}`} aria-label={finished ? `Reopen ${t.title}` : `Complete ${t.title}`} onClick={() => toggle(t)}>
            {finished && <Icon name="check" size={12} />}
          </button>
          {editing === t.id ? (
            <input
              className="list-edit"
              defaultValue={t.title}
              autoFocus
              aria-label="Title"
              onBlur={(e) => rename(t, e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setEditing(null);
                if (e.key === "Enter") {
                  e.preventDefault();
                  rename(t, e.currentTarget.value);
                  if (last) addBox.current?.querySelector("input")?.focus();
                }
              }}
            />
          ) : (
            <button className="list-title" title="Click to rename" onClick={() => setEditing(t.id)}>
              <PriorityMark p={t.priority} />
              <TypeMark t={t.type} />
              <span className="task-title">{t.title}</span>
            </button>
          )}
          <span className="task-meta">
            {status && status.category === "doing" && !finished && <span className="chip">{status.name}</span>}
            <Marks task={t} done={finished} />
            {t.labels.map((l) => (
              <span key={l} className="label">
                #{l}
              </span>
            ))}
            {kids.length > 0 && (
              <span className="muted small" title="Subtasks done">
                <Icon name="listTask" size={12} /> {kidsDone}/{kids.length}
              </span>
            )}
            <Due due={t.due} done={finished} />
            <Assignee a={t.assignee} />
          </span>
          <button className="list-open" data-no-drag title={`Open ${t.key}`} aria-label={`Open ${t.title}`} onClick={() => openTask(t.key)}>
            {project.kind !== "list" && <span className="task-key">{t.key}</span>}
            <Icon name="chevronRight" size={14} />
          </button>
        </div>
        {kids.length > 0 && !shut && <ul className="list-items">{kids.map((k, i) => row(k, depth + 1, i === kids.length - 1 && last))}</ul>}
      </li>
    );
  }

  return (
    <div className="list-view">
      {open.length === 0 && done.length === 0 && <p className="muted">Nothing here yet. Add the first task below.</p>}
      {open.length === 0 && done.length > 0 && <p className="muted">All done.</p>}
      <ul className="list-items">{open.map((t, i) => row(t, 0, i === open.length - 1))}</ul>
      <div ref={addBox} className="list-add">
        <QuickAdd
          api={api}
          project={project.key}
          placeholder="Add a task, then Enter to add the next one"
          onError={onError}
          onAdded={(t) => {
            setLocal((ts) => [...ts, { ...t, rank: Math.max(0, ...ts.map((x) => x.rank)) + 1 }]);
            void act(() => (t.project_key === project.key ? api.reorderTask(t.key, null, true) : Promise.resolve()));
          }}
        />
      </div>
      {done.length > 0 && (
        <section className="list-done">
          <button className="link small" aria-expanded={showDone} onClick={() => setShowDone((s) => !s)}>
            <Icon name={showDone ? "chevronDown" : "chevronRight"} size={14} /> {done.length} done
          </button>
          {showDone && <ul className="list-items">{done.map((t) => row(t, 0, false))}</ul>}
        </section>
      )}
      <p className="muted small list-hint">Drag a task to move it (hold it first on a phone), or press Alt+↑ / Alt+↓ on it.</p>
    </div>
  );
}
