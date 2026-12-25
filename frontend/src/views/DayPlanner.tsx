import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react";
import { type Api, type Block, type CalendarEvent, type DayPlan, type PlanSuggestion } from "../api";
import { useDrag } from "@amy-workspaice/suite/drag";
import { Icon } from "@amy-workspaice/suite/icons";

/** What Today hands the planner: a task dropped on the hours at a screen height. */
export type PlannerHandle = { drop: (key: string, y: number) => void };

type Props = {
  api: Api;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  onChanged: () => void;
  version: number;
  handle: MutableRefObject<PlannerHandle | null>;
};

const HOUR = 48;
const STEP = 15;
const PX = HOUR / 60;

function toMin(hhmm: string): number {
  const [h, m] = hhmm.split(":").map(Number);
  return h * 60 + (m || 0);
}

function toHhmm(min: number): string {
  const m = Math.max(0, Math.min(24 * 60 - STEP, min));
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
}

function iso(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function shiftDay(day: string, by: number): string {
  const d = new Date(`${day}T12:00:00`);
  d.setDate(d.getDate() + by);
  return iso(d);
}

function eventSpan(e: CalendarEvent, day: string): [number, number] | null {
  if (e.all_day) return null;
  const s = e.start.slice(0, 10) === day ? toMin(e.start.slice(11, 16)) : 0;
  const z = e.end.slice(0, 10) === day ? toMin(e.end.slice(11, 16)) : 24 * 60;
  return z > s ? [s, z] : null;
}

/** The day planner beside Today (AMY-104): time blocks on an hour grid, calendar events read
 * from the person's subscribed calendars, and Today's tasks not yet on the plan. Drag a task
 * from Today (or press Add) to put it on the hours; drag a block to move it, its lower edge to
 * resize it; with a block focused, Alt+Up/Down moves it and Alt+Shift+Up/Down resizes it. */
export function DayPlanner({ api, onError, openTask, onChanged, version, handle }: Props) {
  const [day, setDay] = useState(() => iso(new Date()));
  const [plan, setPlan] = useState<DayPlan | null>(null);
  const [ghost, setGhost] = useState<PlanSuggestion | null>(null);
  const [busy, setBusy] = useState(false);
  const [resizing, setResizing] = useState<{ id: string; minutes: number } | null>(null);
  const grid = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      setPlan(await api.planner(day));
    } catch (e) {
      onError(e);
    }
  }, [api, day, onError]);

  useEffect(() => {
    void load();
  }, [load, version]);

  const spans = plan
    ? [...plan.blocks.map((b) => [toMin(b.start), toMin(b.start) + b.minutes]), ...plan.events.map((e) => eventSpan(e, day)).filter((x): x is [number, number] => !!x)]
    : [];
  const workStart = plan ? toMin(plan.prefs.work_start) : 9 * 60;
  const workEnd = plan ? toMin(plan.prefs.work_end) : 17 * 60;
  const first = Math.floor(Math.min(workStart - 60, ...spans.map((s) => s[0])) / 60) * 60;
  const last = Math.ceil(Math.max(workEnd + 60, ...spans.map((s) => s[1])) / 60) * 60;
  const top = Math.max(0, first);
  const bottom = Math.min(24 * 60, last);

  function minuteAt(y: number): number {
    const r = grid.current?.getBoundingClientRect();
    if (!r) return workStart;
    return top + Math.round((y - r.top) / PX / STEP) * STEP;
  }

  function freeFrom(start: number, length: number): number {
    const taken = plan ? [...plan.blocks.map((b) => [toMin(b.start), toMin(b.start) + b.minutes] as [number, number]), ...plan.events.filter((e) => e.busy !== false).map((e) => eventSpan(e, day)).filter((x): x is [number, number] => !!x)] : [];
    let s = start;
    for (let guard = 0; guard < 200; guard++) {
      const clash = taken.filter(([a, z]) => a < s + length && s < z);
      if (!clash.length) return s;
      s = Math.ceil(Math.max(...clash.map((c) => c[1])) / STEP) * STEP;
    }
    return start;
  }

  async function add(key: string, start?: number) {
    const t = plan?.unscheduled.find((x) => x.key === key);
    const length = t?.minutes ?? 30;
    const now = new Date();
    const fromNow = day === iso(now) ? Math.ceil((now.getHours() * 60 + now.getMinutes()) / STEP) * STEP : workStart;
    const at = start ?? freeFrom(Math.max(workStart, fromNow), length);
    try {
      await api.addBlock({ day, task: key, start: toHhmm(at) });
      onChanged();
      await load();
    } catch (e) {
      onError(e);
    }
  }

  async function change(b: Block, start: number, minutes: number) {
    setPlan((p) => p && { ...p, blocks: p.blocks.map((x) => (x.id === b.id ? { ...x, start: toHhmm(start), minutes } : x)) });
    try {
      await api.updateBlock(b.id, { start: toHhmm(start), minutes });
    } catch (e) {
      onError(e);
    }
    void load();
  }

  async function remove(b: Block) {
    try {
      await api.deleteBlock(b.id);
    } catch (e) {
      onError(e);
    }
    void load();
  }

  handle.current = { drop: (key, y) => void add(key, minuteAt(y)) };

  const [moving, setMoving] = useState<{ id: string; start: number } | null>(null);
  const drag = useDrag<string>({
    onMove: (id, target) => setMoving(target?.id === "planner" ? { id, start: minuteAt(target.y) } : null),
    onDrop: (id, target) => {
      setMoving(null);
      const b = plan?.blocks.find((x) => x.id === id);
      if (b && target?.id === "planner") void change(b, minuteAt(target.y), b.minutes);
    },
    onCancel: () => setMoving(null),
  });

  function startResize(e: React.PointerEvent, b: Block) {
    e.stopPropagation();
    e.preventDefault();
    const y0 = e.clientY;
    const el = e.currentTarget as HTMLElement;
    el.setPointerCapture(e.pointerId);
    const size = (y: number) => Math.max(STEP, Math.round((b.minutes + (y - y0) / PX) / STEP) * STEP);
    const move = (ev: PointerEvent) => setResizing({ id: b.id, minutes: size(ev.clientY) });
    const up = (ev: PointerEvent) => {
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", up);
      setResizing(null);
      void change(b, toMin(b.start), size(ev.clientY));
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", up);
  }

  function onKey(e: React.KeyboardEvent, b: Block) {
    if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      void remove(b);
      return;
    }
    if (!e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
    e.preventDefault();
    const by = e.key === "ArrowUp" ? -STEP : STEP;
    if (e.shiftKey) void change(b, toMin(b.start), Math.max(STEP, b.minutes + by));
    else void change(b, toMin(b.start) + by, b.minutes);
  }

  async function suggest() {
    setBusy(true);
    try {
      setGhost(await api.suggestPlan(day));
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  async function accept() {
    if (!ghost) return;
    try {
      await api.acceptPlan(day, ghost.blocks.map((b) => ({ task: b.task, start: b.start, minutes: b.minutes })));
      setGhost(null);
      onChanged();
      await load();
    } catch (e) {
      onError(e);
    }
  }

  const hours = Array.from({ length: (bottom - top) / 60 }, (_, i) => top + i * 60);
  const today = iso(new Date());
  const nowMin = new Date().getHours() * 60 + new Date().getMinutes();
  const label = day === today ? "Today" : day === shiftDay(today, 1) ? "Tomorrow" : new Date(`${day}T12:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });

  return (
    <aside className="planner card" aria-label="Day plan">
      <div className="planner-head">
        <button className="link" aria-label="Previous day" onClick={() => { setGhost(null); setDay((d) => shiftDay(d, -1)); }}>
          <Icon name="chevronLeft" size={14} />
        </button>
        <h2>{label}</h2>
        <button className="link" aria-label="Next day" onClick={() => { setGhost(null); setDay((d) => shiftDay(d, 1)); }}>
          <Icon name="chevronRight" size={14} />
        </button>
        <span className="grow" />
        {day >= today && (
          <button className="secondary small" disabled={busy} onClick={() => void suggest()} title="Fit the day's tasks into your free time">
            <Icon name="sparkle" size={14} /> {busy ? "Fitting…" : "Suggest a plan"}
          </button>
        )}
      </div>
      {ghost && (
        <div className="planner-ghost-bar">
          {ghost.blocks.length ? (
            <>
              <span className="small">
                {ghost.blocks.length} block(s) suggested{ghost.left_over.length ? `, ${ghost.left_over.length} didn't fit` : ""}.
              </span>
              <button className="small" onClick={() => void accept()}>
                <Icon name="check" size={14} /> Accept
              </button>
              <button className="secondary small" onClick={() => setGhost(null)}>
                Discard
              </button>
            </>
          ) : (
            <span className="small muted">
              {day === today && nowMin >= workEnd ? "Your working hours are over for today; plan tomorrow, or change them in Settings." : "Nothing to fit: no open tasks for the day, or no free time in working hours."}{" "}
              <button className="link small" onClick={() => setGhost(null)}>
                OK
              </button>
            </span>
          )}
        </div>
      )}
      {plan?.calendar_app?.error && <p className="small late">Calendar: {plan.calendar_app.error} Your plan doesn't show your meetings until it's back.</p>}
      {plan?.events.some((e) => e.all_day) && (
        <div className="planner-allday">
          {plan.events.filter((e) => e.all_day).map((e) => (
            <span key={`${e.source}-${e.uid}`} className={`chip event-chip ${e.color}`} title={e.source_name}>
              {e.title}
            </span>
          ))}
        </div>
      )}
      <div className="planner-scroll">
        <div className="planner-grid" ref={grid} data-drop="planner" style={{ height: ((bottom - top) / 60) * HOUR }}>
          {hours.map((h) => (
            <div key={h} className={`planner-hour ${h < workStart || h >= workEnd ? "off" : ""}`} style={{ top: (h - top) * PX, height: HOUR }}>
              <span className="planner-time">{toHhmm(h)}</span>
            </div>
          ))}
          {day === today && nowMin >= top && nowMin < bottom && <div className="planner-now" style={{ top: (nowMin - top) * PX }} />}
          {plan?.events.map((e) => {
            const span = eventSpan(e, day);
            if (!span) return null;
            return (
              <div key={`${e.source}-${e.uid}-${e.start}`} className={`planner-event ${e.color} ${e.busy === false ? "free" : ""}`} style={{ top: (Math.max(span[0], top) - top) * PX, height: Math.max(STEP, span[1] - Math.max(span[0], top)) * PX }} title={`${e.title} · ${e.source_name}${e.busy === false ? " · free" : ""}${e.location ? ` · ${e.location}` : ""}`}>
                <span className="planner-label">{e.title}</span>
                <span className="muted small">{e.start.slice(11, 16)}–{e.end.slice(11, 16)}</span>
              </div>
            );
          })}
          {plan?.blocks.map((b) => {
            const minutes = resizing?.id === b.id ? resizing.minutes : b.minutes;
            const start = moving?.id === b.id ? moving.start : toMin(b.start);
            return (
              <div
                key={b.id}
                className={`planner-block ${b.done ? "done" : ""} ${drag.dragging === b.id ? "dragging" : ""}`}
                style={{ top: (start - top) * PX, height: Math.max(STEP, minutes) * PX }}
                tabIndex={0}
                role="button"
                aria-label={`${b.title}, ${b.start} for ${b.minutes} minutes. Alt+Up/Down moves, Alt+Shift+Up/Down resizes, Delete removes.`}
                onKeyDown={(e) => onKey(e, b)}
                onDoubleClick={() => b.task && openTask(b.task)}
                {...drag.source(b.id)}
              >
                <span className="planner-label">{b.title}</span>
                <span className="muted small">
                  {toHhmm(start)}–{toHhmm(start + minutes)}
                  {b.task && ` · ${b.task}`}
                </span>
                <span className="planner-actions">
                  {b.task && (
                    <button className="link" aria-label={`Open ${b.title}`} onClick={(e) => { e.stopPropagation(); openTask(b.task!); }}>
                      <Icon name="external" size={12} />
                    </button>
                  )}
                  <button className="link" aria-label={`Take ${b.title} off the plan`} onClick={(e) => { e.stopPropagation(); void remove(b); }}>
                    <Icon name="close" size={12} />
                  </button>
                </span>
                <span className="planner-resize" aria-hidden onPointerDown={(e) => startResize(e, b)} />
              </div>
            );
          })}
          {ghost?.blocks.map((b) => (
            <div key={`ghost-${b.task}`} className="planner-block ghost" style={{ top: (toMin(b.start) - top) * PX, height: b.minutes * PX }}>
              <span className="planner-label">{b.title}</span>
              <span className="muted small">{b.start} · suggested</span>
            </div>
          ))}
        </div>
      </div>
      {!!plan?.unscheduled.length && (
        <div className="planner-unscheduled">
          <h3 className="label">Not on the plan yet</h3>
          <ul>
            {plan.unscheduled.map((t) => (
              <li key={t.key}>
                <button className="link small" onClick={() => openTask(t.key)}>
                  {t.title}
                </button>
                <span className="muted small">{t.minutes} min</span>
                <button className="secondary small" aria-label={`Add ${t.title} to the plan`} onClick={() => void add(t.key)}>
                  <Icon name="plus" size={12} /> Add
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {plan && !plan.calendars.length && (
        <p className="muted small planner-hint">Add a calendar in Settings to see your events here.</p>
      )}
      {plan?.calendars.some((c) => c.error) && (
        <p className="small late planner-hint">
          {plan.calendars.filter((c) => c.error).map((c) => `${c.name}: ${c.error}`).join(" ")}
        </p>
      )}
    </aside>
  );
}
