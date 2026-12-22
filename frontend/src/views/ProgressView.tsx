import { useEffect, useState } from "react";
import type { Api, Progress } from "../api";
import { Icon } from "@amy-workspaice/suite/icons";

/** Your progress (AMY-112): what you finished, per day and week, by project and label. Private and off until you turn it on. */
export function ProgressView({ api, onError, openProject }: { api: Api; onError: (e: unknown) => void; openProject: (key: string) => void }) {
  const [data, setData] = useState<Progress | null>(null);
  const [days, setDays] = useState(30);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.progress(days).then(setData).catch(onError);
  }, [api, days, onError]);

  async function turn(on: boolean) {
    setBusy(true);
    try {
      await api.setProgress(on);
      setData(await api.progress(days));
    } catch (e) {
      onError(e);
    }
    setBusy(false);
  }

  if (!data)
    return (
      <div className="page">
        <p className="muted">Loading…</p>
      </div>
    );
  if (!data.enabled)
    return (
      <div className="page progress-page">
        <h1>Progress</h1>
        <section className="card progress-off">
          <Icon name="chart" size={28} />
          <h2>See what you get done</h2>
          <p>Tasks you finished per day and week, by project and label, with streaks and trends.</p>
          <p className="muted small">Only you see your stats. They count tasks you finished, and tasks assigned to you when they were done. Turn them off any time.</p>
          <button disabled={busy} onClick={() => void turn(true)}>
            Turn on progress stats
          </button>
        </section>
      </div>
    );

  const t = data.totals;
  const diff = t.this_week - t.last_week;
  return (
    <div className="page progress-page">
      <div className="progress-head">
        <h1>Progress</h1>
        <select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Period">
          <option value={7}>Last 7 days</option>
          <option value={30}>Last 30 days</option>
          <option value={90}>Last 90 days</option>
        </select>
        <span className="spacer" />
        <span className="muted small">Only you see this.</span>
        <button className="link small" disabled={busy} onClick={() => void turn(false)}>
          Turn off
        </button>
      </div>

      <div className="stat-tiles">
        <Tile label="Today" value={t.today} />
        <Tile label="This week" value={t.this_week} note={t.last_week || t.this_week ? `${diff >= 0 ? "+" : "−"}${Math.abs(diff)} vs last week` : undefined} />
        <Tile label={`Per day, last ${days} days`} value={t.per_day} />
        <Tile label="Streak" value={data.streak.current} unit={data.streak.current === 1 ? "day" : "days"} note={`Best ${data.streak.best}`} />
      </div>

      <section className="card">
        <h2>Finished per day</h2>
        <Bars
          points={data.days.map((d) => ({ id: d.date, value: d.count, label: dayLabel(d.date), tip: `${longDay(d.date)}: ${d.count} finished` }))}
          every={days <= 7 ? 1 : days <= 30 ? 7 : 14}
        />
        <DataTable rows={data.days.map((d) => [longDay(d.date), d.count])} head={["Day", "Finished"]} />
      </section>

      <section className="card">
        <h2>Finished per week</h2>
        <Bars points={data.weeks.map((w) => ({ id: w.start, value: w.count, label: dayLabel(w.start), tip: `Week of ${longDay(w.start)}: ${w.count} finished` }))} every={2} />
        <DataTable rows={data.weeks.map((w) => [`Week of ${longDay(w.start)}`, w.count])} head={["Week", "Finished"]} />
      </section>

      <div className="progress-split">
        <section className="card">
          <h2>By project</h2>
          {data.by_project.length === 0 ? (
            <p className="muted small">Nothing finished in this period yet.</p>
          ) : (
            <Ranked items={data.by_project.map((p) => ({ id: p.key, name: p.name, value: p.count, onClick: () => openProject(p.key) }))} />
          )}
        </section>
        <section className="card">
          <h2>By label</h2>
          {data.by_label.length === 0 ? (
            <p className="muted small">No labelled tasks finished in this period.</p>
          ) : (
            <Ranked items={data.by_label.map((l) => ({ id: l.label, name: `#${l.label}`, value: l.count }))} />
          )}
        </section>
      </div>
    </div>
  );
}

export function Tile({ label, value, unit, note }: { label: string; value: number; unit?: string; note?: string }) {
  return (
    <div className="stat-tile">
      <span className="muted small">{label}</span>
      <strong>
        {value}
        {unit && <span className="small"> {unit}</span>}
      </strong>
      {note && <span className="muted small">{note}</span>}
    </div>
  );
}

type Point = { id: string; value: number; label: string; tip: string };

/** One series of thin bars on a shared baseline, with a tooltip per bar and a label every few bars. */
export function Bars({ points, every }: { points: Point[]; every: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...points.map((p) => p.value));
  const top = niceTop(max);
  const w = 100 / points.length;
  return (
    <div className="bars" role="img" aria-label={`Bar chart, highest ${max}`} onPointerLeave={() => setHover(null)}>
      <div className="bars-axis muted small">
        <span>{top}</span>
        <span>0</span>
      </div>
      <div className="bars-plot">
        <div className="bars-grid" />
        {points.map((p, i) => (
          <div
            key={p.id}
            className={`bar-slot ${hover === i ? "on" : ""}`}
            style={{ left: `${i * w}%`, width: `${w}%` }}
            onPointerEnter={() => setHover(i)}
            onFocus={() => setHover(i)}
            tabIndex={0}
            aria-label={p.tip}
          >
            {p.value > 0 && <span className="bar" style={{ height: `${(p.value / top) * 100}%` }} />}
          </div>
        ))}
        {hover !== null && (
          <div className="bars-tip" style={{ left: `${Math.min(Math.max((hover + 0.5) * w, 8), 92)}%` }}>
            {points[hover].tip}
          </div>
        )}
      </div>
      <div className="bars-labels muted small">
        {points.map((p, i) => (
          <span key={p.id} style={{ left: `${(i + 0.5) * w}%` }}>
            {(points.length - 1 - i) % every === 0 ? p.label : ""}
          </span>
        ))}
      </div>
    </div>
  );
}

export function Ranked({ items }: { items: { id: string; name: string; value: number; onClick?: () => void }[] }) {
  const max = Math.max(1, ...items.map((i) => i.value));
  return (
    <ul className="ranked">
      {items.map((i) => (
        <li key={i.id}>
          {i.onClick ? (
            <button className="link ranked-name" onClick={i.onClick}>
              {i.name}
            </button>
          ) : (
            <span className="ranked-name">{i.name}</span>
          )}
          <span className="ranked-bar">
            <span style={{ width: `${(i.value / max) * 100}%` }} />
          </span>
          <span className="ranked-value">{i.value}</span>
        </li>
      ))}
    </ul>
  );
}

export function DataTable({ head, rows }: { head: [string, string]; rows: (string | number)[][] }) {
  return (
    <details className="data-table">
      <summary className="link small">Show as a table</summary>
      <table>
        <thead>
          <tr>
            <th>{head[0]}</th>
            <th>{head[1]}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={String(r[0])}>
              <td>{r[0]}</td>
              <td>{r[1]}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

function niceTop(max: number) {
  if (max <= 5) return max;
  const step = max <= 20 ? 5 : max <= 50 ? 10 : 25;
  return Math.ceil(max / step) * step;
}

const asDate = (iso: string) => new Date(`${iso}T12:00:00`);
const dayLabel = (iso: string) => asDate(iso).toLocaleDateString([], { month: "short", day: "numeric" });
const longDay = (iso: string) => asDate(iso).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
