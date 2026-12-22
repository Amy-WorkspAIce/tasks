import { useMemo, useState } from "react";
import { localToday, type Api, type Project, type Sprint, type Task } from "../api";
import { PriorityMark } from "../components";
import { useDrag } from "@amy-workspaice/suite/drag";
import { Icon } from "@amy-workspaice/suite/icons";

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const MAX_PER_DAY = 4;

/** The first day of the week for this browser's locale (0 = Sunday, 1 = Monday). */
function weekStart(): number {
  try {
    const loc = new Intl.Locale(navigator.language) as Intl.Locale & { getWeekInfo?: () => { firstDay: number }; weekInfo?: { firstDay: number } };
    const first = (loc.getWeekInfo?.() ?? loc.weekInfo)?.firstDay;
    if (first) return first % 7;
  } catch {}
  return 0;
}

/** A month of tasks by due date, plus where they start. Drag a task to another day to
 * reschedule it (or move its start); sprints show as bands. */
export function CalendarView({ api, project, tasks, sprints, onError, openTask, reload }: {
  api: Api;
  project: Project;
  tasks: Task[];
  sprints: Sprint[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  reload: () => Promise<void> | void;
}) {
  const today = localToday();
  const [month, setMonth] = useState(() => {
    const d = new Date();
    return new Date(d.getFullYear(), d.getMonth(), 1);
  });
  const [over, setOver] = useState<string | null>(null);
  const drag = useDrag<string>({
    onMove: (_key, target) => setOver(target?.id ?? null),
    onDrop: (key, target) => {
      setOver(null);
      if (target) void move(key, target.id);
    },
    onCancel: () => setOver(null),
  });
  const [expanded, setExpanded] = useState<string | null>(null);
  const [picked, setPicked] = useState(today);
  const canEdit = project.role !== "viewer" && project.role !== "guest";
  const doneIds = useMemo(() => new Set(project.statuses.filter((s) => s.category === "done").map((s) => s.id)), [project.statuses]);

  const first = weekStart();
  const days = useMemo(() => {
    const start = new Date(month);
    start.setDate(1 - ((month.getDay() - first + 7) % 7));
    const out: Date[] = [];
    for (let i = 0; i < 42; i++) out.push(new Date(start.getFullYear(), start.getMonth(), start.getDate() + i));
    return out[35].getMonth() !== month.getMonth() ? out.slice(0, 35) : out;
  }, [month, first]);

  const byDay = useMemo(() => {
    const m = new Map<string, Task[]>();
    for (const t of tasks) {
      if (!t.due) continue;
      const list = m.get(t.due) ?? [];
      list.push(t);
      m.set(t.due, list);
    }
    const rank = { urgent: 0, high: 1, medium: 2, low: 3, none: 4 } as Record<string, number>;
    for (const list of m.values()) list.sort((a, b) => Number(doneIds.has(a.status)) - Number(doneIds.has(b.status)) || rank[a.priority] - rank[b.priority]);
    return m;
  }, [tasks, doneIds]);

  const byStart = useMemo(() => {
    const m = new Map<string, Task[]>();
    for (const t of tasks) {
      if (!t.start || t.start === t.due || doneIds.has(t.status)) continue;
      m.set(t.start, [...(m.get(t.start) ?? []), t]);
    }
    return m;
  }, [tasks, doneIds]);

  const undated = tasks.filter((t) => !t.due && !doneIds.has(t.status)).length;
  const overdue = tasks.filter((t) => t.due && t.due < today && !doneIds.has(t.status)).length;
  const sprintOn = (day: string) => sprints.find((s) => s.state !== "closed" && s.start && s.end && s.start <= day && day <= s.end);

  async function move(item: string, day: string) {
    const starts = item.startsWith("start:");
    const key = starts ? item.slice(6) : item;
    const t = tasks.find((x) => x.key === key);
    if (!t || (starts ? t.start : t.due) === day) return;
    try {
      await api.updateTask(key, starts ? { start: day } : { due: day });
      await reload();
    } catch (e) {
      onError(e);
    }
  }

  const names = Array.from({ length: 7 }, (_, i) => new Date(2023, 0, 1 + ((first + i) % 7)).toLocaleDateString(undefined, { weekday: "short" }));
  const title = month.toLocaleDateString(undefined, { month: "long", year: "numeric" });

  return (
    <div className="calendar">
      <div className="calendar-head">
        <button className="secondary small" aria-label="Previous month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}>
          <Icon name="chevronLeft" />
        </button>
        <h2>{title}</h2>
        <button className="secondary small" aria-label="Next month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}>
          <Icon name="chevronRight" />
        </button>
        <button className="link small" onClick={() => setMonth(new Date(new Date().getFullYear(), new Date().getMonth(), 1))}>
          Today
        </button>
        <span className="muted small calendar-note">
          {overdue > 0 && <span className="overdue">{overdue} overdue · </span>}
          {undated} open without a due date{canEdit ? " · drag a task to another day to reschedule it (on a phone: hold it first, or tap the day)" : ""}
        </span>
      </div>
      <div className="calendar-grid" role="grid" aria-label={title}>
        {names.map((n) => (
          <div key={n} className="calendar-dow" role="columnheader">
            {n}
          </div>
        ))}
        {days.map((d) => {
          const day = iso(d);
          const list = byDay.get(day) ?? [];
          const sprint = sprintOn(day);
          const showAll = expanded === day;
          const shown = showAll ? list : list.slice(0, MAX_PER_DAY);
          return (
            <div
              key={day}
              role="gridcell"
              className={[
                "calendar-day",
                d.getMonth() !== month.getMonth() && "other-month",
                day === today && "today",
                over === day && "drop-over",
                picked === day && "picked",
                sprint && "in-sprint",
              ]
                .filter(Boolean)
                .join(" ")}
              data-drop={day}
              onClick={(e) => {
                if (e.target === e.currentTarget || (e.target as HTMLElement).closest(".calendar-date")) setPicked(day);
              }}
            >
              <div className="calendar-date">
                <span>{d.getDate()}</span>
                {sprint && sprint.start === day && <span className="sprint-tag" title={sprint.goal || sprint.name}>{sprint.name}</span>}
              </div>
              {(byStart.get(day) ?? []).map((t) => (
                <button
                  key={`s${t.id}`}
                  className="calendar-task starts"
                  {...drag.source(`start:${t.key}`, !canEdit)}
                  onClick={() => openTask(t.key)}
                  title={`${t.key} ${t.title} starts${t.due ? ` (due ${t.due})` : ""}`}
                >
                  <Icon name="play" size={10} />
                  <span className="calendar-task-title">{t.title}</span>
                </button>
              ))}
              {shown.map((t) => {
                const done = doneIds.has(t.status);
                return (
                  <button
                    key={t.id}
                    className={`calendar-task${done ? " done" : ""}${!done && day < today ? " late" : ""}`}
                    {...drag.source(t.key, !canEdit)}
                    onClick={() => openTask(t.key)}
                    title={`${t.key} ${t.title}`}
                  >
                    <PriorityMark p={t.priority} />
                    <span className="calendar-task-title">{t.title}</span>
                  </button>
                );
              })}
              {list.length > MAX_PER_DAY && (
                <button className="link small" onClick={() => setExpanded(showAll ? null : day)}>
                  {showAll ? "Less" : `${list.length - MAX_PER_DAY} more`}
                </button>
              )}
            </div>
          );
        })}
      </div>
      <section className="calendar-agenda" aria-label="Tasks on the chosen day">
        <h3>{new Date(`${picked}T00:00`).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}</h3>
        {(byDay.get(picked) ?? []).length === 0 ? (
          <p className="muted small">Nothing due. Tap another day to see its tasks.</p>
        ) : (
          <ul className="task-list">
            {(byDay.get(picked) ?? []).map((t) => (
              <li key={t.id} className={`agenda-row${doneIds.has(t.status) ? " done" : ""}`}>
                <button className="agenda-open" onClick={() => openTask(t.key)}>
                  <span className="task-key">{t.key}</span>
                  <PriorityMark p={t.priority} />
                  <span className="task-title">{t.title}</span>
                </button>
                {canEdit && (
                  <input
                    type="date"
                    aria-label={`Due date for ${t.key}`}
                    value={t.due ?? ""}
                    onChange={(e) => e.target.value && void move(t.key, e.target.value)}
                  />
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
      {!tasks.some((t) => t.due) && (
        <p className="muted small calendar-empty">
          <Icon name="calendar" size={14} /> Nothing here has a due date yet. Give tasks one (or ask Amy) and they show up on the calendar.
        </p>
      )}
    </div>
  );
}
