import { useCallback, useEffect, useMemo, useState } from "react";
import { announce } from "../announce";
import { FILTER_COLORS, FILTER_GROUPS, FILTER_SORTS, localToday, type Api, type FilterGroup, type FilterSort, type FindResult, type Project, type SavedFilter, type SmartView, type Task, type UpcomingItem } from "../api";
import { statusOf, TaskRow } from "../components";
import { useDrag } from "@amy-workspaice/suite/drag";
import { Icon } from "@amy-workspaice/suite/icons";

type Base = {
  api: Api;
  projects: Project[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  version: number;
};

type Name = "upcoming" | "anytime" | "someday" | "logbook";

const TITLES: Record<Name, { title: string; icon: Parameters<typeof Icon>[0]["name"]; intro: string; empty: string }> = {
  upcoming: { title: "Upcoming", icon: "calendar", intro: "What's due or starting each day, with repeating tasks. Drag a task to another day to move it.", empty: "Nothing is planned for the coming weeks." },
  anytime: { title: "Anytime", icon: "listTask", intro: "Everything open you can start now, by list and project.", empty: "Nothing open right now." },
  someday: { title: "Someday", icon: "orbit", intro: "Parked ideas. Give one a date to bring it back.", empty: "Nothing parked. Tick Someday on a task without dates to park it here." },
  logbook: { title: "Logbook", icon: "book", intro: "What you finished, newest first. Untick a task to reopen it.", empty: "Nothing finished yet." },
};

function dayTitle(iso: string, today: string): string {
  const d = new Date(`${iso}T12:00:00`);
  const diff = Math.round((d.getTime() - new Date(`${today}T12:00:00`).getTime()) / 86400000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Tomorrow";
  if (diff === -1) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" });
}

function useRows(api: Api, projects: Project[], onError: (e: unknown) => void, reload: () => void) {
  const [doneNow, setDoneNow] = useState<Map<string, boolean>>(new Map());
  const isDone = (t: Task) => doneNow.get(t.id) ?? !!t.done_at;
  const where = (t: Task) => t.project_name ?? projects.find((p) => p.id === t.project_id)?.name;
  async function toggle(t: Task) {
    const done = !isDone(t);
    setDoneNow((m) => new Map(m).set(t.id, done));
    try {
      await api.completeTask(t.key, done);
      announce(`${done ? "Completed" : "Reopened"} "${t.title}"`, async () => {
        await api.completeTask(t.key, !done);
        setDoneNow((m) => new Map(m).set(t.id, !done));
        reload();
      });
    } catch (e) {
      onError(e);
    }
    reload();
  }
  return { isDone, where, toggle, status: (t: Task) => {
      const s = statusOf(projects, t);
      return s?.category === "doing" ? s.name : undefined;
    } };
}

/** Upcoming, Anytime, Someday and Logbook (AMY-94), across every list and project. */
export function SmartListView({ name, api, projects, onError, openTask, version }: Base & { name: Name }) {
  const [data, setData] = useState<SmartView | null>(null);
  const [days, setDays] = useState(28);
  const load = useCallback(() => {
    api.view(name, "me", days).then(setData).catch(onError);
  }, [api, name, days, onError]);
  useEffect(load, [load, version]);
  useEffect(() => setData(null), [name]);
  const rows = useRows(api, projects, onError, load);
  const info = TITLES[name];

  const [overDay, setOverDay] = useState<string | null>(null);
  const drag = useDrag<UpcomingItem>({
    onMove: (_i, target) => setOverDay(target?.id ?? null),
    onDrop: (item, target) => {
      setOverDay(null);
      if (target) void move(item, target.id);
    },
    onCancel: () => setOverDay(null),
  });

  async function move(item: UpcomingItem, date: string) {
    const t = item.task;
    const body: Partial<Task> = {};
    if (item.kind === "start") {
      if (t.start === date) return;
      body.start = date;
      if (t.due && t.due < date) body.due = date;
    } else {
      if (t.due === date) return;
      body.due = date;
      if (t.start && t.start > date) body.start = date;
    }
    try {
      await api.updateTask(t.key, body);
    } catch (e) {
      onError(e);
    }
    load();
  }

  const row = (t: Task, extra?: React.ReactNode) => (
    <TaskRow key={t.id} task={t} done={rows.isDone(t)} onToggle={() => void rows.toggle(t)} onOpen={() => openTask(t.key)} statusName={rows.status(t)} where={rows.where(t)} extra={extra} />
  );

  const today = data?.today ?? localToday();
  let body: React.ReactNode = <p className="muted">Loading…</p>;
  if (data?.view === "upcoming") {
    const filled = data.days.filter((d) => d.items.length);
    body = (
      <>
        {filled.length === 0 && <p className="muted">{info.empty}</p>}
        {data.days.map((d) => (
          <section key={d.date} className={`task-group day-group ${d.items.length ? "" : "empty-day"} ${overDay === d.date ? "over" : ""}`} data-drop={d.date}>
            <h2 className="label">
              {dayTitle(d.date, today)} {d.items.length > 0 && <span className="muted">{d.items.length}</span>}
            </h2>
            {d.items.length > 0 && (
              <ul className="task-list">
                {d.items.map((i) => (
                  <div key={`${i.task.id}-${i.kind}`} className={`upcoming-item kind-${i.kind}`} {...(i.kind === "repeat" ? {} : drag.source(i))}>
                    {i.kind === "repeat" ? (
                      <li className="task-row repeat-ghost">
                        <Icon name="repeat" size={14} />
                        <button className="task-open" onClick={() => openTask(i.task.key)}>
                          <span className="task-title">{i.task.title}</span>
                          <span className="task-meta muted small">repeats · {rows.where(i.task)}</span>
                        </button>
                      </li>
                    ) : (
                      row(i.task, i.kind === "start" ? <span className="muted small row-note">starts</span> : undefined)
                    )}
                  </div>
                ))}
              </ul>
            )}
          </section>
        ))}
        <button className="link small" onClick={() => setDays((n) => Math.min(120, n + 28))} disabled={days >= 120}>
          <Icon name="chevronDown" size={14} /> Show four more weeks
        </button>
      </>
    );
  } else if (data && data.view === name && "tasks" in data) {
    const tasks = data.tasks;
    if (!tasks.length) body = <p className="muted">{info.empty}</p>;
    else if (name === "logbook") {
      const byDay = new Map<string, Task[]>();
      for (const t of tasks) {
        const d = new Date((t.done_at ?? t.updated_at) * 1000);
        const k = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
        byDay.set(k, [...(byDay.get(k) ?? []), t]);
      }
      body = [...byDay].map(([d, ts]) => (
        <section key={d} className="task-group">
          <h2 className="label">
            {dayTitle(d, today)} <span className="muted">{ts.length}</span>
          </h2>
          <ul className="task-list">{ts.map((t) => row(t))}</ul>
        </section>
      ));
    } else if (name === "anytime") {
      const byProject = new Map<string, Task[]>();
      for (const t of tasks) byProject.set(t.project_id, [...(byProject.get(t.project_id) ?? []), t]);
      body = [...byProject].map(([pid, ts]) => (
        <section key={pid} className="task-group">
          <h2 className="label">
            {projects.find((p) => p.id === pid)?.name ?? ts[0].project_key} <span className="muted">{ts.length}</span>
          </h2>
          <ul className="task-list">
            {ts.map((t) =>
              row(
                t,
                t.plan ? (
                  <span className="muted small row-note" title="In your Today">
                    <Icon name="sun" size={12} />
                  </span>
                ) : (
                  <button
                    className="link row-act"
                    title="Add to Today"
                    aria-label={`Add ${t.title} to Today`}
                    onClick={async () => {
                      try {
                        await api.planTask(t.key, "today");
                      } catch (e) {
                        onError(e);
                      }
                      load();
                    }}
                  >
                    <Icon name="sun" size={14} />
                  </button>
                ),
              ),
            )}
          </ul>
        </section>
      ));
    } else body = <ul className="task-list">{tasks.map((t) => row(t))}</ul>;
  }

  return (
    <div className="page">
      <div className="section-head">
        <div>
          <h1>
            <Icon name={info.icon} /> {info.title}
          </h1>
          <p className="muted small">{info.intro}</p>
        </div>
      </div>
      {body}
    </div>
  );
}

/** A filter (AMY-101): type a query, see what matches as you type, save it with a name. */
export function FilterView({ api, projects, onError, openTask, version, filterId, initial, onSaved, onDeleted }: Base & {
  filterId?: string;
  initial?: string;
  onSaved: (f: SavedFilter) => void;
  onDeleted: () => void;
}) {
  const [saved, setSaved] = useState<SavedFilter | null>(null);
  const [query, setQuery] = useState(initial ?? "");
  const [result, setResult] = useState<FindResult | null>(null);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [color, setColor] = useState<string>("magenta");
  const [pinned, setPinned] = useState(true);
  const [sort, setSort] = useState<FilterSort>("");
  const [group, setGroup] = useState<FilterGroup>("");
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    if (!filterId) {
      setSaved(null);
      return;
    }
    api
      .filters()
      .then((fs) => {
        const f = fs.find((x) => x.id === filterId) ?? null;
        setSaved(f);
        if (f) {
          setQuery(f.query);
          setName(f.name);
          setColor(f.color || "magenta");
          setPinned(f.pinned);
          setSort(f.sort ?? "");
          setGroup(f.group ?? "");
        }
      })
      .catch(onError);
  }, [api, filterId, onError]);

  const run = useCallback(() => {
    api
      .find(query, sort, group)
      .then((r) => {
        setResult(r);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  }, [api, query, sort, group]);
  useEffect(() => {
    const t = setTimeout(run, 250);
    return () => clearTimeout(t);
  }, [run, version]);

  const rows = useRows(api, projects, onError, run);
  const byId = useMemo(() => new Map((result?.tasks ?? []).map((t) => [t.id, t])), [result]);
  const row = (t: Task) => (
    <TaskRow
      key={t.id}
      task={t}
      done={rows.isDone(t)}
      onToggle={() => void rows.toggle(t)}
      onOpen={() => openTask(t.key)}
      statusName={rows.status(t)}
      where={result?.group === "list" ? undefined : rows.where(t)}
    />
  );
  const changed = useMemo(
    () =>
      !saved ||
      saved.query !== query ||
      saved.name !== name ||
      (saved.color || "magenta") !== color ||
      saved.pinned !== pinned ||
      (saved.sort ?? "") !== sort ||
      (saved.group ?? "") !== group,
    [saved, query, name, color, pinned, sort, group],
  );

  async function save() {
    try {
      const f = saved
        ? await api.updateFilter(saved.id, { name: name.trim(), query, color, pinned, sort, group })
        : await api.saveFilter({ name: name.trim(), query, color, pinned, sort, group });
      setSaved(f);
      setSaving(false);
      onSaved(f);
    } catch (e) {
      onError(e);
    }
  }

  return (
    <div className="page filter-page">
      <div className="section-head">
        <div>
          <h1>
            <Icon name="filter" /> {saved ? saved.name : "Filter"}
          </h1>
          <p className="muted small">Find tasks across every list and project. Save a filter to keep it in the sidebar with a count.</p>
        </div>
      </div>
      <label className="filter-query">
        <Icon name="search" />
        <input
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="due < next week & #home"
          aria-label="Filter"
          spellCheck={false}
        />
      </label>
      <div className="filter-order small">
        <label>
          Sort
          <select value={sort} onChange={(e) => setSort(e.target.value as FilterSort)}>
            {Object.entries(FILTER_SORTS).map(([v, label]) => (
              <option key={v} value={v}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Group
          <select value={group} onChange={(e) => setGroup(e.target.value as FilterGroup)}>
            {Object.entries(FILTER_GROUPS).map(([v, label]) => (
              <option key={v} value={v}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className={`small filter-meaning ${error ? "danger" : "muted"}`} role="status">
        {error || (result ? `${result.description} · ${result.count} task${result.count === 1 ? "" : "s"}` : "…")}
      </p>
      <details className="filter-help">
        <summary className="small">What can I type?</summary>
        <ul className="small muted">
          <li>
            <code>due &lt; next week</code>, <code>start &gt;= today</code>, <code>overdue</code>, <code>no date</code>, <code>done &gt; last week</code>
          </li>
          <li>
            <code>#home</code>, <code>@me</code> or <code>assigned:sam</code>, <code>p1</code>…<code>p4</code>, <code>list:groceries</code>, <code>type:bug</code>,{" "}
            <code>status:"in review"</code>
          </li>
          <li>
            <code>someday</code>, <code>blocked</code>, <code>blocked &gt; 5d</code> (or <code>stuck</code>: blocked 3+ days), <code>repeating</code>, plain words for the title
          </li>
          <li>
            <code>sort:due</code> (or priority, created, updated, title, blocked) and <code>group:list</code> (or due, assignee, priority) work like the menus above.
          </li>
          <li>
            Join with <code>&amp;</code> (and) or <code>|</code> (or); put <code>-</code> or <code>not</code> in front to leave things out. Finished tasks only show if you
            mention <code>done</code>.
          </li>
        </ul>
      </details>
      <div className="head-actions filter-actions">
        {!saving && (
          <button className="primary" disabled={!!error || (!!saved && !changed)} onClick={() => (saved ? void save() : setSaving(true))}>
            {saved ? (changed ? "Save changes" : "Saved") : "Save filter"}
          </button>
        )}
        {saved &&
          (deleting ? (
            <>
              <button
                className="secondary danger"
                onClick={async () => {
                  try {
                    await api.deleteFilter(saved.id);
                    onDeleted();
                  } catch (e) {
                    onError(e);
                  }
                }}
              >
                Delete "{saved.name}"
              </button>
              <button className="secondary" onClick={() => setDeleting(false)}>
                Keep it
              </button>
            </>
          ) : (
            <button className="secondary" onClick={() => setDeleting(true)}>
              Delete
            </button>
          ))}
      </div>
      {(saving || saved) && (
        <div className="card filter-save">
          <label className="field">
            <span className="field-label">Name</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Home this week" maxLength={60} autoFocus={saving} />
          </label>
          <div className="field">
            <span className="field-label">Color</span>
            <div className="swatches" role="radiogroup" aria-label="Color">
              {FILTER_COLORS.map((c) => (
                <button key={c} type="button" role="radio" aria-checked={color === c} aria-label={c} className={`swatch dot-${c} ${color === c ? "on" : ""}`} onClick={() => setColor(c)} />
              ))}
            </div>
          </div>
          <label className="toggle small">
            <input type="checkbox" checked={pinned} onChange={(e) => setPinned(e.target.checked)} /> Show in the sidebar with a count
          </label>
          {saving && (
            <div className="head-actions">
              <button className="primary" disabled={!name.trim() || !!error} onClick={() => void save()}>
                Save
              </button>
              <button className="secondary" onClick={() => setSaving(false)}>
                Cancel
              </button>
            </div>
          )}
        </div>
      )}
      {result &&
        !error &&
        (result.groups.length ? (
          result.groups.map((g) => (
            <section key={g.id} className="task-group">
              <h2 className="label">
                {result.group === "due" && g.id ? dayTitle(g.id, localToday()) : g.name} <span className="muted">{g.ids.length}</span>
              </h2>
              <ul className="task-list">{g.ids.map((id) => byId.get(id)).map((t) => t && row(t))}</ul>
            </section>
          ))
        ) : (
          <ul className="task-list">{result.tasks.map(row)}</ul>
        ))}
      {result && !error && result.count === 0 && <p className="muted">No tasks match.</p>}
    </div>
  );
}
