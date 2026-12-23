import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useDrag, type DropTarget } from "@amy-workspaice/suite/drag";
import { Icon } from "@amy-workspaice/suite/icons";
import type { Api, Area, BulkResult, Priority, Project, Section, Task, TriageHint } from "./api";
import { QuickAdd } from "./components";
import { announce } from "./announce";

export { announce, Announcements } from "./announce";

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;
export const isoDay = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const addDays = (n: number) => {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return isoDay(d);
};

/** Puts each task back the way ``bulk`` found it, grouped so it's one call per change. */
async function undoBulk(api: Api, r: BulkResult) {
  const groups = new Map<string, { keys: string[]; fields: Record<string, unknown> }>();
  for (const [key, was] of Object.entries(r.before)) {
    if ("deleted" in was) continue;
    const id = JSON.stringify(was);
    const g = groups.get(id) ?? { keys: [], fields: was };
    g.keys.push(key);
    groups.set(id, g);
  }
  for (const g of groups.values()) {
    const { section_id, ...rest } = g.fields as Record<string, unknown> & { section_id?: string | null };
    await api.bulk(g.keys, "update", { ...rest, ...(section_id !== undefined ? { section: section_id ?? "" } : {}) } as Partial<Task>);
  }
  const deleted = Object.entries(r.before).filter(([, was]) => "deleted" in was).map(([key]) => r.done.find((d) => d.key === key)?.id ?? key);
  if (deleted.length) await api.bulk(deleted, "restore");
}

/** Run one change on many tasks and say what happened, with Undo. */
export async function bulkChange(api: Api, keys: string[], action: "update" | "move" | "complete" | "reopen" | "delete", fields: Record<string, unknown> | undefined, what: string) {
  const r = await api.bulk(keys, action, fields as Partial<Task>);
  const failed = r.failed.length ? ` (${plural(r.failed.length, "task")} couldn't: ${r.failed[0].error})` : "";
  announce(`${what} ${plural(r.done.length, "task")}${failed}`, r.done.length ? () => undoBulk(api, r) : undefined);
  return r;
}

type DialogProps = { api: Api; keys: string[]; onClose: () => void; onError: (e: unknown) => void };

/** Move tasks to another list or project, and a section there (AMY-100). */
export function MoveDialog({ api, keys, projects, onClose, onError, current, onDone }: DialogProps & { projects: Project[]; current?: string; onDone?: () => void }) {
  const [project, setProject] = useState(current ?? "");
  const [sections, setSections] = useState<Section[]>([]);
  const [section, setSection] = useState("");
  const [find, setFind] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setSection("");
    if (project) api.sections(project).then((s) => setSections(s.filter((x) => !x.archived_at))).catch(() => setSections([]));
    else setSections([]);
  }, [api, project]);
  const shown = projects.filter((p) => !p.archived_at && (p.role ?? "owner") !== "viewer" && (`${p.name} ${p.key}`.toLowerCase().includes(find.toLowerCase())));
  async function go(key = project) {
    if (!key) return;
    setBusy(true);
    try {
      await bulkChange(api, keys, "move", { project: key, ...(section ? { section } : {}) }, `Moved to ${projects.find((p) => p.key === key)?.name ?? key}:`);
      onDone?.();
      onClose();
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={keys.length === 1 ? "Move to…" : `Move ${keys.length} tasks to…`} onClose={onClose}>
      <input
        autoFocus
        placeholder="Find a list or project"
        value={find}
        onChange={(e) => setFind(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && shown.length) {
            e.preventDefault();
            setProject(shown[0].key);
          }
        }}
        aria-label="Find a list or project"
      />
      <div className="pick-list" role="listbox" aria-label="Lists and projects">
        {shown.map((p) => (
          <button key={p.id} role="option" aria-selected={project === p.key} className={project === p.key ? "on" : ""} onClick={() => setProject(p.key)} onDoubleClick={() => void go(p.key)}>
            <Icon name={p.kind === "list" ? "listBullet" : "board"} size={14} /> {p.name}
            {p.kind !== "list" && <span className="muted small"> {p.key}</span>}
          </button>
        ))}
        {!shown.length && <p className="muted small">Nothing matches.</p>}
      </div>
      {sections.length > 0 && (
        <label className="field">
          <span className="field-label">Section</span>
          <select value={section} onChange={(e) => setSection(e.target.value)}>
            <option value="">No section</option>
            {sections.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <p className="muted small">Comments, history and attachments come along. The task gets a new key there; the old one still finds it.</p>
      <div className="head-actions">
        <button className="primary" disabled={!project || busy} onClick={() => void go()}>
          Move
        </button>
        <button className="secondary" onClick={onClose}>
          Cancel
        </button>
      </div>
    </Modal>
  );
}

/** Give tasks a due date, park them for someday, or clear the date (AMY-98 "s"). */
export function DateDialog({ api, keys, onClose, onError }: DialogProps) {
  const [day, setDay] = useState(addDays(0));
  async function set(fields: Record<string, unknown>, what: string) {
    try {
      await bulkChange(api, keys, "update", fields, what);
      onClose();
    } catch (e) {
      onError(e);
    }
  }
  return (
    <Modal title={keys.length === 1 ? "When?" : `When, for ${keys.length} tasks?`} onClose={onClose}>
      <div className="date-picks">
        <button className="secondary" onClick={() => void set({ due: addDays(0) }, "Due today:")}>
          <Icon name="sun" size={14} /> Today
        </button>
        <button className="secondary" onClick={() => void set({ due: addDays(1) }, "Due tomorrow:")}>
          Tomorrow
        </button>
        <button className="secondary" onClick={() => void set({ due: addDays(((8 - new Date().getDay()) % 7) || 7) }, "Due next week:")}>
          Next week
        </button>
        <button className="secondary" onClick={() => void set({ someday: true, due: null, start: null }, "Parked for someday:")}>
          <Icon name="orbit" size={14} /> Someday
        </button>
        <button className="secondary" onClick={() => void set({ due: null }, "Cleared the date of")}>
          No date
        </button>
      </div>
      <form
        className="inline-form"
        onSubmit={(e) => {
          e.preventDefault();
          void set({ due: day }, `Due ${day}:`);
        }}
      >
        <input type="date" value={day} onChange={(e) => setDay(e.target.value)} aria-label="Due date" autoFocus />
        <button className="primary" type="submit">
          Set
        </button>
      </form>
    </Modal>
  );
}

function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: React.ReactNode; wide?: boolean }) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    document.addEventListener("keydown", esc, true);
    return () => document.removeEventListener("keydown", esc, true);
  }, [onClose]);
  return (
    <>
      <div className="drawer-scrim" onClick={onClose} />
      <div className={`dialog card organize-dialog ${wide ? "wide" : ""}`} role="dialog" aria-label={title}>
        <div className="dialog-head">
          <h2>{title}</h2>
          <button className="link small" aria-label="Close" onClick={onClose}>
            <Icon name="close" size={16} />
          </button>
        </div>
        {children}
      </div>
    </>
  );
}

export const KEYS: [string, string][] = [
  ["q", "Quick add a task, anywhere"],
  ["j / k", "Next / previous task"],
  ["Shift+j / Shift+k", "Select tasks as you go"],
  ["Shift+click, Ctrl+click", "Select tasks"],
  ["x", "Complete (or reopen)"],
  ["e or Enter", "Open"],
  ["t", "Put in Today"],
  ["s", "Schedule: a due date, or someday"],
  ["m", "Move to another list or project"],
  ["Delete", "Move to the trash"],
  ["Esc", "Clear the selection"],
  ["?", "These shortcuts"],
];

function KeysHelp({ onClose }: { onClose: () => void }) {
  return (
    <Modal title="Keyboard shortcuts" onClose={onClose}>
      <dl className="keys-help">
        {KEYS.map(([k, what]) => (
          <div key={k}>
            <dt>
              {k.split(" ").map((part, i) => (part.length <= 2 || /^[A-Z]/.test(part) ? <kbd key={i}>{part}</kbd> : <span key={i}> {part} </span>))}
            </dt>
            <dd>{what}</dd>
          </div>
        ))}
      </dl>
      <p className="muted small">Each change shows a note with Undo. In a list, Alt+arrows move and nest the task you're on.</p>
    </Modal>
  );
}

const typing = (el: EventTarget | null) => {
  const t = el as HTMLElement | null;
  return !!t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
};

function rows(): HTMLElement[] {
  return [...document.querySelectorAll<HTMLElement>(".main [data-task-key]")].filter((el) => el.offsetParent !== null);
}

type Pending = { kind: "move" | "date" | "help"; keys: string[] };

/** The keyboard and selection layer over every task view (AMY-98, AMY-100). Rows only need
 * ``data-task-key`` (and ``data-task-id``, ``data-task-done``); this does the rest. */
export function useTaskKeys({ api, projects, openTask, onError, quickAdd, enabled }: {
  api: Api;
  projects: Project[];
  openTask: (k: string) => void;
  onError: (e: unknown) => void;
  quickAdd: () => void;
  enabled: boolean;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [focus, setFocus] = useState<string | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const anchor = useRef<string | null>(null);

  const targets = useCallback((): string[] => (selected.length ? selected : focus ? [focus] : []), [selected, focus]);

  const act = useCallback(
    async (kind: string, keys: string[]) => {
      if (!keys.length) return;
      const el = (k: string) => document.querySelector<HTMLElement>(`.main [data-task-key="${CSS.escape(k)}"]`);
      try {
        if (kind === "x") {
          const done = keys.every((k) => el(k)?.dataset.taskDone === "1");
          await bulkChange(api, keys, done ? "reopen" : "complete", undefined, done ? "Reopened" : "Completed");
        } else if (kind === "delete") {
          await bulkChange(api, keys, "delete", undefined, "Moved to the trash:");
          setSelected([]);
        } else if (kind === "t") {
          const today = addDays(0);
          await Promise.all(keys.map((k) => api.planTask(k, today)));
          announce(`Put ${plural(keys.length, "task")} in Today`, () => Promise.all(keys.map((k) => api.planTask(k, null))));
        }
      } catch (e) {
        onError(e);
      }
    },
    [api, onError],
  );

  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || typing(e.target)) return;
      if (document.querySelector("[role=dialog], .drawer, .dialog")) return;
      const list = rows();
      const keys = list.map((r) => r.dataset.taskKey!);
      const k = e.key;
      const step = (by: 1 | -1) => {
        const i = focus ? keys.indexOf(focus) : -1;
        const next = keys[Math.max(0, Math.min(keys.length - 1, i < 0 ? (by > 0 ? 0 : keys.length - 1) : i + by))];
        if (!next) return;
        if (e.shiftKey) {
          setSelected((s) => [...new Set([...s, ...(focus ? [focus] : []), next])]);
        }
        setFocus(next);
        list[keys.indexOf(next)]?.scrollIntoView({ block: "nearest" });
      };
      if (k === "q" || k === "Q") quickAdd();
      else if (k === "j" || k === "J" || k === "ArrowDown") {
        if (k === "ArrowDown" && !focus) return;
        step(1);
      } else if (k === "k" || k === "K" || k === "ArrowUp") {
        if (k === "ArrowUp" && !focus) return;
        step(-1);
      } else if (k === "?") setPending({ kind: "help", keys: [] });
      else if (k === "Escape" && (selected.length || focus)) {
        setSelected([]);
        setFocus(null);
      } else if (!targets().length) return;
      else if (k === "x") void act("x", targets());
      else if (k === "e" || k === "Enter") focus && openTask(focus);
      else if (k === "t") void act("t", targets());
      else if (k === "s") setPending({ kind: "date", keys: targets() });
      else if (k === "m") setPending({ kind: "move", keys: targets() });
      else if (k === "Delete" || k === "Backspace") void act("delete", targets());
      else return;
      e.preventDefault();
    };
    const onClick = (e: MouseEvent) => {
      if (!(e.shiftKey || e.ctrlKey || e.metaKey) || typing(e.target)) return;
      const row = (e.target as HTMLElement).closest?.<HTMLElement>(".main [data-task-key]");
      if (!row) return;
      e.preventDefault();
      e.stopPropagation();
      const key = row.dataset.taskKey!;
      if (e.shiftKey && anchor.current) {
        const keys = rows().map((r) => r.dataset.taskKey!);
        const [a, b] = [keys.indexOf(anchor.current), keys.indexOf(key)].sort((x, y) => x - y);
        if (a >= 0) setSelected((s) => [...new Set([...s, ...keys.slice(a, b + 1)])]);
      } else {
        setSelected((s) => (s.includes(key) ? s.filter((x) => x !== key) : [...s, key]));
        anchor.current = key;
      }
      setFocus(key);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("click", onClick, true);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("click", onClick, true);
    };
  }, [enabled, focus, selected, targets, act, openTask, quickAdd]);

  const clear = useCallback(() => {
    setSelected([]);
    setFocus(null);
  }, []);

  const style = useMemo(() => {
    const sel = selected.map((k) => `.main [data-task-key="${CSS.escape(k)}"]`).join(",");
    const foc = focus ? `.main [data-task-key="${CSS.escape(focus)}"]` : "";
    return `${sel ? `${sel}{background:var(--selected-row,color-mix(in srgb,var(--accent,#d63384) 16%,transparent));}` : ""}${foc ? `${foc}{outline:2px solid var(--accent,#d63384);outline-offset:-2px;}` : ""}`;
  }, [selected, focus]);

  const layer = (
    <>
      {style && <style>{style}</style>}
      {selected.length > 0 && <BulkBar api={api} keys={selected} onClear={clear} onError={onError} ask={(kind) => setPending({ kind, keys: selected })} />}
      {pending?.kind === "move" && <MoveDialog api={api} keys={pending.keys} projects={projects} onClose={() => setPending(null)} onError={onError} onDone={clear} />}
      {pending?.kind === "date" && <DateDialog api={api} keys={pending.keys} onClose={() => setPending(null)} onError={onError} />}
      {pending?.kind === "help" && <KeysHelp onClose={() => setPending(null)} />}
    </>
  );
  return { layer, clear, selected, showHelp: () => setPending({ kind: "help", keys: [] }), move: (keys: string[]) => setPending({ kind: "move", keys }) };
}

/** What to do with the selected tasks: move, date, priority, label, complete, delete. */
function BulkBar({ api, keys, onClear, onError, ask }: { api: Api; keys: string[]; onClear: () => void; onError: (e: unknown) => void; ask: (kind: "move" | "date") => void }) {
  const [label, setLabel] = useState("");
  async function run(action: "update" | "complete" | "delete", fields: Record<string, unknown> | undefined, what: string) {
    try {
      await bulkChange(api, keys, action, fields, what);
      if (action === "delete") onClear();
    } catch (e) {
      onError(e);
    }
  }
  return (
    <div className="bulk-bar" role="toolbar" aria-label="Selected tasks">
      <strong>{keys.length} selected</strong>
      <button className="secondary small" onClick={() => ask("move")}>
        <Icon name="move" size={14} /> Move…
      </button>
      <button className="secondary small" onClick={() => ask("date")}>
        <Icon name="calendar" size={14} /> Date…
      </button>
      <select
        aria-label="Priority"
        value=""
        onChange={(e) => e.target.value && void run("update", { priority: e.target.value as Priority }, `Priority ${e.target.value}:`)}
      >
        <option value="">Priority…</option>
        {["urgent", "high", "medium", "low", "none"].map((p) => (
          <option key={p} value={p}>
            {p === "none" ? "No priority" : p[0].toUpperCase() + p.slice(1)}
          </option>
        ))}
      </select>
      <form
        className="inline-form"
        onSubmit={async (e) => {
          e.preventDefault();
          const l = label.trim().replace(/^#/, "").toLowerCase();
          if (!l) return;
          setLabel("");
          try {
            const before = await Promise.all(keys.map((k) => api.task(k)));
            await Promise.all(before.map((t) => (t.labels.includes(l) ? null : api.updateTask(t.key, { labels: [...t.labels, l] }))));
            announce(`Labelled ${plural(keys.length, "task")} #${l}`, () => Promise.all(before.map((t) => api.updateTask(t.key, { labels: t.labels }))));
          } catch (err) {
            onError(err);
          }
        }}
      >
        <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="#label" aria-label="Add a label" size={8} />
      </form>
      <button className="secondary small" onClick={() => void run("complete", undefined, "Completed")}>
        <Icon name="check" size={14} /> Complete
      </button>
      <button className="secondary small danger" onClick={() => void run("delete", undefined, "Moved to the trash:")}>
        <Icon name="trash" size={14} /> Delete
      </button>
      <button className="link small" onClick={onClear}>
        Clear
      </button>
    </div>
  );
}

/** Quick add from anywhere (AMY-96): Q or the + button, into the Inbox unless the line says
 * +LIST. */
export function QuickAddDialog({ api, onClose, onError, project }: { api: Api; onClose: () => void; onError: (e: unknown) => void; project?: string }) {
  return (
    <Modal title="Add a task" onClose={onClose} wide>
      <QuickAdd
        api={api}
        project={project}
        autoFocus
        preview
        placeholder="Call the bank tomorrow !high #home +LIST /Section"
        onError={onError}
        onAdded={(t) => announce(`Added "${t.title}" to ${t.project_name ?? t.project_key}`, () => api.deleteTask(t.key))}
      />
      <p className="muted small">
        <kbd>Enter</kbd> adds it and leaves this open for the next one. Paste several lines to add one task per line. <kbd>Esc</kbd> closes.
      </p>
    </Modal>
  );
}

/** One Inbox task at a time (AMY-93): pick where it goes (a hint, Amy's idea, or any list),
 * give it a date, park it, or delete it. */
export function Triage({ api, inbox, projects, onClose, onError, openTask }: { api: Api; inbox: string; projects: Project[]; onClose: () => void; onError: (e: unknown) => void; openTask: (k: string) => void }) {
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [i, setI] = useState(0);
  const [hints, setHints] = useState<Record<string, TriageHint["suggestions"]>>({});
  const [amy, setAmy] = useState<"idle" | "asking" | "done">("idle");
  const [picking, setPicking] = useState<"move" | "date" | null>(null);
  const [done, setDone] = useState(0);

  useEffect(() => {
    api
      .inboxWaiting()
      .then(async (top) => {
        setTasks(top);
        if (top.length) {
          const hs = await api.triageHints(top.map((t) => t.key));
          setHints(Object.fromEntries(hs.map((h) => [h.key, h.suggestions])));
        }
      })
      .catch(onError);
  }, [api, inbox, onError]);

  const t = tasks?.[i];
  const next = () => {
    setPicking(null);
    setI((n) => n + 1);
  };

  async function moveTo(project: string, section: string | null, name: string) {
    if (!t) return;
    try {
      const moved = await api.moveToProject(t.key, project, section);
      announce(`Moved "${t.title}" to ${name}`, () => api.moveToProject(moved.key, inbox));
      setDone((d) => d + 1);
      next();
    } catch (e) {
      onError(e);
    }
  }

  async function change(fields: Partial<Task>, what: string) {
    if (!t) return;
    try {
      const was = { due: t.due, start: t.start, someday: t.someday };
      await api.updateTask(t.key, fields);
      announce(`${what}: "${t.title}"`, () => api.updateTask(t.key, was));
      setDone((d) => d + 1);
      next();
    } catch (e) {
      onError(e);
    }
  }

  async function remove() {
    if (!t) return;
    try {
      await api.deleteTask(t.key);
      announce(`Moved "${t.title}" to the trash`, () => api.restoreTask(t.id));
      setDone((d) => d + 1);
      next();
    } catch (e) {
      onError(e);
    }
  }

  async function askAmy() {
    if (!tasks) return;
    setAmy("asking");
    try {
      const rest = tasks.slice(i, i + 40).map((x) => x.key);
      const r = await api.aiTriage(rest);
      setHints((h) => {
        const out = { ...h };
        for (const s of r.suggestions) {
          const rest2 = (out[s.key] ?? []).filter((x) => !(x.project === s.project && x.section === s.section));
          out[s.key] = [{ project: s.project, project_name: s.project_name, section: s.section, reason: `Amy: ${s.reason}` }, ...rest2];
        }
        return out;
      });
      setAmy("done");
    } catch (e) {
      setAmy("idle");
      onError(e);
    }
  }

  const options = (t && hints[t.key]) || [];
  useEffect(() => {
    if (picking) return;
    const onKey = (e: KeyboardEvent) => {
      if (typing(e.target) || e.ctrlKey || e.metaKey || e.altKey || !t) return;
      const n = Number(e.key);
      if (n >= 1 && n <= options.length) void moveTo(options[n - 1].project, options[n - 1].section, options[n - 1].project_name);
      else if (e.key === "m") setPicking("move");
      else if (e.key === "d") setPicking("date");
      else if (e.key === "t") void change({ due: addDays(0) }, "Due today");
      else if (e.key === "s") void change({ someday: true, due: null, start: null }, "Parked for someday");
      else if (e.key === "Delete" || e.key === "Backspace") void remove();
      else if (e.key === "n" || e.key === "ArrowRight") next();
      else if (e.key === "a" && amy === "idle") void askAmy();
      else return;
      e.preventDefault();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  });

  return (
    <Modal title="Empty your Inbox" onClose={onClose} wide>
      {!tasks && <p className="muted">Loading…</p>}
      {tasks && !t && (
        <div className="triage-done">
          <Icon name="inbox" size={28} />
          <p>{tasks.length ? `Inbox sorted: ${plural(done, "task")} placed.` : "Your Inbox is empty."}</p>
          <button className="primary" onClick={onClose}>
            Done
          </button>
        </div>
      )}
      {t && (
        <div className="triage">
          <p className="muted small">
            {i + 1} of {tasks!.length}
          </p>
          <button className="triage-title link" onClick={() => openTask(t.key)} title="Open it">
            {t.title}
          </button>
          {(t.labels.length > 0 || t.due) && (
            <p className="muted small">
              {t.labels.map((l) => `#${l}`).join(" ")} {t.due && `due ${t.due}`}
            </p>
          )}
          <div className="triage-options" aria-label="Where it might go">
            {options.map((o, n) => (
              <button key={`${o.project}-${o.section}`} className="secondary" title={o.reason} onClick={() => void moveTo(o.project, o.section, o.project_name)}>
                <kbd>{n + 1}</kbd> {o.project_name}
                {o.section && <> › {o.section}</>}
                <span className="muted small"> {o.reason.startsWith("Amy:") ? "Amy's idea" : ""}</span>
              </button>
            ))}
            {!options.length && <span className="muted small">No idea where this goes yet.</span>}
            {amy !== "done" && (
              <button className="link small" disabled={amy === "asking"} onClick={() => void askAmy()}>
                <Icon name="sparkle" size={14} /> {amy === "asking" ? "Asking Amy…" : "Ask Amy"} <kbd>a</kbd>
              </button>
            )}
          </div>
          <div className="triage-actions">
            <button className="secondary" onClick={() => setPicking("move")}>
              <Icon name="move" size={14} /> Another list… <kbd>m</kbd>
            </button>
            <button className="secondary" onClick={() => void change({ due: addDays(0) }, "Due today")}>
              <Icon name="sun" size={14} /> Today <kbd>t</kbd>
            </button>
            <button className="secondary" onClick={() => setPicking("date")}>
              <Icon name="calendar" size={14} /> A date… <kbd>d</kbd>
            </button>
            <button className="secondary" onClick={() => void change({ someday: true, due: null, start: null }, "Parked for someday")}>
              <Icon name="orbit" size={14} /> Someday <kbd>s</kbd>
            </button>
            <button className="secondary danger" onClick={() => void remove()}>
              <Icon name="trash" size={14} /> Delete <kbd>Del</kbd>
            </button>
            <button className="link" onClick={next}>
              Skip <kbd>n</kbd>
            </button>
          </div>
        </div>
      )}
      {t && picking === "move" && (
        <MoveDialog
          api={api}
          keys={[t.key]}
          projects={projects.filter((p) => p.key !== inbox)}
          onError={onError}
          onClose={() => {
            setPicking(null);
            api
              .task(t.key)
              .then((x) => {
                if (x.project_key !== inbox) {
                  setDone((d) => d + 1);
                  next();
                }
              })
              .catch(() => next());
          }}
        />
      )}
      {t && picking === "date" && (
        <DateDialog
          api={api}
          keys={[t.key]}
          onError={onError}
          onClose={() => {
            setPicking(null);
            next();
          }}
        />
      )}
    </Modal>
  );
}

type SideProps = {
  api: Api;
  projects: Project[];
  areas: Area[];
  activeKey: string | null;
  open: (key: string) => void;
  reload: () => void;
  onError: (e: unknown) => void;
  hide?: string | null;
  person: (who: string) => string;
};

/** Lists and projects in the sidebar, in your order and your areas (AMY-97, AMY-181): drag
 * to reorder or into an area (hold on a phone), Alt+Up/Down on one to move it. */
export function SidebarProjects({ api, projects, areas, activeKey, open, reload, onError, hide, person }: SideProps) {
  const [over, setOver] = useState<{ id: string; at: "before" | "after" | "into" } | null>(null);
  const [naming, setNaming] = useState<string | null>(null);
  const [menu, setMenu] = useState<string | null>(null);
  const shown = projects.filter((p) => p.key !== hide);
  const groups: { area: Area | null; items: Project[] }[] = [{ area: null, items: shown.filter((p) => !p.area || !areas.some((a) => a.id === p.area)) }, ...areas.map((a) => ({ area: a, items: shown.filter((p) => p.area === a.id) }))];

  async function act(f: () => Promise<unknown>) {
    try {
      await f();
    } catch (e) {
      onError(e);
    }
    reload();
  }

  function spot(target: DropTarget | null, moving: string): { id: string; at: "before" | "after" | "into" } | null {
    if (!target || target.id === moving) return null;
    if (target.id.startsWith("area:")) return { id: target.id, at: "into" };
    const r = target.el.getBoundingClientRect();
    return { id: target.id, at: target.y - r.top < r.height / 2 ? "before" : "after" };
  }

  const drag = useDrag<string>({
    onMove: (key, target) => setOver(spot(target, key)),
    onCancel: () => setOver(null),
    onDrop: (key, target) => {
      setOver(null);
      const s = spot(target, key);
      if (!s) return;
      if (s.id.startsWith("area:")) {
        const id = s.id.slice(5);
        void act(() => api.moveProject({ project: key, area: id || null, position: "last" }));
      } else void act(() => api.moveProject({ project: key, [s.at === "before" ? "before" : "after"]: s.id }));
    },
  });

  function nudge(p: Project, list: Project[], by: -1 | 1) {
    const i = list.findIndex((x) => x.id === p.id);
    const other = list[i + by];
    if (other) void act(() => api.moveProject({ project: p.key, [by < 0 ? "before" : "after"]: other.key }));
  }

  return (
    <nav className="project-nav">
      {groups.map(({ area, items }) => (
        <div key={area?.id ?? "none"} className="area-group">
          {area && (
            <div className={`area-head ${over?.id === `area:${area.id}` ? "drop-into" : ""}`} data-drop={`area:${area.id}`}>
              <button className="link small area-toggle" aria-expanded={!area.collapsed} onClick={() => void act(() => api.updateArea(area.id, { collapsed: !area.collapsed }))}>
                <Icon name={area.collapsed ? "chevronRight" : "chevronDown"} size={12} />
                {naming === area.id ? null : <span className="label">{area.name}</span>}
              </button>
              {naming === area.id && (
                <form
                  className="inline-form"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const name = new FormData(e.currentTarget).get("name") as string;
                    setNaming(null);
                    void act(() => api.updateArea(area.id, { name }));
                  }}
                >
                  <input name="name" defaultValue={area.name} autoFocus aria-label="Area name" onBlur={() => setNaming(null)} />
                </form>
              )}
              <span className="list-menu-wrap">
                <button className="link small" aria-label={`More for ${area.name}`} aria-expanded={menu === area.id} onClick={() => setMenu((m) => (m === area.id ? null : area.id))}>
                  <Icon name="more" size={12} />
                </button>
                {menu === area.id && (
                  <div className="list-menu" role="menu" onClick={() => setMenu(null)}>
                    <button role="menuitem" onClick={() => setNaming(area.id)}>
                      <Icon name="edit" size={14} /> Rename
                    </button>
                    <button role="menuitem" onClick={() => void act(() => api.updateArea(area.id, { position: "first" }))}>
                      <Icon name="up" size={14} /> Move to the top
                    </button>
                    <button role="menuitem" onClick={() => void act(() => api.deleteArea(area.id))}>
                      <Icon name="trash" size={14} /> Remove the area (keeps its lists)
                    </button>
                  </div>
                )}
              </span>
            </div>
          )}
          {!area?.collapsed &&
            items.map((p) => (
              <button
                key={p.id}
                data-drop={p.key}
                className={`${activeKey === p.key ? "active" : ""} ${drag.dragging === p.key ? "dragging" : ""} ${over?.id === p.key ? `drop-${over.at}` : ""}`}
                {...drag.source(p.key)}
                onClick={() => open(p.key)}
                onKeyDown={(e) => {
                  if (!e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
                  e.preventDefault();
                  nudge(p, items, e.key === "ArrowUp" ? -1 : 1);
                }}
                title="Drag to reorder or into an area; Alt+Up/Down moves it"
              >
                {p.kind === "list" ? (
                  <span className="project-key small list-mark" title="A list">
                    <Icon name="listBullet" size={12} />
                  </span>
                ) : (
                  <span className="project-key small">{p.key}</span>
                )}{" "}
                {p.name}
                {p.role && p.role !== "owner" && (
                  <span className="shared-mark" title={`${person(p.owner ?? "")}'s project: you're ${p.role === "editor" ? "an editor" : "a viewer"}`}>
                    <Icon name="users" size={12} />
                  </span>
                )}
              </button>
            ))}
          {area && !area.collapsed && !items.length && <p className="muted small area-empty" data-drop={`area:${area.id}`}>Drag lists here</p>}
        </div>
      ))}
      {areas.length > 0 && drag.dragging && (
        <p className={`muted small area-empty ${over?.id === "area:" ? "drop-into" : ""}`} data-drop="area:">
          Drop here to take it out of its area
        </p>
      )}
    </nav>
  );
}
