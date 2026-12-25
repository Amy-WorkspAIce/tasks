import { useCallback, useEffect, useRef, useState } from "react";
import { ShareButton } from "./ShareViews";
import type { Route } from "../App";
import { ago, whoDid, type Api, type Note, type NoteSummary, type Priority, type Project } from "../api";
import { Markdown } from "../components";
import { Icon } from "@amy-workspaice/suite/icons";
import { SortControl, sortParams, useListSort, type ListSort } from "@amy-workspaice/suite/sort";

const SORTS: ListSort[] = ["updated", "name", "updated_by"];

type Props = {
  api: Api;
  project?: Project;
  noteId?: string;
  go: (r: Route) => void;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  version: number;
};

/** Notes: a list on the left (searched and sorted, pinned on top), the open note on the right
 * (Markdown, saved as you type). */
export function NotesView({ api, project, noteId, go, onError, openTask, version }: Props) {
  const [notes, setNotes] = useState<NoteSummary[] | null>(null);
  const [query, setQuery] = useState("");
  const [order, setOrder] = useListSort("tasks:notes-sort", SORTS);

  const load = useCallback(() => {
    api.notes(project?.key, query, sortParams(order)).then(setNotes).catch(onError);
  }, [api, project?.key, query, order, onError]);

  useEffect(() => {
    const t = setTimeout(load, query ? 200 : 0);
    return () => clearTimeout(t);
  }, [load, query, version]);

  const open = (id?: string) => go(project ? { view: "project", key: project.key, tab: "notes", note: id } : { view: "notes", id });

  async function create() {
    try {
      const n = await api.createNote({ title: "Untitled", project: project?.key });
      load();
      open(n.id);
    } catch (e) {
      onError(e);
    }
  }

  return (
    <div className={`notes-page ${noteId ? "has-note" : ""}`}>
      <aside className="notes-list">
        <div className="notes-list-head">
          {!project && <h1>Notes</h1>}
          <button className="primary" onClick={() => void create()}>
            <Icon name="plus" /> New note
          </button>
        </div>
        <label className="search">
          <Icon name="search" />
          <input type="search" placeholder="Search notes" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <SortControl value={order} onChange={setOrder} choices={SORTS} id="notes-sort" />
        {notes === null ? (
          <p className="muted small">Loading…</p>
        ) : notes.length === 0 ? (
          <p className="muted small">{query ? `No notes match "${query}".` : "No notes yet. Write one, or ask Amy to take notes for you."}</p>
        ) : (
          <ul className="note-items">
            {notes.map((n) => (
              <li key={n.id}>
                <button className={`note-item ${n.id === noteId ? "on" : ""}`} onClick={() => open(n.id)}>
                  <strong>
                    {n.pinned && <Icon name="pin" size={12} />} {n.title}
                  </strong>
                  <span className="muted small note-preview">{n.preview.replace(/^\s*(#+|[-*>]|\d+\.)\s+/gm, "").replace(/[*_`]/g, "").slice(0, 90)}</span>
                  <span className="muted small">
                    {whoDid(n.updated_by)} · {ago(n.updated_at)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </aside>
      <div className="note-pane">
        {noteId ? (
          <NoteEditor key={noteId} api={api} id={noteId} projectKey={project?.key} onError={onError} openTask={openTask} onChanged={load} onClose={() => open()} version={version} />
        ) : (
          <div className="empty">
            <Icon name="note" size={28} />
            <p className="muted">Pick a note, or start a new one. Mention a task key like {project?.key ?? "ME"}-1 to link it.</p>
          </div>
        )}
      </div>
    </div>
  );
}

function NoteEditor({ api, id, projectKey, onError, openTask, onChanged, onClose, version }: {
  api: Api;
  id: string;
  projectKey?: string;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  onChanged: () => void;
  onClose: () => void;
  version: number;
}) {
  const [note, setNote] = useState<Note | null>(null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [mode, setMode] = useState<"write" | "read">("write");
  const [status, setStatus] = useState<"saved" | "saving" | "dirty">("saved");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const dirty = useRef(false);
  const latest = useRef({ title: "", body: "" });
  const first = useRef(true);
  const [extracting, setExtracting] = useState(false);
  const [found, setFound] = useState<{ title: string; due?: string; priority?: Priority; assignee?: string; pick: boolean }[] | null>(null);

  const load = useCallback(async () => {
    try {
      const n = await api.note(id);
      setNote(n);
      if (!dirty.current) {
        setTitle(n.title);
        setBody(n.body);
        latest.current = { title: n.title, body: n.body };
        if (first.current) setMode(n.body.trim() ? "read" : "write");
        first.current = false;
      }
    } catch (e) {
      onError(e);
    }
  }, [api, id, onError]);

  useEffect(() => {
    void load();
  }, [load, version]);

  const save = useCallback(async () => {
    if (!dirty.current) return;
    dirty.current = false;
    setStatus("saving");
    try {
      const n = await api.updateNote(id, latest.current);
      setNote(n);
      setStatus(dirty.current ? "dirty" : "saved");
      onChanged();
    } catch (e) {
      dirty.current = true;
      setStatus("dirty");
      onError(e);
    }
  }, [api, id, onChanged, onError]);

  function edit(next: { title?: string; body?: string }) {
    latest.current = { ...latest.current, ...next };
    if (next.title !== undefined) setTitle(next.title);
    if (next.body !== undefined) setBody(next.body);
    dirty.current = true;
    setStatus("dirty");
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void save(), 700);
  }

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
      void save();
    },
    [save],
  );

  if (!note) return <p className="muted">Loading…</p>;
  const readOnly = note.role === "viewer";
  const shown = readOnly ? "read" : mode;

  return (
    <article className="note-editor">
      <div className="note-toolbar">
        <button className="link mobile-only" onClick={onClose}>
          <Icon name="up" /> Notes
        </button>
        <span className="segmented small" role="group" aria-label="Mode" hidden={readOnly}>
          <button className={mode === "write" ? "active" : ""} onClick={() => setMode("write")}>
            Write
          </button>
          <button className={mode === "read" ? "active" : ""} onClick={() => setMode("read")}>
            Read
          </button>
        </span>
        <span className="muted small save-status">
          {status === "saving" ? "Saving…" : status === "dirty" ? "Unsaved" : `Saved · ${whoDid(note.updated_by)} ${ago(note.updated_at)}`}
        </span>
        <span className="spacer" />
        {readOnly && <span className="role-badge">View only</span>}
        <ShareButton api={api} type="note" target={id} shared={note.shared} onError={onError} />
        {!readOnly && (
          <>
            <button
              className="link"
              disabled={extracting || !body.trim()}
              title="Find the action items in this note and make them tasks (AI)"
              onClick={async () => {
                await save();
                setExtracting(true);
                try {
                  const r = await api.aiNoteTasks(id);
                  setFound(r.tasks.map((t) => ({ ...t, pick: true })));
                } catch (e) {
                  onError(e);
                } finally {
                  setExtracting(false);
                }
              }}
            >
              <Icon name="sparkle" /> {extracting ? "Reading…" : "Make tasks"}
            </button>
            <button
              className={`link ${note.pinned ? "on" : ""}`}
              title={note.pinned ? "Unpin" : "Pin to the top"}
              onClick={async () => {
                try {
                  setNote(await api.updateNote(id, { pinned: !note.pinned }));
                  onChanged();
                } catch (e) {
                  onError(e);
                }
              }}
            >
              <Icon name="pin" /> {note.pinned ? "Pinned" : "Pin"}
            </button>
            <button
              className="link danger"
              title="Move to trash"
              onClick={async () => {
                try {
                  await api.deleteNote(id);
                  onChanged();
                  onClose();
                } catch (e) {
                  onError(e);
                }
              }}
            >
              <Icon name="trash" />
            </button>
          </>
        )}
      </div>
      {found && (
        <div className="suggest card">
          {found.length === 0 ? (
            <p className="muted small">No action items found in this note.</p>
          ) : (
            <>
              <p className="muted small">Action items in this note. Untick any you don't want; they go to {projectKey ?? "My tasks"}.</p>
              <ul>
                {found.map((t, i) => (
                  <li key={i}>
                    <label>
                      <input type="checkbox" checked={t.pick} onChange={() => setFound((f) => f!.map((x, j) => (j === i ? { ...x, pick: !x.pick } : x)))} />
                      <span>
                        {t.title}
                        <span className="muted small">
                          {t.due && ` · due ${t.due}`}
                          {t.assignee && ` · ${t.assignee}`}
                          {t.priority && ` · ${t.priority}`}
                        </span>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            </>
          )}
          <div className="head-actions">
            {found.some((t) => t.pick) && (
              <button
                className="primary"
                onClick={async () => {
                  try {
                    const made = [];
                    for (const t of found.filter((x) => x.pick)) {
                      const { pick: _pick, ...fields } = t;
                      made.push(await api.createTask({ project: projectKey ?? "ME", ...fields }));
                    }
                    edit({ body: `${latest.current.body.trimEnd()}\n\nTasks: ${made.map((m) => m.key).join(", ")}\n` });
                    setFound(null);
                  } catch (e) {
                    onError(e);
                  }
                }}
              >
                Create {found.filter((t) => t.pick).length}
              </button>
            )}
            <button className="secondary" onClick={() => setFound(null)}>
              Dismiss
            </button>
          </div>
        </div>
      )}
      <input className="note-title" value={title} aria-label="Title" readOnly={readOnly} onChange={(e) => edit({ title: e.target.value })} />
      {shown === "write" ? (
        <textarea
          className="note-body"
          value={body}
          autoFocus={!body}
          placeholder={"Write in Markdown: # headings, - lists, - [ ] checkboxes, **bold**, links.\nMention a task key (like ME-1) to link it."}
          onChange={(e) => edit({ body: e.target.value })}
          onBlur={() => void save()}
        />
      ) : (
        <div onDoubleClick={() => setMode("write")} title="Double-click to edit">
          <Markdown className="note-read" text={body || "*Empty note.*"} onTask={openTask} />
        </div>
      )}
    </article>
  );
}
