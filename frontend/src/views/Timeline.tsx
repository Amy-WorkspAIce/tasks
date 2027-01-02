import { currentPrefs, formatDate } from "@amy-workspaice/suite/prefs";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { confirmDialog } from "@amy-workspaice/suite/dialog";
import type { Api, BaselineInfo, Project, PushMove, Task, Timeline, TimelineItem } from "../api";
import { PushOffer } from "../components";
import { Icon } from "@amy-workspaice/suite/icons";

type Zoom = "week" | "month" | "quarter";
const ZOOMS: [Zoom, string, number][] = [
  ["week", "Weeks", 36],
  ["month", "Months", 12],
  ["quarter", "Quarters", 4],
];
const ROW = 34;
const DAY = 86400000;

const dayOf = (iso: string) => Math.round(Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10)) / DAY);
const isoOf = (n: number) => new Date(n * DAY).toISOString().slice(0, 10);
const dayOfTs = (ts: number) => {
  const d = new Date(ts * 1000);
  return Math.round(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / DAY);
};
const nice = (n: number, opts: Intl.DateTimeFormatOptions) => new Date(n * DAY).toLocaleDateString(undefined, { ...opts, timeZone: "UTC" });

type Row = { item: TimelineItem; depth: number; hasKids: boolean; rollup: [number, number] | null };
type Drag = { id: string; mode: "move" | "start" | "end" | "new"; x0: number; s0: number; e0: number; dx: number; touched: boolean };
/** A touch that may become a drag: like the shared drag (AMY-84), a hold without moving picks the
 * bar up, and moving first scrolls as usual (AMY-170). */
type Press = { drag: Drag; pointerId: number; y0: number; timer: number };
const LONG_PRESS = 350;
const TOUCH_SLOP = 8;

function planned(i: TimelineItem): [number, number] | null {
  if (i.type === "milestone") return i.due ? [dayOf(i.due), dayOf(i.due)] : null;
  if (!i.start && !i.due) return null;
  return [dayOf(i.start ?? i.due!), dayOf(i.due ?? i.start!)];
}

function actual(i: TimelineItem, today: number): [number, number] | null {
  if (!i.started_at) return null;
  return [dayOfTs(i.started_at), i.done_at ? dayOfTs(i.done_at) : today];
}

function baseSpan(i: TimelineItem, pair: [string | null, string | null] | undefined): [number, number] | null {
  if (!pair) return null;
  const [s, d] = pair;
  if (i.type === "milestone") return d ? [dayOf(d), dayOf(d)] : null;
  if (!s && !d) return null;
  return [dayOf(s ?? d!), dayOf(d ?? s!)];
}

const short = (iso: string | null) => (iso ? nice(dayOf(iso), { day: "numeric", month: "short" }) : "none");

/** A project's tasks in time (AMY-109): planned bars from start to due, a thin line for when
 * work really happened (from the task's history), milestones as diamonds and arrows for
 * what blocks what. Drag a bar to move it, its ends to change the dates, or across an empty
 * row to schedule a task; on a touch screen, hold first, then drag (AMY-170). **Schedule** puts
 * an undated task on today, to drag from there. The critical path (AMY-167) is outlined; moving a task later offers
 * to push what it blocks. A saved baseline (AMY-168) shows as a faint bar behind each one,
 * with what slipped since. */
export function TimelineView({ api, project, tasks, onError, openTask, version }: {
  api: Api;
  project: Project;
  tasks: Task[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  version: number;
}) {
  const [data, setData] = useState<Timeline | null>(null);
  const [zoom, setZoom] = useState<Zoom>(() => (localStorage.getItem("amy.tasks.timelineZoom") as Zoom) || "month");
  const [hideDone, setHideDone] = useState(false);
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [drag, setDrag] = useState<Drag | null>(null);
  const dragRef = useRef<Drag | null>(null);
  const dragged = useRef(false);
  const press = useRef<Press | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const [view, setView] = useState(1200);
  const canEdit = project.role !== "viewer" && project.role !== "guest";
  const ppd = ZOOMS.find((z) => z[0] === zoom)![2];
  const [LABEL] = useState(() => (window.matchMedia("(max-width: 700px)").matches ? 160 : 280));
  const baseKey = `amy.tasks.baseline.${project.key}`;
  const [baselineId, setBaselineId] = useState(() => localStorage.getItem(baseKey) ?? "");
  const [baselines, setBaselines] = useState<BaselineInfo[]>([]);
  const [naming, setNaming] = useState<string | null>(null);
  const [showCritical, setShowCritical] = useState(() => localStorage.getItem("amy.tasks.critical") !== "off");
  const [pushOffer, setPushOffer] = useState<{ key: string; moves: PushMove[] } | null>(null);
  const [slipOpen, setSlipOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      const [tl, bs] = await Promise.all([api.timeline(project.key, true, baselineId), api.baselines(project.key)]);
      setData(tl);
      setBaselines(bs);
    } catch (e) {
      if (baselineId) {
        localStorage.removeItem(baseKey);
        setBaselineId("");
      }
      onError(e);
    }
  }, [api, project.key, onError, baselineId, baseKey]);

  function pickBaseline(id: string) {
    if (id) localStorage.setItem(baseKey, id);
    else localStorage.removeItem(baseKey);
    setBaselineId(id);
  }

  async function saveBaseline(name: string) {
    try {
      const b = await api.saveBaseline(project.key, name);
      setNaming(null);
      pickBaseline(b.id);
    } catch (e) {
      onError(e);
    }
  }

  async function dropBaseline(b: BaselineInfo) {
    if (!(await confirmDialog({ title: `Delete the baseline "${b.name}"?`, text: "The tasks keep their dates; only this saved copy goes.", ok: "Delete", danger: true }))) return;
    try {
      await api.deleteBaseline(project.key, b.id);
      pickBaseline("");
    } catch (e) {
      onError(e);
    }
  }

  useEffect(() => {
    void load();
  }, [load, version, tasks]);

  const today = data ? dayOf(data.today) : 0;
  const shown = useMemo(() => new Set(tasks.map((t) => t.id)), [tasks]);

  const rows = useMemo<Row[]>(() => {
    if (!data) return [];
    const byId = new Map(data.items.map((i) => [i.id, i]));
    const keep = new Set<string>();
    for (const i of data.items) {
      if (!shown.has(i.id) || (hideDone && i.category === "done")) continue;
      for (let cur: TimelineItem | undefined = i; cur && !keep.has(cur.id); cur = cur.parent_id ? byId.get(cur.parent_id) : undefined) keep.add(cur.id);
    }
    const kids = new Map<string, TimelineItem[]>();
    const tops: TimelineItem[] = [];
    for (const i of data.items) {
      if (!keep.has(i.id)) continue;
      if (i.parent_id && keep.has(i.parent_id)) kids.set(i.parent_id, [...(kids.get(i.parent_id) ?? []), i]);
      else tops.push(i);
    }
    const span = (i: TimelineItem): [number, number] | null => {
      let out = planned(i) ?? actual(i, today);
      for (const k of kids.get(i.id) ?? []) {
        const s = span(k);
        if (s) out = out ? [Math.min(out[0], s[0]), Math.max(out[1], s[1])] : s;
      }
      return out;
    };
    const order = (a: TimelineItem, b: TimelineItem) => {
      const sa = span(a), sb = span(b);
      if (!sa !== !sb) return sa ? -1 : 1;
      return (sa && sb ? sa[0] - sb[0] || sa[1] - sb[1] : 0) || a.key.localeCompare(b.key, undefined, { numeric: true });
    };
    const out: Row[] = [];
    const walk = (list: TimelineItem[], depth: number) => {
      for (const i of [...list].sort(order)) {
        const children = kids.get(i.id) ?? [];
        out.push({ item: i, depth, hasKids: children.length > 0, rollup: children.length ? span(i) : null });
        if (children.length && !closed.has(i.id)) walk(children, depth + 1);
      }
    };
    walk(tops, 0);
    return out;
  }, [data, shown, hideDone, closed, today]);

  const range = useMemo<[number, number]>(() => {
    let lo = today - 14, hi = today + 45;
    for (const r of rows) {
      for (const s of [planned(r.item), actual(r.item, today), r.rollup, baseSpan(r.item, data?.baseline?.dates[r.item.id])]) {
        if (!s) continue;
        lo = Math.min(lo, s[0] - 7);
        hi = Math.max(hi, s[1] + 14);
      }
    }
    hi = Math.max(hi, lo + Math.ceil(view / ppd));
    const first = new Date(lo * DAY);
    lo = Math.round(Date.UTC(first.getUTCFullYear(), first.getUTCMonth(), 1) / DAY);
    return [lo, hi];
  }, [rows, today, view, ppd, data]);

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const watch = new ResizeObserver(() => setView(el.clientWidth - LABEL));
    watch.observe(el);
    return () => watch.disconnect();
  }, [data !== null, LABEL]);

  const x = (day: number) => (day - range[0]) * ppd;
  const width = (range[1] - range[0] + 1) * ppd;

  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && data) el.scrollLeft = Math.max(0, (today - range[0]) * ppd - (el.clientWidth - LABEL) / 3);
  }, [data !== null, zoom]);

  const ticks = useMemo(() => {
    const months: { x: number; label: string }[] = [];
    const minor: { x: number; label: string; weekend?: boolean }[] = [];
    for (let d = range[0]; d <= range[1]; d++) {
      const date = new Date(d * DAY);
      if (date.getUTCDate() === 1) months.push({ x: x(d), label: nice(d, { month: zoom === "quarter" ? "short" : "long", year: "numeric" }) });
      if (zoom === "week") minor.push({ x: x(d), label: String(date.getUTCDate()), weekend: date.getUTCDay() % 6 === 0 });
      else if (zoom === "month" && date.getUTCDay() === 1) minor.push({ x: x(d), label: String(date.getUTCDate()) });
    }
    return { months, minor };
  }, [range, zoom, ppd]);

  function begin(e: ReactPointerEvent, i: TimelineItem, mode: Drag["mode"], span: [number, number] | null) {
    if (!canEdit || e.button !== 0 || press.current || dragRef.current) return;
    e.stopPropagation();
    const lane = (e.currentTarget as HTMLElement).closest(".tl-lane") as HTMLElement;
    const at = Math.floor((e.clientX - lane.getBoundingClientRect().left) / ppd) + range[0];
    const s: [number, number] = span ?? [at, at];
    const d: Drag = { id: i.id, mode, x0: e.clientX, s0: s[0], e0: s[1], dx: 0, touched: false };
    if (e.pointerType === "mouse") {
      e.preventDefault();
      dragRef.current = d;
      setDrag(d);
      return;
    }
    const pointerId = e.pointerId;
    const y0 = e.clientY;
    const timer = window.setTimeout(() => {
      const p = press.current;
      if (!p) return;
      unpress();
      navigator.vibrate?.(15);
      document.documentElement.classList.add("is-dragging");
      dragRef.current = p.drag;
      setDrag(p.drag);
    }, LONG_PRESS);
    press.current = { drag: d, pointerId, y0, timer };
    window.addEventListener("pointermove", pressMove);
    window.addEventListener("pointerup", unpress);
    window.addEventListener("pointercancel", unpress);
    window.addEventListener("contextmenu", noMenu);
  }

  function pressMove(e: PointerEvent) {
    const p = press.current;
    if (p && e.pointerId === p.pointerId && Math.hypot(e.clientX - p.drag.x0, e.clientY - p.y0) > TOUCH_SLOP) {
      clearTimeout(p.timer);
      unpress();
    }
  }

  function unpress() {
    if (press.current) clearTimeout(press.current.timer);
    press.current = null;
    window.removeEventListener("pointermove", pressMove);
    window.removeEventListener("pointerup", unpress);
    window.removeEventListener("pointercancel", unpress);
    window.removeEventListener("contextmenu", noMenu);
  }

  function noMenu(e: Event) {
    e.preventDefault();
  }

  useEffect(() => () => unpress(), []); // eslint-disable-line react-hooks/exhaustive-deps

  async function schedule(i: TimelineItem) {
    const day = isoOf(today);
    const fields = i.type === "milestone" ? { due: day } : { start: day, due: day };
    try {
      const r = await api.updateTask(i.key, fields);
      setPushOffer(r.would_push?.length ? { key: r.key, moves: r.would_push } : null);
    } catch (err) {
      onError(err);
    }
    void load();
  }

  useEffect(() => {
    if (!drag) return;
    const move = (e: PointerEvent) => {
      const d = dragRef.current;
      if (!d) return;
      const next = { ...d, dx: e.clientX - d.x0, touched: d.touched || Math.abs(e.clientX - d.x0) > 3 };
      dragRef.current = next;
      setDrag(next);
    };
    const up = () => {
      const d = dragRef.current;
      dragRef.current = null;
      setDrag(null);
      document.documentElement.classList.remove("is-dragging");
      if (!d || !data) return;
      const i = data.items.find((t) => t.id === d.id);
      if (!i) return;
      if (!d.touched) return;
      dragged.current = true;
      window.setTimeout(() => (dragged.current = false), 0);
      const [s, e] = shifted(d);
      const fields: { start?: string | null; due?: string | null } = {};
      if (i.type === "milestone") fields.due = isoOf(e);
      else {
        if (i.start || d.mode === "start" || d.mode === "new") fields.start = isoOf(s);
        if (i.due || d.mode === "end" || d.mode === "new") fields.due = isoOf(e);
      }
      if (fields.start === i.start && fields.due === i.due) return;
      setData((cur) => cur && { ...cur, items: cur.items.map((t) => (t.id === i.id ? { ...t, ...fields } : t)) });
      api.updateTask(i.key, fields).then(
        (r) => {
          setPushOffer(r.would_push?.length ? { key: r.key, moves: r.would_push } : null);
          void load();
        },
        (err) => {
          onError(err);
          void load();
        },
      );
    };
    const stop = () => {
      dragRef.current = null;
      setDrag(null);
      document.documentElement.classList.remove("is-dragging");
    };
    const cancel = (e: KeyboardEvent) => {
      if (e.key === "Escape") stop();
    };
    const noScroll = (e: TouchEvent) => e.preventDefault();
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", stop);
    window.addEventListener("keydown", cancel);
    window.addEventListener("touchmove", noScroll, { passive: false });
    window.addEventListener("contextmenu", noMenu);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", stop);
      window.removeEventListener("keydown", cancel);
      window.removeEventListener("touchmove", noScroll);
      window.removeEventListener("contextmenu", noMenu);
    };
  }, [drag !== null]);

  function shifted(d: Drag): [number, number] {
    const n = Math.round(d.dx / ppd);
    if (d.mode === "move") return [d.s0 + n, d.e0 + n];
    if (d.mode === "start") return [Math.min(d.s0 + n, d.e0), d.e0];
    if (d.mode === "end") return [d.s0, Math.max(d.e0 + n, d.s0)];
    return n >= 0 ? [d.s0, d.s0 + n] : [d.s0 + n, d.s0];
  }

  if (!data) return <div className="page muted">Loading…</div>;

  const place = new Map<string, { row: number; s: number; e: number }>();
  rows.forEach((r, idx) => {
    const live = drag && drag.id === r.item.id && drag.touched ? shifted(drag) : null;
    const span = live ?? planned(r.item) ?? r.rollup ?? actual(r.item, today);
    if (span) place.set(r.item.id, { row: idx, s: span[0], e: span[1] });
  });
  const dated = rows.filter((r) => planned(r.item)).length;
  const critical = new Set(showCritical ? data.critical : []);
  const base = data.baseline;
  const owner = project.role === "owner" || !project.role;
  const current = baselines.find((b) => b.id === baselineId);
  const finishShift = base?.finish_then && base.finish_now ? dayOf(base.finish_now) - dayOf(base.finish_then) : 0;

  return (
    <div className="timeline">
      <div className="timeline-head">
        <div className="segmented small" role="group" aria-label="Zoom">
          {ZOOMS.map(([id, name]) => (
            <button
              key={id}
              className={zoom === id ? "active" : ""}
              onClick={() => {
                setZoom(id);
                localStorage.setItem("amy.tasks.timelineZoom", id);
              }}
            >
              {name}
            </button>
          ))}
        </div>
        <button
          className="link small"
          onClick={() => {
            const el = scroller.current;
            if (el) el.scrollTo({ left: Math.max(0, x(today) - (el.clientWidth - LABEL) / 3), behavior: "smooth" });
          }}
        >
          Today
        </button>
        <label className="toggle small">
          <input type="checkbox" checked={hideDone} onChange={(e) => setHideDone(e.target.checked)} /> Hide done
        </label>
        {data.critical.length > 0 && (
          <label className="toggle small" title="The chain of blocking tasks that decides when the project (or a milestone) finishes">
            <input
              type="checkbox"
              checked={showCritical}
              onChange={(e) => {
                setShowCritical(e.target.checked);
                localStorage.setItem("amy.tasks.critical", e.target.checked ? "on" : "off");
              }}
            />{" "}
            Critical path
          </label>
        )}
        <span className="tl-baseline-pick small">
          <label>
            <span className="muted">Baseline </span>
            <select value={baselineId} onChange={(e) => pickBaseline(e.target.value)} aria-label="Compare with a baseline">
              <option value="">None</option>
              {baselines.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name} ({formatDate(b.created_at, currentPrefs(), { day: "numeric", month: "short" })})
                </option>
              ))}
            </select>
          </label>
          {current && owner && (
            <button className="link small" onClick={() => void dropBaseline(current)} aria-label={`Delete the baseline ${current.name}`} title="Delete this baseline">
              <Icon name="trash" size={12} />
            </button>
          )}
          {canEdit &&
            (naming === null ? (
              <button className="link small" onClick={() => setNaming("")} title="Keep every task's dates as they are now, to see later what slipped">
                Save baseline
              </button>
            ) : (
              <form
                className="tl-baseline-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  void saveBaseline(naming);
                }}
              >
                <input autoFocus value={naming} maxLength={80} placeholder="Name (optional)" aria-label="Baseline name" onChange={(e) => setNaming(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setNaming(null)} />
                <button type="submit" className="small">Save</button>
                <button type="button" className="link small" onClick={() => setNaming(null)}>Cancel</button>
              </form>
            ))}
        </span>
        <ul className="tl-key muted small" aria-label="Key">
          <li><i className="tl-key-plan" /> Planned (start → due)</li>
          <li><i className="tl-key-actual" /> Worked on (from history)</li>
          <li><i className="tl-key-ms" /> Milestone</li>
          <li><i className="tl-key-link" /> Blocks</li>
          {critical.size > 0 && <li><i className="tl-key-critical" /> Critical path</li>}
          {base && <li><i className="tl-key-base" /> Baseline</li>}
        </ul>
        <span className="muted small tl-hint">
          {dated} of {rows.length} scheduled
          {canEdit ? " · drag a bar to move it (on a phone, hold it first), its ends to change dates, or across an empty row to schedule" : ""}
        </span>
      </div>
      {base && (
        <div className="tl-slip card">
          <p>
            <strong>Since “{base.name}”</strong>
            <span className="muted"> · {formatDate(base.created_at, currentPrefs(), { day: "numeric", month: "short", year: "numeric" })}</span>
            {" · "}
            {base.finish_then && base.finish_now ? (
              <>
                last date {short(base.finish_then)} → {short(base.finish_now)}{" "}
                <span className={finishShift > 0 ? "late" : finishShift < 0 ? "early" : "muted"}>
                  {finishShift > 0 ? `${finishShift} days later` : finishShift < 0 ? `${-finishShift} days sooner` : "on track"}
                </span>
              </>
            ) : (
              "no dates to compare"
            )}
            {" · "}
            {base.slipped.length} slipped, {base.early.length} earlier, {base.added.length} new
            {(base.slipped.length > 0 || base.early.length > 0 || base.added.length > 0) && (
              <>
                {" "}
                <button className="link small" aria-expanded={slipOpen} onClick={() => setSlipOpen((v) => !v)}>
                  {slipOpen ? "Hide" : "Show"}
                </button>
              </>
            )}
          </p>
          {slipOpen && (
            <table className="tl-slip-table small">
              <thead>
                <tr>
                  <th>Task</th>
                  <th>Was</th>
                  <th>Now</th>
                  <th>Moved</th>
                </tr>
              </thead>
              <tbody>
                {[...base.slipped, ...base.early].map((c) => (
                  <tr key={c.id}>
                    <td>
                      <button className="link" onClick={() => openTask(c.key)}>
                        <span className="task-key">{c.key}</span> {c.title}
                      </button>
                    </td>
                    <td>{c.was[0] && c.was[0] !== c.was[1] ? `${short(c.was[0])} → ` : ""}{short(c.was[1] ?? c.was[0])}</td>
                    <td>{c.now[0] && c.now[0] !== c.now[1] ? `${short(c.now[0])} → ` : ""}{short(c.now[1] ?? c.now[0])}</td>
                    <td className={c.days > 0 ? "late" : "early"}>{c.days > 0 ? `+${c.days}` : c.days} days</td>
                  </tr>
                ))}
                {base.added.map((a) => (
                  <tr key={a.id}>
                    <td>
                      <button className="link" onClick={() => openTask(a.key)}>
                        <span className="task-key">{a.key}</span> {a.title}
                      </button>
                    </td>
                    <td className="muted">not dated then</td>
                    <td colSpan={2} className="muted">new</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
      {pushOffer && <PushOffer api={api} taskKey={pushOffer.key} moves={pushOffer.moves} onChanged={() => void load()} onError={onError} onClose={() => setPushOffer(null)} />}
      {rows.length === 0 ? (
        <p className="muted empty">Nothing to show. Add tasks, or ask Amy to plan the project with start and due dates.</p>
      ) : (
        <div className="tl-scroll" ref={scroller}>
          <div className="tl-canvas" style={{ width: LABEL + width }}>
            <div className="tl-header" style={{ width: LABEL + width }}>
              <div className="tl-corner" style={{ width: LABEL }}>Task</div>
              <div className="tl-scale" style={{ width }}>
                {ticks.months.map((m) => (
                  <span key={m.x} className="tl-month" style={{ left: m.x }}>
                    {m.label}
                  </span>
                ))}
                {ticks.minor.map((m) => (
                  <span key={m.x} className={`tl-minor${m.weekend ? " weekend" : ""}`} style={{ left: m.x, width: zoom === "week" ? ppd : undefined }}>
                    {m.label}
                  </span>
                ))}
              </div>
            </div>
            <div className="tl-body" style={{ height: rows.length * ROW }}>
              <div className="tl-grid" style={{ left: LABEL, width }} aria-hidden>
                {zoom === "week" &&
                  ticks.minor.filter((m) => m.weekend).map((m) => <span key={m.x} className="tl-weekend" style={{ left: m.x, width: ppd }} />)}
                {ticks.minor.map((m) => (
                  <span key={`m${m.x}`} className="tl-line" style={{ left: m.x }} />
                ))}
                {ticks.months.map((m) => (
                  <span key={`M${m.x}`} className="tl-line major" style={{ left: m.x }} />
                ))}
                <span className="tl-today" style={{ left: x(today) + ppd / 2 }} title={`Today, ${nice(today, { day: "numeric", month: "short" })}`} />
              </div>
              <svg className="tl-links" style={{ left: LABEL }} width={width} height={rows.length * ROW} aria-hidden>
                <defs>
                  <marker id="tl-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
                    <path d="M0 0L8 4L0 8z" />
                  </marker>
                </defs>
                {data.links.map((l) => {
                  const a = place.get(l.from), b = place.get(l.to);
                  if (!a || !b) return null;
                  const x1 = x(a.e + 1), y1 = a.row * ROW + ROW / 2;
                  const x2 = x(b.s), y2 = b.row * ROW + ROW / 2;
                  const late = b.s <= a.e;
                  const mid = y1 + (y2 > y1 ? ROW / 2 : -ROW / 2);
                  const d = x2 - x1 >= 12 ? `M${x1} ${y1}H${x1 + 6}V${y2}H${x2 - 1}` : `M${x1} ${y1}H${x1 + 6}V${mid}H${x2 - 8}V${y2}H${x2 - 1}`;
                  const crit = critical.has(l.from) && critical.has(l.to);
                  return <path key={`${l.from}-${l.to}`} d={d} className={`${late ? "late" : ""}${crit ? " critical" : ""}`} markerEnd="url(#tl-arrow)" />;
                })}
              </svg>
              {rows.map((r, idx) => {
                const i = r.item;
                const p = place.get(i.id);
                const plan = planned(i);
                const act = actual(i, today);
                const late = i.category !== "done" && !!i.due && dayOf(i.due) < today;
                const moving = drag?.id === i.id && drag.touched;
                const was = base ? baseSpan(i, base.dates[i.id]) : null;
                const crit = critical.has(i.id) ? " critical" : "";
                return (
                  <div key={i.id} className={`tl-row cat-${i.category}`} style={{ top: idx * ROW }}>
                    <div className="tl-label" style={{ width: LABEL, paddingLeft: 8 + r.depth * 16 }}>
                      {r.hasKids ? (
                        <button
                          className="link tl-fold"
                          aria-label={closed.has(i.id) ? `Show what's under ${i.key}` : `Hide what's under ${i.key}`}
                          aria-expanded={!closed.has(i.id)}
                          onClick={() =>
                            setClosed((s) => {
                              const n = new Set(s);
                              if (n.has(i.id)) n.delete(i.id);
                              else n.add(i.id);
                              return n;
                            })
                          }
                        >
                          <Icon name={closed.has(i.id) ? "chevronRight" : "chevronDown"} size={12} />
                        </button>
                      ) : (
                        <span className="tl-fold" />
                      )}
                      <button className="tl-open" onClick={() => openTask(i.key)} title={`${i.key} ${i.title}`}>
                        <span className="task-key">{i.key}</span>
                        <span className={`tl-title${i.type === "epic" ? " epic" : ""}`}>{i.title}</span>
                      </button>
                      {!plan && canEdit && i.type !== "epic" && (
                        <button className="link small tl-schedule" onClick={() => void schedule(i)} title={`Put ${i.key} on today; then drag it where it belongs`} aria-label={`Schedule ${i.key} for today`}>
                          <Icon name="calendar" size={12} />
                          <span className="tl-schedule-text">Schedule</span>
                        </button>
                      )}
                    </div>
                    <div
                      className={`tl-lane${!plan && canEdit && i.type !== "epic" ? " schedulable" : ""}`}
                      style={{ width }}
                      onPointerDown={(e) => !plan && i.type !== "epic" && begin(e, i, "new", null)}
                    >
                      {was &&
                        (i.type === "milestone" ? (
                          <span className="tl-base-ms" style={{ left: x(was[0]) + ppd / 2 }} title={`Baseline: ${isoOf(was[0])}`} />
                        ) : (
                          <span className="tl-base" style={{ left: x(was[0]), width: (was[1] - was[0] + 1) * ppd }} title={`Baseline: ${isoOf(was[0])} → ${isoOf(was[1])}`} />
                        ))}
                      {r.rollup && !plan && <span className="tl-rollup" style={{ left: x(r.rollup[0]), width: (r.rollup[1] - r.rollup[0] + 1) * ppd }} />}
                      {act && i.type !== "milestone" && (
                        <span
                          className={`tl-actual cat-${i.category}`}
                          style={{ left: x(act[0]), width: Math.max(ppd, (act[1] - act[0] + 1) * ppd) }}
                          title={`Worked on ${nice(act[0], { day: "numeric", month: "short" })} – ${i.done_at ? nice(act[1], { day: "numeric", month: "short" }) : "now"}`}
                        />
                      )}
                      {p && (plan || (moving && drag?.mode === "new")) && i.type === "milestone" ? (
                        <span
                          className={`tl-milestone cat-${i.category}${late ? " late" : ""}${crit}`}
                          style={{ left: x(p.s) + ppd / 2 }}
                          role="button"
                          tabIndex={0}
                          title={`${i.key} ${i.title} · ${isoOf(p.s)}`}
                          onKeyDown={(e) => e.key === "Enter" && openTask(i.key)}
                          onPointerDown={(e) => begin(e, i, "move", plan)}
                          onClick={() => !dragged.current && openTask(i.key)}
                        />
                      ) : p && (plan || (moving && drag?.mode === "new")) ? (
                        <span
                          className={`tl-bar cat-${i.category}${late ? " late" : ""}${i.blocked && i.category !== "done" ? " blocked" : ""}${moving ? " moving" : ""}${crit}`}
                          style={{ left: x(p.s), width: (p.e - p.s + 1) * ppd }}
                          role="button"
                          tabIndex={0}
                          title={`${i.key} ${i.title} · ${i.start ? `${i.start} → ` : ""}${i.due ?? "no due date"}${crit ? " · on the critical path" : ""}${was ? ` · baseline ${isoOf(was[0])} → ${isoOf(was[1])}` : ""}`}
                          onKeyDown={(e) => e.key === "Enter" && openTask(i.key)}
                          onPointerDown={(e) => begin(e, i, "move", plan)}
                          onClick={() => !dragged.current && openTask(i.key)}
                        >
                          {canEdit && <i className="tl-grip start" onPointerDown={(e) => begin(e, i, "start", plan)} />}
                          <span className="tl-bar-text">{(p.e - p.s + 1) * ppd > 60 ? i.title : ""}</span>
                          {canEdit && <i className="tl-grip end" onPointerDown={(e) => begin(e, i, "end", plan)} />}
                        </span>
                      ) : null}
                      {moving && p && (
                        <span className="tl-drag-tip" style={{ left: x(p.s) }}>
                          {i.type === "milestone" || p.s === p.e ? isoOf(p.e) : `${isoOf(p.s)} → ${isoOf(p.e)}`}
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
