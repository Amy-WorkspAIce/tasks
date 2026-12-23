import { useCallback, useEffect, useState } from "react";
import { ago, type Api, type PortfolioRow, type Project, type ProjectOverview, type StatusKind } from "../api";
import { Markdown } from "../components";
import { Icon } from "@amy-workspaice/suite/icons";
import { useFeature } from "@amy-workspaice/suite/theme";

const STATUS: Record<StatusKind, string> = { on_track: "On track", at_risk: "At risk", off_track: "Off track" };
const STATUS_ICON: Record<StatusKind, "check" | "bell" | "block"> = { on_track: "check", at_risk: "bell", off_track: "block" };

export function StatusBadge({ status }: { status: StatusKind | null }) {
  if (!status) return <span className="muted small">No status yet</span>;
  return (
    <span className={`status-badge ${status}`}>
      <Icon name={STATUS_ICON[status]} size={12} /> {STATUS[status]}
    </span>
  );
}

function Bar({ done, total, label }: { done: number; total: number; label: string }) {
  const pct = total ? Math.round((done / total) * 100) : 0;
  return (
    <span className="progress-bar" role="img" aria-label={`${label}: ${done} of ${total} done (${pct}%)`} title={`${done} of ${total} done`}>
      <span className="progress-fill" style={{ width: `${pct}%` }} />
    </span>
  );
}

/** A project's home: status, progress by epic, milestones, activity and workload (AMY-110). */
export function OverviewView({ api, project, openTask, onError }: { api: Api; project: Project; openTask: (key: string) => void; onError: (e: unknown) => void }) {
  const aiOn = useFeature("ai");
  const [o, setO] = useState<ProjectOverview | null>(null);
  const [writing, setWriting] = useState<{ status: StatusKind; body: string } | null>(null);
  const [drafting, setDrafting] = useState(false);
  const canEdit = project.role === "owner" || project.role === "editor" || !project.role;

  const load = useCallback(() => {
    api.overview(project.key).then(setO).catch(onError);
  }, [api, project.key, onError]);
  useEffect(load, [load]);

  async function draft() {
    setDrafting(true);
    try {
      setWriting(await api.draftUpdate(project.key));
    } catch (e) {
      onError(e);
    } finally {
      setDrafting(false);
    }
  }

  async function post() {
    if (!writing) return;
    try {
      await api.postUpdate(project.key, writing.status, writing.body);
      setWriting(null);
      load();
    } catch (e) {
      onError(e);
    }
  }

  if (!o) return <p className="muted">Loading…</p>;
  const c = o.counts;
  const maxWeek = Math.max(1, ...o.workload.people.flatMap((p) => [p.overdue, ...p.weeks]));

  return (
    <div className="overview">
      <section className="card overview-status">
        <div className="section-head">
          <h2>Status</h2>
          {canEdit && !writing && (
            <span className="head-actions">
              {aiOn && (
                <button className="link small" disabled={drafting} onClick={() => void draft()}>
                  <Icon name="sparkle" size={14} /> {drafting ? "Writing…" : "Draft with Amy"}
                </button>
              )}
              <button className="link small" onClick={() => setWriting({ status: o.status?.status ?? "on_track", body: "" })}>
                <Icon name="edit" size={14} /> Post an update
              </button>
            </span>
          )}
        </div>
        {writing ? (
          <>
            <div className="segmented small" role="group" aria-label="Status">
              {(Object.keys(STATUS) as StatusKind[]).map((s) => (
                <button key={s} className={writing.status === s ? "active" : ""} onClick={() => setWriting({ ...writing, status: s })}>
                  {STATUS[s]}
                </button>
              ))}
            </div>
            <textarea rows={5} value={writing.body} placeholder="What moved, what's at risk, what's next." onChange={(e) => setWriting({ ...writing, body: e.target.value })} />
            <div className="head-actions">
              <button className="primary" onClick={() => void post()}>
                Post
              </button>
              <button className="secondary" onClick={() => setWriting(null)}>
                Cancel
              </button>
            </div>
          </>
        ) : o.status ? (
          <>
            <p>
              <StatusBadge status={o.status.status} /> <span className="muted small">by {o.status.author}, {ago(o.status.created_at)}</span>
            </p>
            {o.status.body && <Markdown text={o.status.body} onTask={openTask} />}
          </>
        ) : (
          <p className="muted">No status yet.</p>
        )}
      </section>

      <section className="card overview-counts">
        <div className="stat-tiles">
          <div className="stat-tile">
            <span className="stat-value">{c.total ? Math.round((c.done / c.total) * 100) : 0}%</span>
            <span className="stat-label">
              done ({c.done} of {c.total})
            </span>
          </div>
          <div className="stat-tile">
            <span className="stat-value">{c.open}</span>
            <span className="stat-label">open</span>
          </div>
          <div className={`stat-tile ${c.overdue ? "late" : ""}`}>
            <span className="stat-value">{c.overdue}</span>
            <span className="stat-label">overdue</span>
          </div>
          <div className="stat-tile">
            <span className="stat-value">{c.blocked}</span>
            <span className="stat-label">blocked</span>
          </div>
          <div className="stat-tile">
            <span className="stat-value">{c.unassigned}</span>
            <span className="stat-label">nobody's</span>
          </div>
        </div>
      </section>

      {o.epics.length > 0 && (
        <section className="card">
          <h2>Epics</h2>
          <ul className="epic-progress">
            {o.epics.map((e) => (
              <li key={e.key} className={e.closed ? "muted" : ""}>
                <button className="link" onClick={() => openTask(e.key)}>
                  <span className="task-key">{e.key}</span> {e.title}
                </button>
                <Bar done={e.done} total={e.total} label={e.title} />
                <span className="small">
                  {e.done}/{e.total}
                  {e.late && <span className="late"> · late</span>}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {o.milestones.length > 0 && (
        <section className="card">
          <h2>Milestones</h2>
          <ul className="milestone-list">
            {o.milestones.map((m) => (
              <li key={m.key} className={m.done ? "muted" : m.late ? "late" : ""}>
                <Icon name={m.done ? "check" : "diamond"} size={12} />{" "}
                <button className="link" onClick={() => openTask(m.key)}>
                  {m.title}
                </button>{" "}
                <span className="small">{m.done ? "done" : m.due ? `due ${m.due}${m.late ? " (late)" : ""}` : "no date"}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="card">
        <h2>Workload</h2>
        <p className="muted small">Open tasks per person by due date, this week and the next three.</p>
        <table className="table workload">
          <thead>
            <tr>
              <th>Who</th>
              <th>Overdue</th>
              {o.workload.weeks.map((w, i) => (
                <th key={w}>{i === 0 ? "This week" : `Week of ${w.slice(5)}`}</th>
              ))}
              <th>Later</th>
              <th>No date</th>
            </tr>
          </thead>
          <tbody>
            {o.workload.people.map((p) => (
              <tr key={p.who || "-"}>
                <td>{p.who || <span className="muted">Nobody</span>}</td>
                <td className={p.overdue ? "late" : ""}>{p.overdue || ""}</td>
                {p.weeks.map((n, i) => (
                  <td key={i}>
                    {n > 0 && (
                      <span className="load-cell">
                        <span className="load-bar" style={{ width: `${Math.round((n / maxWeek) * 100)}%` }} />
                        <span>{n}</span>
                      </span>
                    )}
                  </td>
                ))}
                <td>{p.later || ""}</td>
                <td>{p.undated || ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {o.recent.length > 0 && (
        <section className="card">
          <h2>Recent activity</h2>
          <ul className="request-list">
            {o.recent.map((r, i) => (
              <li key={i}>
                <button className="link" onClick={() => openTask(r.key)}>
                  <span className="task-key">{r.key}</span> {r.title}
                </button>
                <span className="muted small">
                  {r.field === "created" ? `${r.author} created it` : `${r.author} changed ${r.field}${r.new ? ` to ${r.new.length > 40 ? `${r.new.slice(0, 40)}…` : r.new}` : ""}`}, {ago(r.at)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

/** Every project at a glance (AMY-110). */
export function PortfolioView({ api, openProject, onError }: { api: Api; openProject: (key: string) => void; onError: (e: unknown) => void }) {
  const [rows, setRows] = useState<PortfolioRow[] | null>(null);
  useEffect(() => {
    api.portfolio().then(setRows).catch(onError);
  }, [api, onError]);
  return (
    <div className="page portfolio">
      <h1>Portfolio</h1>
      {!rows ? (
        <p className="muted">Loading…</p>
      ) : rows.length === 0 ? (
        <p className="muted">No projects yet.</p>
      ) : (
        <table className="table portfolio-table">
          <thead>
            <tr>
              <th>Project</th>
              <th>Status</th>
              <th>Done</th>
              <th>Overdue</th>
              <th>Blocked</th>
              <th>Next milestone</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <td>
                  <button className="link" onClick={() => openProject(r.key)}>
                    <span className="task-key">{r.key}</span> {r.name}
                  </button>
                </td>
                <td>
                  <StatusBadge status={r.status} />
                  {r.status_at && <span className="muted small"> {ago(r.status_at)}</span>}
                </td>
                <td>
                  <Bar done={r.done} total={r.total} label={r.name} /> <span className="small">{r.done}/{r.total}</span>
                </td>
                <td className={r.overdue ? "late" : ""}>{r.overdue}</td>
                <td>{r.blocked}</td>
                <td>{r.next_milestone ? `${r.next_milestone.title} · ${r.next_milestone.due}` : <span className="muted">none</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
