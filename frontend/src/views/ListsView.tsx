import { useCallback, useEffect, useState } from "react";
import type { Route } from "../App";
import { ago, type Api, type NoteSummary, type Project, type Task } from "../api";
import { statusOf, TaskRow } from "../components";
import { Icon } from "@amy-workspaice/suite/icons";
import { confirmDialog } from "@amy-workspaice/suite/dialog";

/** Deleted tasks and notes: restore them, or delete them for good. */
export function TrashView({ api, onError, version }: { api: Api; onError: (e: unknown) => void; version: number }) {
  const [trash, setTrash] = useState<{ tasks: Task[]; notes: NoteSummary[] } | null>(null);
  const load = useCallback(() => {
    api.trash().then(setTrash).catch(onError);
  }, [api, onError]);
  useEffect(load, [load, version]);

  async function act(f: () => Promise<unknown>) {
    try {
      await f();
    } catch (e) {
      onError(e);
    }
    load();
  }

  if (!trash) return <div className="page muted">Loading…</div>;
  const empty = !trash.tasks.length && !trash.notes.length;
  return (
    <div className="page">
      <h1>Trash</h1>
      <p className="muted small">Deleted tasks and notes stay here for 30 days, then they're gone for good.</p>
      {empty && <p className="muted">The trash is empty.</p>}
      {trash.tasks.length > 0 && (
        <section>
          <h2 className="label">Tasks</h2>
          <ul className="doc-list">
            {trash.tasks.map((t) => (
              <li key={t.id} className="doc-row">
                <div className="doc-open">
                  <span className="doc-title">
                    <span className="task-key">{t.key}</span> {t.title}
                  </span>
                  <span className="muted small">Deleted {ago(t.deleted_at ?? t.updated_at)}</span>
                </div>
                <span className="doc-actions">
                  <button className="link small" onClick={() => void act(() => api.restoreTask(t.id))}>
                    Restore
                  </button>
                  <button className="link small danger" onClick={async () => (await confirmDialog({ title: `Delete ${t.key} for good?`, text: "It can't be brought back.", ok: "Delete forever", danger: true })) && void act(() => api.purgeTask(t.id))}>
                    Delete forever
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {trash.notes.length > 0 && (
        <section>
          <h2 className="label">Notes</h2>
          <ul className="doc-list">
            {trash.notes.map((n) => (
              <li key={n.id} className="doc-row">
                <div className="doc-open">
                  <span className="doc-title">
                    <Icon name="note" /> {n.title}
                  </span>
                  <span className="muted small">Deleted {ago(n.deleted_at ?? n.updated_at)}</span>
                </div>
                <span className="doc-actions">
                  <button className="link small" onClick={() => void act(() => api.restoreNote(n.id))}>
                    Restore
                  </button>
                  <button className="link small danger" onClick={async () => (await confirmDialog({ title: `Delete "${n.title}" for good?`, text: "It can't be brought back.", ok: "Delete forever", danger: true })) && void act(() => api.purgeNote(n.id))}>
                    Delete forever
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

/** Tasks and notes matching words, from the sidebar's search. */
export function SearchView({ api, q, projects, onError, openTask, go, version }: {
  api: Api;
  q: string;
  projects: Project[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  go: (r: Route) => void;
  version: number;
}) {
  const [found, setFound] = useState<{ tasks: Task[]; notes: NoteSummary[] } | null>(null);
  useEffect(() => {
    if (!q.trim()) return setFound({ tasks: [], notes: [] });
    api.search(q).then(setFound).catch(onError);
  }, [api, q, onError, version]);

  if (!found) return <div className="page muted">Searching…</div>;
  return (
    <div className="page">
      <h1>Search: {q}</h1>
      {!found.tasks.length && !found.notes.length && <p className="muted">Nothing matches.</p>}
      {found.tasks.length > 0 && (
        <section className="task-group">
          <h2 className="label">Tasks</h2>
          <ul className="task-list">
            {found.tasks.map((t) => (
              <TaskRow
                key={t.id}
                task={t}
                done={!!t.done_at}
                onToggle={async () => {
                  try {
                    await api.completeTask(t.key, !t.done_at);
                    setFound(await api.search(q));
                  } catch (e) {
                    onError(e);
                  }
                }}
                onOpen={() => openTask(t.key)}
                statusName={t.project_kind === "list" ? undefined : statusOf(projects, t)?.name}
                where={t.project_kind === "list" ? t.project_name : undefined}
              />
            ))}
          </ul>
        </section>
      )}
      {found.notes.length > 0 && (
        <section className="task-group">
          <h2 className="label">Notes</h2>
          <ul className="doc-list">
            {found.notes.map((n) => (
              <li key={n.id} className="doc-row">
                <button className="doc-open link-row" onClick={() => go({ view: "notes", id: n.id })}>
                  <span className="doc-title">
                    <Icon name="note" /> {n.title}
                  </span>
                  <span className="doc-preview muted small">{n.preview.slice(0, 160)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
