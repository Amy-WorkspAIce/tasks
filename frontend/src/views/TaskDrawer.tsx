import { useCallback, useEffect, useState } from "react";
import { ago, person, whoDid, type Api, type Project, type Sprint, type Task, type TaskDetail } from "../api";
import { Markdown, PRIORITIES, PriorityMark } from "../components";
import { Icon } from "../icons";

type Props = {
  api: Api;
  taskKey: string;
  projects: Project[];
  onClose: () => void;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  version: number;
};

const FIELD_NAMES: Record<string, string> = {
  title: "title", description: "description", type: "type", status: "status", priority: "priority",
  assignee: "assignee", labels: "labels", due: "due date", estimate: "estimate", sprint_id: "sprint",
  parent_id: "parent", checklist: "checklist",
};

/** A task's details, editable in place; every change saves straight away. */
export function TaskDrawer({ api, taskKey, projects, onClose, onError, openTask, version }: Props) {
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [sprints, setSprints] = useState<Sprint[]>([]);
  const [editingDesc, setEditingDesc] = useState(false);
  const [desc, setDesc] = useState("");
  const [title, setTitle] = useState("");
  const [comment, setComment] = useState("");
  const [newItem, setNewItem] = useState("");
  const [newSub, setNewSub] = useState("");
  const [missing, setMissing] = useState(false);

  const load = useCallback(async () => {
    try {
      const t = await api.task(taskKey);
      setTask(t);
      setTitle(t.title);
      if (!editingDesc) setDesc(t.description);
      setMissing(false);
      setSprints(await api.sprints(t.project_key));
    } catch {
      setMissing(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, taskKey]);

  useEffect(() => {
    void load();
  }, [load, version]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !(e.target instanceof HTMLTextAreaElement) && onClose();
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  async function save(fields: Partial<Task>) {
    if (!task) return;
    try {
      setTask(await api.updateTask(task.key, fields));
    } catch (e) {
      onError(e);
      void load();
    }
  }

  if (missing)
    return (
      <Shell onClose={onClose}>
        <p className="muted">No task {taskKey}. It may have been deleted.</p>
      </Shell>
    );
  if (!task) return <Shell onClose={onClose}><p className="muted">Loading…</p></Shell>;

  const project = projects.find((p) => p.id === task.project_id);
  const statuses = project?.statuses ?? [];
  const done = statuses.find((s) => s.id === task.status)?.category === "done";
  const checks = task.checklist;

  return (
    <Shell onClose={onClose} head={<span className="task-key">{task.key}</span>}>
      <textarea
        className="drawer-title"
        rows={1}
        value={title}
        aria-label="Title"
        onChange={(e) => setTitle(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), e.currentTarget.blur())}
        onBlur={() => title.trim() && title !== task.title && void save({ title: title.trim() })}
      />

      <div className="fields">
        <label>
          <span>Status</span>
          <select value={task.status} onChange={(e) => void save({ status: e.target.value })} className={done ? "is-done" : ""}>
            {statuses.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>Assignee</span>
          <AssigneeInput value={task.assignee} onChange={(v) => void save({ assignee: v })} />
        </label>
        <label>
          <span>Priority</span>
          <span className="with-mark">
            <PriorityMark p={task.priority} />
            <select value={task.priority} onChange={(e) => void save({ priority: e.target.value as Task["priority"] })}>
              {PRIORITIES.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </span>
        </label>
        <label>
          <span>Due</span>
          <input type="date" value={task.due ?? ""} onChange={(e) => void save({ due: e.target.value || null })} />
        </label>
        <label>
          <span>Type</span>
          <select value={task.type} onChange={(e) => void save({ type: e.target.value as Task["type"] })}>
            <option value="task">Task</option>
            <option value="bug">Bug</option>
            <option value="story">Story</option>
            <option value="epic">Epic</option>
          </select>
        </label>
        <label>
          <span>Sprint</span>
          <select value={task.sprint_id ?? ""} onChange={(e) => void save({ sprint_id: e.target.value || null })}>
            <option value="">Backlog</option>
            {task.sprint && !sprints.some((s) => s.id === task.sprint!.id) && <option value={task.sprint.id}>{task.sprint.name}</option>}
            {sprints.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
                {s.state === "active" ? " (active)" : ""}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>Estimate</span>
          <input
            type="number"
            min={0}
            step={0.5}
            defaultValue={task.estimate ?? ""}
            key={`est-${task.estimate}`}
            placeholder="Points"
            onBlur={(e) => {
              const v = e.target.value === "" ? null : Number(e.target.value);
              if (v !== task.estimate) void save({ estimate: v });
            }}
          />
        </label>
        <label>
          <span>Labels</span>
          <input
            defaultValue={task.labels.map((l) => `#${l}`).join(" ")}
            key={`lab-${task.labels.join()}`}
            placeholder="#design #q3"
            onBlur={(e) => {
              const labels = e.target.value.split(/[\s,]+/).map((l) => l.replace(/^#/, "").toLowerCase()).filter(Boolean);
              if (labels.join() !== task.labels.join()) void save({ labels });
            }}
          />
        </label>
      </div>

      {task.parent && (
        <p className="small">
          Under{" "}
          <button className="link small" onClick={() => openTask(task.parent!.key)}>
            {task.parent.key} {task.parent.title}
          </button>
        </p>
      )}

      <section className="drawer-section">
        <div className="section-head">
          <h3 className="label">Description</h3>
          {!editingDesc && (
            <button className="link small" onClick={() => setEditingDesc(true)}>
              <Icon name="edit" size={14} /> Edit
            </button>
          )}
        </div>
        {editingDesc ? (
          <>
            <textarea
              className="desc-edit"
              autoFocus
              rows={8}
              value={desc}
              placeholder="Details, in Markdown. Mention other tasks by key."
              onChange={(e) => setDesc(e.target.value)}
            />
            <div className="head-actions">
              <button
                className="primary"
                onClick={async () => {
                  await save({ description: desc });
                  setEditingDesc(false);
                }}
              >
                Save
              </button>
              <button
                className="secondary"
                onClick={() => {
                  setDesc(task.description);
                  setEditingDesc(false);
                }}
              >
                Cancel
              </button>
            </div>
          </>
        ) : task.description ? (
          <div onDoubleClick={() => setEditingDesc(true)}>
            <Markdown text={task.description} onTask={openTask} />
          </div>
        ) : (
          <button className="link small muted" onClick={() => setEditingDesc(true)}>
            Add a description…
          </button>
        )}
      </section>

      <section className="drawer-section">
        <h3 className="label">
          Checklist {checks.length > 0 && <span className="muted">{checks.filter((c) => c.done).length}/{checks.length}</span>}
        </h3>
        {checks.length > 0 && (
          <div className="progress">
            <span style={{ width: `${(checks.filter((c) => c.done).length / checks.length) * 100}%` }} />
          </div>
        )}
        <ul className="checklist">
          {checks.map((c, i) => (
            <li key={i} className={c.done ? "done" : ""}>
              <input type="checkbox" checked={c.done} aria-label={c.text} onChange={() => void save({ checklist: checks.map((x, j) => (j === i ? { ...x, done: !x.done } : x)) })} />
              <span>{c.text}</span>
              <button className="link small" aria-label={`Remove ${c.text}`} onClick={() => void save({ checklist: checks.filter((_, j) => j !== i) })}>
                <Icon name="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
        <form
          className="inline-add"
          onSubmit={(e) => {
            e.preventDefault();
            if (!newItem.trim()) return;
            void save({ checklist: [...checks, { text: newItem.trim(), done: false }] });
            setNewItem("");
          }}
        >
          <input value={newItem} onChange={(e) => setNewItem(e.target.value)} placeholder="Add an item" aria-label="New checklist item" />
        </form>
      </section>

      <section className="drawer-section">
        <h3 className="label">Subtasks {task.children.length > 0 && <span className="muted">{task.children.length}</span>}</h3>
        <ul className="subtasks">
          {task.children.map((c) => (
            <li key={c.id} className={c.done_at ? "done" : ""}>
              <button className="link" onClick={() => openTask(c.key)}>
                <span className="task-key">{c.key}</span> {c.title}
              </button>
              <span className="muted small">{statuses.find((s) => s.id === c.status)?.name}</span>
            </li>
          ))}
        </ul>
        <form
          className="inline-add"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!newSub.trim() || !project) return;
            try {
              await api.createTask({ project: project.key, title: newSub.trim(), parent_id: task.id, sprint_id: task.sprint_id });
              setNewSub("");
              void load();
            } catch (err) {
              onError(err);
            }
          }}
        >
          <input value={newSub} onChange={(e) => setNewSub(e.target.value)} placeholder="Add a subtask" aria-label="New subtask" />
        </form>
      </section>

      <section className="drawer-section">
        <h3 className="label">Comments</h3>
        <ul className="comments">
          {task.comments.map((c) => (
            <li key={c.id} className={c.author === "amy" ? "by-amy" : ""}>
              <div className="comment-head">
                <strong>{whoDid(c.author)}</strong>
                <span className="muted small">{ago(c.created_at)}</span>
                <button
                  className="link small"
                  aria-label="Delete comment"
                  onClick={async () => {
                    try {
                      await api.deleteComment(task.key, c.id);
                      void load();
                    } catch (e) {
                      onError(e);
                    }
                  }}
                >
                  <Icon name="close" size={12} />
                </button>
              </div>
              <Markdown text={c.body} onTask={openTask} />
            </li>
          ))}
        </ul>
        <form
          className="comment-form"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!comment.trim()) return;
            try {
              await api.comment(task.key, comment.trim());
              setComment("");
              void load();
            } catch (err) {
              onError(err);
            }
          }}
        >
          <textarea
            rows={2}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Write a comment… (Ctrl+Enter to send)"
            onKeyDown={(e) => (e.ctrlKey || e.metaKey) && e.key === "Enter" && e.currentTarget.form?.requestSubmit()}
          />
          <button className="secondary" type="submit" disabled={!comment.trim()}>
            <Icon name="send" /> Comment
          </button>
        </form>
      </section>

      <details className="drawer-section activity">
        <summary className="label">Activity</summary>
        <ul>
          {task.activity.map((a, i) => (
            <li key={i} className="small">
              <strong>{whoDid(a.author)}</strong>{" "}
              {a.field === "created"
                ? "created this task"
                : a.field === "description" || a.old === null && a.new === null
                  ? `changed the ${FIELD_NAMES[a.field] ?? a.field}`
                  : `set ${FIELD_NAMES[a.field] ?? a.field} ${a.old ? `from ${statusText(a, statuses)[0]} ` : ""}to ${statusText(a, statuses)[1] ?? "nothing"}`}{" "}
              <span className="muted">{ago(a.at)}</span>
            </li>
          ))}
        </ul>
      </details>

      <div className="drawer-foot">
        <span className="muted small">
          Created {ago(task.created_at)} by {whoDid(task.created_by)}
        </span>
        <button
          className="link danger small"
          onClick={async () => {
            try {
              await api.deleteTask(task.key);
              onClose();
            } catch (e) {
              onError(e);
            }
          }}
        >
          <Icon name="trash" size={14} /> Delete
        </button>
      </div>
    </Shell>
  );
}

function statusText(a: { field: string; old: string | null; new: string | null }, statuses: { id: string; name: string }[]): [string | null, string | null] {
  if (a.field === "status") {
    const n = (v: string | null) => statuses.find((s) => s.id === v)?.name ?? v;
    return [n(a.old), n(a.new)];
  }
  if (a.field === "assignee") return [a.old ? person(a.old) : null, a.new ? person(a.new) : null];
  return [a.old, a.new];
}

function AssigneeInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [custom, setCustom] = useState(value !== "" && value !== "me" && value !== "amy");
  if (custom)
    return (
      <input
        autoFocus={value === ""}
        defaultValue={value}
        placeholder="Name"
        onBlur={(e) => {
          const v = e.target.value.trim();
          if (!v) setCustom(false);
          if (v !== value) onChange(v);
        }}
      />
    );
  return (
    <select
      value={value}
      onChange={(e) => {
        if (e.target.value === "__other") setCustom(true);
        else onChange(e.target.value);
      }}
    >
      <option value="">Nobody</option>
      <option value="me">Me</option>
      <option value="amy">Amy</option>
      <option value="__other">Someone else…</option>
    </select>
  );
}

function Shell({ children, onClose, head }: { children: React.ReactNode; onClose: () => void; head?: React.ReactNode }) {
  return (
    <>
      <div className="drawer-scrim" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-label="Task">
        <div className="drawer-head">
          {head}
          <span className="spacer" />
          <button className="link" onClick={onClose} aria-label="Close">
            <Icon name="close" />
          </button>
        </div>
        <div className="drawer-body">{children}</div>
      </aside>
    </>
  );
}
