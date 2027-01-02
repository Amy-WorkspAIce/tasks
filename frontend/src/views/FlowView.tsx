import { useEffect, useMemo, useState } from "react";
import { person, type Api, type Flow, type FlowSummary, type KeepingUp, type Project, type Status, type Task } from "../api";
import { Ranked, Tile } from "./ProgressView";

const SLOTS = 8;
const W = 720;
const H = 240;
const PAD = { top: 10, right: 12, bottom: 26, left: 36 };

const asDate = (iso: string) => new Date(`${iso}T12:00:00`);
const dayLabel = (iso: string) => asDate(iso).toLocaleDateString([], { month: "short", day: "numeric" });
const longDay = (iso: string) => asDate(iso).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
const days = (n: number) => `${n} ${n === 1 ? "day" : "days"}`;

/** A project's flow (AMY-169): how long work takes once started (cycle time) and from asking
 * to done (lead time), where tasks spend their time, how much finishes each week, and a
 * cumulative flow chart. Built from each task's status history. */
export function FlowView({ api, project, tasks, onError }: { api: Api; project: Project; tasks: Task[]; onError: (e: unknown) => void }) {
  const [window_, setWindow] = useState(90);
  const [type, setType] = useState("");
  const [epic, setEpic] = useState("");
  const [who, setWho] = useState("");
  const [data, setData] = useState<Flow | null>(null);
  const epics = useMemo(() => tasks.filter((t) => t.type === "epic").sort((a, b) => a.key.localeCompare(b.key, undefined, { numeric: true })), [tasks]);
  const people = useMemo(() => [...new Set(tasks.map((t) => t.assignee).filter(Boolean))].sort(), [tasks]);

  useEffect(() => {
    let live = true;
    api.flow(project.key, window_, type, "", epic, who).then((f) => live && setData(f), onError);
    return () => {
      live = false;
    };
  }, [api, project.key, window_, type, epic, who, onError]);

  if (!data) return <div className="page muted">Loading…</div>;
  const k = data.keeping_up;
  return (
    <div className="page progress-page flow-page">
      <div className="progress-head">
        <h2>Flow</h2>
        <select value={window_} onChange={(e) => setWindow(Number(e.target.value))} aria-label="Period">
          <option value={30}>Last 30 days</option>
          <option value={90}>Last 90 days</option>
          <option value={180}>Last 6 months</option>
          <option value={365}>Last year</option>
        </select>
        <select value={type} onChange={(e) => setType(e.target.value)} aria-label="Type">
          <option value="">All types</option>
          <option value="task">Tasks</option>
          <option value="bug">Bugs</option>
          <option value="story">Stories</option>
        </select>
        {epics.length > 0 && (
          <select value={epic} onChange={(e) => setEpic(e.target.value)} aria-label="Epic">
            <option value="">All epics</option>
            {epics.map((e) => (
              <option key={e.key} value={e.key}>
                {e.key} {e.title}
              </option>
            ))}
          </select>
        )}
        <select value={who} onChange={(e) => setWho(e.target.value)} aria-label="Assignee">
          <option value="">Everyone</option>
          <option value="nobody">Unassigned</option>
          {people.map((p) => (
            <option key={p} value={p}>
              {person(p)}
            </option>
          ))}
        </select>
        <span className="spacer" />
        <span className="muted small">From each task's status history, finished since {longDay(data.since)}.</span>
      </div>

      <section className="card keeping-up">
        <h2>Opened vs closed</h2>
        <p className="keeping-head">{keepingUpLine(k)}</p>
        <div className="stat-tiles">
          <Tile label="Opened" value={k.opened} note="Made, or reopened from done" />
          <Tile label="Closed" value={k.closed} note="Moved to done" />
          <Tile label="Close rate" value={k.close_rate === null ? 0 : Math.round(k.close_rate * 100)} unit="%" note={k.close_rate === null ? "Nothing opened yet" : "closed for every 100 opened"} />
          <Tile label="Open now" value={k.open_now} note={k.net === 0 ? "Same as at the start" : k.net > 0 ? `${k.net} fewer than at the start` : `${-k.net} more than at the start`} />
        </div>
        <OpenedClosed k={k} />
      </section>

      <div className="stat-tiles">
        <Tile label="Finished" value={data.finished} note={`${data.in_progress} in progress now`} />
        <Time label="Cycle time (started → done)" s={data.cycle} />
        <Time label="Lead time (created → done)" s={data.lead} />
      </div>

      {data.by_type.length > 0 && (
        <section className="card">
          <h2>Cycle time by type</h2>
          <table className="flow-table">
            <thead>
              <tr>
                <th>Type</th>
                <th>Finished</th>
                <th>Median</th>
                <th>85% within</th>
                <th>Average</th>
              </tr>
            </thead>
            <tbody>
              {data.by_type.map((t) => (
                <tr key={t.type}>
                  <td>{t.type[0].toUpperCase() + t.type.slice(1)}</td>
                  <td>{t.count}</td>
                  <td>{days(t.median)}</td>
                  <td>{days(t.p85)}</td>
                  <td>{days(t.avg)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      <section className="card">
          <h2>Where the time goes</h2>
          <p className="muted small">Average days finished tasks spent in each status, and its share of all their time.</p>
          {data.in_status.length === 0 ? (
            <p className="muted small">Nothing finished in this period yet.</p>
          ) : (
            <Ranked items={data.in_status.map((s) => ({ id: s.status, name: `${s.name} · ${Math.round(s.share * 100)}%`, value: s.avg_days }))} />
          )}
      </section>

      <section className="card">
        <h2>Cumulative flow</h2>
        <p className="muted small">How many tasks sat in each status at the end of each day. A band that keeps widening is where work piles up.</p>
        <Cfd flow={data} statuses={project.statuses} />
      </section>
    </div>
  );
}

/** The Insights headline, said the same way as Amy's flow_stats tool (AMY-280). */
export function keepingUpLine(k: KeepingUp): string {
  const weeks = k.weeks.length;
  const span = `over the last ${weeks} week${weeks === 1 ? "" : "s"}`;
  if (!k.opened && !k.closed) return `Nothing opened or closed ${span}.`;
  if (k.net > 0) return `Keeping up: you closed ${k.net} more than you opened ${span}.`;
  if (k.net < 0) return `Falling behind: open work grew by ${-k.net} ${span}.`;
  return `Even: as many closed as opened ${span}.`;
}

/** Opened and closed per week as two lines on one axis, named at their ends; where Closed sits
 * above Opened, open work is shrinking. A crosshair shows the week's numbers and the net. */
function OpenedClosed({ k }: { k: KeepingUp }) {
  const [hover, setHover] = useState<number | null>(null);
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(W);
  useEffect(() => {
    if (!box) return;
    const watch = new ResizeObserver(([e]) => setWidth(Math.max(300, Math.round(e.contentRect.width))));
    watch.observe(box);
    return () => watch.disconnect();
  }, [box]);
  const rows = k.weeks;
  const n = rows.length;
  if (!n) return null;
  const right = 70;
  const VW = width;
  const top = niceTop(Math.max(1, ...rows.flatMap((r) => [r.opened, r.closed])));
  const x = (i: number) => PAD.left + (n > 1 ? i / (n - 1) : 0.5) * (VW - PAD.left - right);
  const y = (v: number) => PAD.top + (1 - v / top) * (H - PAD.top - PAD.bottom);
  const path = (key: "opened" | "closed") => rows.map((r, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(r[key]).toFixed(1)}`).join("");
  const label = Math.max(1, Math.ceil(n / (VW < 520 ? 3 : 6)));
  const last = rows[n - 1];
  const apart = Math.abs(y(last.opened) - y(last.closed)) >= 14;
  const endY = (key: "opened" | "closed") => {
    const v = y(last[key]);
    if (apart) return v;
    return key === (last.opened >= last.closed ? "opened" : "closed") ? v - 8 : v + 8;
  };
  const h = hover !== null ? rows[hover] : null;
  return (
    <figure className="kup">
      <ul className="cfd-legend small" aria-hidden="true">
        <li>
          <i className="kup-key s1" /> Opened
        </li>
        <li>
          <i className="kup-key s2" /> Closed
        </li>
      </ul>
      <div className="cfd-plot" ref={setBox}>
        <svg
          viewBox={`0 0 ${VW} ${H}`}
          role="img"
          aria-label={`Opened and closed per week over ${n} weeks: ${k.opened} opened, ${k.closed} closed`}
          onMouseLeave={() => setHover(null)}
          onMouseMove={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            const px = ((e.clientX - rect.left) / rect.width) * VW;
            const i = n > 1 ? Math.round(((px - PAD.left) / (VW - PAD.left - right)) * (n - 1)) : 0;
            setHover(Math.max(0, Math.min(n - 1, i)));
          }}
        >
          {niceTicks(top).map((t) => (
            <g key={t}>
              <line className="burn-grid" x1={PAD.left} x2={VW - right} y1={y(t)} y2={y(t)} />
              <text className="burn-axis" x={PAD.left - 6} y={y(t)} dy="0.32em" textAnchor="end">
                {t}
              </text>
            </g>
          ))}
          {rows.map((r, i) =>
            (i % label === 0 && n - 1 - i >= Math.ceil(label / 2)) || i === n - 1 ? (
              <text key={r.week} className="burn-axis" x={x(i)} y={H - 8} textAnchor={n === 1 ? "middle" : i === 0 ? "start" : i === n - 1 ? "end" : "middle"}>
                {dayLabel(r.week)}
              </text>
            ) : null,
          )}
          {hover !== null && <line className="burn-cross" x1={x(hover)} x2={x(hover)} y1={PAD.top} y2={H - PAD.bottom} />}
          <path className="kup-line s1" d={path("opened")} />
          <path className="kup-line s2" d={path("closed")} />
          {n === 1 && (
            <>
              <circle className="kup-dot s1" cx={x(0)} cy={y(last.opened)} r={4} />
              <circle className="kup-dot s2" cx={x(0)} cy={y(last.closed)} r={4} />
            </>
          )}
          {hover !== null && h && (
            <>
              <circle className="kup-dot s1" cx={x(hover)} cy={y(h.opened)} r={4} />
              <circle className="kup-dot s2" cx={x(hover)} cy={y(h.closed)} r={4} />
            </>
          )}
          <text className="kup-end" x={x(n - 1) + 8} y={endY("opened")} dy="0.32em">
            Opened {last.opened}
          </text>
          <text className="kup-end" x={x(n - 1) + 8} y={endY("closed")} dy="0.32em">
            Closed {last.closed}
          </text>
        </svg>
        {h && hover !== null && (
          <div className="cfd-tip" style={{ left: `${Math.min(Math.max((x(hover) / VW) * 100, 22), 78)}%` }}>
            <strong>Week of {longDay(h.week)}</strong>
            <span>
              <i className="kup-key s1" /> Opened <b>{h.opened}</b>
            </span>
            <span>
              <i className="kup-key s2" /> Closed <b>{h.closed}</b>
            </span>
            <span className="muted">{h.net === 0 ? "Even" : h.net > 0 ? `Open work shrank by ${h.net}` : `Open work grew by ${-h.net}`}</span>
          </div>
        )}
      </div>
      <p className="muted small">A task reopened from done counts as opened again, and closing it again counts again, so the difference is how much open work grew or shrank.</p>
      <details className="data-table">
        <summary className="link small">Show as a table</summary>
        <table>
          <thead>
            <tr>
              <th>Week</th>
              <th>Opened</th>
              <th>Closed</th>
              <th>Net</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.week}>
                <td>Week of {longDay(r.week)}</td>
                <td>{r.opened}</td>
                <td>{r.closed}</td>
                <td>{r.net > 0 ? `+${r.net}` : r.net}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}

function Time({ label, s }: { label: string; s: FlowSummary | null }) {
  if (!s) return <Tile label={label} value={0} unit="days" note="Nothing finished yet" />;
  return <Tile label={label} value={s.median} unit={s.median === 1 ? "day median" : "days median"} note={`85% within ${days(s.p85)} · average ${days(s.avg)}`} />;
}

type Band = { id: string; name: string; slot: number };

/** Stacked areas, one per status in board order with Done at the bottom; each status keeps
 * its colour (its place on the board), whatever is shown. Past eight statuses, the extra
 * ones fold into "Other". A crosshair shows the day's counts; the same numbers are a table. */
function Cfd({ flow, statuses }: { flow: Flow; statuses: Status[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const bands = useMemo<Band[]>(() => {
    const list: Band[] = statuses.slice(0, SLOTS - (statuses.length > SLOTS ? 1 : 0)).map((s, i) => ({ id: s.id, name: s.name, slot: i + 1 }));
    if (statuses.length > SLOTS) list.push({ id: "__other", name: "Other", slot: SLOTS });
    return list;
  }, [statuses]);
  const rows = useMemo(
    () =>
      flow.cfd.map((d) => {
        const out: Record<string, number> = {};
        for (const b of bands) out[b.id] = 0;
        for (const [sid, n] of Object.entries(d.counts)) {
          const key = bands.some((b) => b.id === sid) ? sid : "__other";
          if (key in out) out[key] += n;
        }
        return { date: d.date, counts: out };
      }),
    [flow.cfd, bands],
  );
  const stack = [...bands].reverse();
  const totals = rows.map((r) => stack.reduce((n, b) => n + r.counts[b.id], 0));
  const max = Math.max(1, ...totals);
  const top = niceTop(max);
  const n = rows.length;
  const x = (i: number) => PAD.left + (n > 1 ? i / (n - 1) : 0) * (W - PAD.left - PAD.right);
  const y = (v: number) => PAD.top + (1 - v / top) * (H - PAD.top - PAD.bottom);
  const areas = stack.map((b, k) => {
    const below = rows.map((r) => stack.slice(0, k).reduce((s, c) => s + r.counts[c.id], 0));
    const above = rows.map((r, i) => below[i] + r.counts[b.id]);
    const upper = above.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
    const lower = below.map((_, i) => `L${x(n - 1 - i).toFixed(1)},${y(below[n - 1 - i]).toFixed(1)}`).join("");
    return { b, d: `${upper}${lower}Z`, empty: above.every((v, i) => v === below[i]) };
  });
  const label = Math.max(1, Math.ceil(n / 6));
  const h = hover !== null ? rows[hover] : null;
  if (!n) return null;
  return (
    <figure className="cfd">
      <ul className="cfd-legend small" aria-hidden="true">
        {bands.map((b) => (
          <li key={b.id}>
            <i className={`cfd-swatch s${b.slot}`} /> {b.name}
          </li>
        ))}
      </ul>
      <div className="cfd-plot">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={`Cumulative flow over ${n} days; ${bands.map((b) => `${b.name} ${rows[n - 1].counts[b.id]}`).join(", ")} at the end`}
          onMouseLeave={() => setHover(null)}
          onMouseMove={(e) => {
            const box = e.currentTarget.getBoundingClientRect();
            const px = ((e.clientX - box.left) / box.width) * W;
            const i = Math.round(((px - PAD.left) / (W - PAD.left - PAD.right)) * (n - 1));
            setHover(Math.max(0, Math.min(n - 1, i)));
          }}
        >
          {niceTicks(top).map((t) => (
            <g key={t}>
              <line className="burn-grid" x1={PAD.left} x2={W - PAD.right} y1={y(t)} y2={y(t)} />
              <text className="burn-axis" x={PAD.left - 6} y={y(t)} dy="0.32em" textAnchor="end">
                {t}
              </text>
            </g>
          ))}
          {rows.map((r, i) =>
            i % label === 0 || i === n - 1 ? (
              <text key={r.date} className="burn-axis" x={x(i)} y={H - 8} textAnchor={i === 0 ? "start" : i === n - 1 ? "end" : "middle"}>
                {dayLabel(r.date)}
              </text>
            ) : null,
          )}
          {areas.map((a) => !a.empty && <path key={a.b.id} className={`cfd-area s${a.b.slot}`} d={a.d} />)}
          {hover !== null && <line className="burn-cross" x1={x(hover)} x2={x(hover)} y1={PAD.top} y2={H - PAD.bottom} />}
        </svg>
        {h && hover !== null && (
          <div className="cfd-tip" style={{ left: `${Math.min(Math.max((x(hover) / W) * 100, 12), 88)}%` }}>
            <strong>{longDay(h.date)}</strong>
            {bands.map((b) => (
              <span key={b.id}>
                <i className={`cfd-swatch s${b.slot}`} /> {b.name} <b>{h.counts[b.id]}</b>
              </span>
            ))}
          </div>
        )}
      </div>
      <details className="data-table">
        <summary className="link small">Show as a table</summary>
        <table>
          <thead>
            <tr>
              <th>Day</th>
              {bands.map((b) => (
                <th key={b.id}>{b.name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.date}>
                <td>{longDay(r.date)}</td>
                {bands.map((b) => (
                  <td key={b.id}>{r.counts[b.id]}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}

function niceTop(max: number) {
  if (max <= 5) return max;
  const step = max <= 20 ? 5 : max <= 50 ? 10 : max <= 200 ? 25 : 100;
  return Math.ceil(max / step) * step;
}

function niceTicks(top: number): number[] {
  const step = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500].find((s) => top / s <= 5) ?? Math.ceil(top / 5);
  const out = [];
  for (let v = 0; v <= top + 1e-9; v += step) out.push(v);
  return out;
}
