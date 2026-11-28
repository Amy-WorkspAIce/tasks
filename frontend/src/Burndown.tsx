import { useState } from "react";
import type { SprintReport } from "./api";

const W = 640;
const H = 220;
const PAD = { top: 12, right: 16, bottom: 28, left: 40 };

/**
 * A sprint's burndown: work remaining per day (solid, the series) against the ideal line
 * (dashed, a neutral reference). One axis, a legend, a hover readout, and the same numbers as
 * a table for anyone who can't see the chart.
 */
export function Burndown({ report }: { report: SprintReport }) {
  const [hover, setHover] = useState<number | null>(null);
  const days = report.days;
  if (days.length < 2) return null;
  const max = Math.max(1, report.committed, ...days.map((d) => d.remaining ?? 0), ...days.map((d) => d.ideal));
  const x = (i: number) => PAD.left + (i / (days.length - 1)) * (W - PAD.left - PAD.right);
  const y = (v: number) => PAD.top + (1 - v / max) * (H - PAD.top - PAD.bottom);
  const drawn = days.map((d, i) => ({ ...d, i })).filter((d) => d.remaining !== null);
  const line = drawn.map((d, k) => `${k ? "L" : "M"}${x(d.i).toFixed(1)},${y(d.remaining!).toFixed(1)}`).join("");
  const ideal = `M${x(0)},${y(days[0].ideal)}L${x(days.length - 1)},${y(days[days.length - 1].ideal)}`;
  const ticks = niceTicks(max);
  const labelEvery = Math.ceil(days.length / 7);
  const unit = report.unit === "points" ? "points" : "tasks";
  const h = hover !== null ? days[hover] : null;

  return (
    <figure className="burndown">
      <div className="burn-legend" aria-hidden="true">
        <span>
          <i className="swatch remaining" /> Remaining {unit}
        </span>
        <span>
          <i className="swatch ideal" /> Ideal
        </span>
        {h && (
          <span className="burn-readout">
            {fmtDay(h.date)}: {h.remaining === null ? "—" : `${h.remaining} left`} · ideal {h.ideal}
          </span>
        )}
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`Burndown of ${report.sprint.name}: ${report.committed} ${unit} committed, ${drawn.length ? drawn[drawn.length - 1].remaining : report.committed} remaining`}
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          const px = ((e.clientX - box.left) / box.width) * W;
          const i = Math.round(((px - PAD.left) / (W - PAD.left - PAD.right)) * (days.length - 1));
          setHover(Math.max(0, Math.min(days.length - 1, i)));
        }}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line className="burn-grid" x1={PAD.left} x2={W - PAD.right} y1={y(t)} y2={y(t)} />
            <text className="burn-axis" x={PAD.left - 6} y={y(t)} dy="0.32em" textAnchor="end">
              {t}
            </text>
          </g>
        ))}
        {days.map((d, i) =>
          i % labelEvery === 0 || i === days.length - 1 ? (
            <text key={d.date} className="burn-axis" x={x(i)} y={H - 8} textAnchor="middle">
              {fmtDay(d.date)}
            </text>
          ) : null,
        )}
        <path className="burn-ideal" d={ideal} />
        <path className="burn-line" d={line} />
        {drawn.map((d) => (
          <circle key={d.date} className="burn-dot" cx={x(d.i)} cy={y(d.remaining!)} r={hover === d.i ? 5 : 3.5} />
        ))}
        {hover !== null && <line className="burn-cross" x1={x(hover)} x2={x(hover)} y1={PAD.top} y2={H - PAD.bottom} />}
      </svg>
      <details className="burn-table">
        <summary className="muted small">Show as a table</summary>
        <table>
          <thead>
            <tr>
              <th>Day</th>
              <th>Remaining</th>
              <th>Ideal</th>
            </tr>
          </thead>
          <tbody>
            {days.map((d) => (
              <tr key={d.date}>
                <td>{d.date}</td>
                <td>{d.remaining ?? "—"}</td>
                <td>{d.ideal}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}

function fmtDay(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function niceTicks(max: number): number[] {
  const step = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500].find((s) => max / s <= 5) ?? Math.ceil(max / 5);
  const out = [];
  for (let v = 0; v <= max + 1e-9; v += step) out.push(v);
  return out;
}
