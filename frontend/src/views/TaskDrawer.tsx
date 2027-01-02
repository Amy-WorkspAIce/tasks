import { currentPrefs, formatDate, formatDateTime } from "@amy-workspaice/suite/prefs";
import { useCallback, useEffect, useMemo, useRef, useState, type ClipboardEvent as PasteEvent, type DragEvent } from "react";
import { WatchButton } from "./PushViews";
import { ShareButton } from "./ShareViews";
import { Person } from "@amy-workspaice/suite/people";
import { AskForAccess, LinkedFrom } from "@amy-workspaice/suite/links";
import { PersonPicker, suggestFrom } from "@amy-workspaice/suite/picker";
import { ago, hm, isMe, isMember, localToday, person, whoDid, type Api, type Attachment, type FieldDef, type GitHubLinks, type Link, type Project, type Habit, type PushMove, type Section, type Reminder, type RelationKind, reminderText, type Sprint, type Task, type TaskDetail, type TaskHistory } from "../api";
import { CopyButton, LINK_ICONS, Markdown, PRIORITIES, PriorityMark, PushOffer, TypeMark, taskLink } from "../components";
import { Icon } from "@amy-workspaice/suite/icons";
import { useFeature } from "@amy-workspaice/suite/theme";
import { confirmDialog } from "@amy-workspaice/suite/dialog";
import { announce } from "../announce";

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
  parent_id: "parent", checklist: "checklist", repeat: "repeat", remind_at: "reminder", reminders: "reminders", custom: "fields",
  links: "links", relation: "link", attachment: "attachments",
};

const REPEATS: [string, string][] = [
  ["", "Doesn't repeat"],
  ["daily", "Every day"],
  ["weekdays", "Every weekday"],
  ["weekly", "Every week"],
  ["every 2 weeks", "Every 2 weeks"],
  ["monthly", "Every month"],
  ["yearly", "Every year"],
];

/** A task's details, editable in place; every change saves straight away. */
export function TaskDrawer({ api, taskKey, projects, onClose, onError, openTask, version }: Props) {
  const aiOn = useFeature("ai");
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [pushOffer, setPushOffer] = useState<{ key: string; moves: PushMove[] } | null>(null);
  const [sections, setSections] = useState<Section[]>([]);
  const projectKey = task?.project_key;
  useEffect(() => {
    if (projectKey) api.sections(projectKey).then(setSections).catch(() => setSections([]));
  }, [api, projectKey]);
  const [sprints, setSprints] = useState<Sprint[]>([]);
  const [editingDesc, setEditingDesc] = useState(false);
  const editing = useRef(false);
  editing.current = editingDesc;
  const [desc, setDesc] = useState("");
  const [title, setTitle] = useState("");
  const [comment, setComment] = useState("");
  const [newItem, setNewItem] = useState("");
  const [newSub, setNewSub] = useState("");
  const [missing, setMissing] = useState(false);
  const [aiBusy, setAiBusy] = useState("");
  const [suggested, setSuggested] = useState<{ title: string; description: string; pick: boolean }[] | null>(null);
  const [people, setPeople] = useState<string[]>([]);
  const [ownProject, setOwnProject] = useState<Project | null>(null);
  const [epics, setEpics] = useState<Task[]>([]);
  const [feed, setFeed] = useState<"comments" | "history">("comments");
  const [inserting, setInserting] = useState(0);

  useEffect(() => {
    api
      .users()
      .then((u) => setPeople(u.map((x) => x.username)))
      .catch(() => {});
  }, [api]);

  const load = useCallback(async () => {
    try {
      const t = await api.task(taskKey);
      setTask(t);
      setTitle(t.title);
      if (!editing.current) setDesc(t.description);
      setMissing(false);
      if (!projects.some((p) => p.id === t.project_id)) setOwnProject(await api.project(t.project_key).catch(() => null));
      setSprints(await api.sprints(t.project_key).catch(() => []));
      setEpics((await api.tasks({ project: t.project_key, include_done: false }).catch(() => [] as Task[])).filter((x) => x.type === "epic" && x.id !== t.id));
    } catch {
      setMissing(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, taskKey]);

  useEffect(() => {
    void load();
  }, [load, version]);

  const loadAttachment = useCallback((id: string) => api.attachmentBlob(taskKey, id), [api, taskKey]);

  const fileHandlers = (set: (f: (v: string) => string) => void) => {
    const insert = async (files: File[], el: HTMLTextAreaElement) => {
      const at = el.selectionStart ?? el.value.length;
      const end = el.selectionEnd ?? at;
      setInserting((n) => n + 1);
      const refs: string[] = [];
      try {
        for (const f of files) {
          try {
            const a = await api.attach(taskKey, f);
            const label = a.name.replace(/[[\]]/g, "");
            refs.push(`${/^image\//.test(a.mime) ? "!" : ""}[${label}](attachment:${a.id})`);
          } catch (e) {
            onError(e);
          }
        }
      } finally {
        setInserting((n) => n - 1);
      }
      if (refs.length)
        set((v) => {
          const before = at > 0 && v[at - 1] !== "\n" ? "\n" : "";
          const after = end < v.length && v[end] !== "\n" ? "\n" : "";
          return v.slice(0, at) + before + refs.join("\n") + after + v.slice(end);
        });
      void load();
    };
    return {
      onPaste: (e: PasteEvent<HTMLTextAreaElement>) => {
        const files = Array.from(e.clipboardData.files);
        if (!files.length) return;
        e.preventDefault();
        void insert(files, e.currentTarget);
      },
      onDragOver: (e: DragEvent<HTMLTextAreaElement>) => {
        if (e.dataTransfer.types.includes("Files")) e.preventDefault();
      },
      onDrop: (e: DragEvent<HTMLTextAreaElement>) => {
        const files = Array.from(e.dataTransfer.files);
        if (!files.length) return;
        e.preventDefault();
        e.stopPropagation();
        void insert(files, e.currentTarget);
      },
    };
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !(e.target instanceof HTMLTextAreaElement) && onClose();
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  async function save(fields: Partial<Task>) {
    if (!task) return;
    try {
      const next = await api.updateTask(task.key, fields);
      setTask(next);
      setPushOffer(next.would_push?.length ? { key: next.key, moves: next.would_push } : null);
    } catch (e) {
      onError(e);
      void load();
    }
  }

  async function moveTo(target: string) {
    if (!task || target === task.project_key) return;
    const from = task.key;
    try {
      const moved = await api.moveToProject(from, target);
      announce(`Moved ${from} to ${moved.project_name ?? target}; it's now ${moved.key}.`, async () => {
        await api.moveToProject(moved.key, task.project_key, task.section_id);
      });
      openTask(moved.key);
    } catch (e) {
      onError(e);
    }
  }

  if (missing)
    return (
      <Shell onClose={onClose}>
        <p className="muted">No task {taskKey}. It may have been deleted, or it isn't shared with you.</p>
        <AskForAccess ask={() => api.askAccess(taskKey)} what={taskKey} />
      </Shell>
    );
  if (!task) return <Shell onClose={onClose}><p className="muted">Loading…</p></Shell>;

  const project = projects.find((p) => p.id === task.project_id) ?? (ownProject?.id === task.project_id ? ownProject : undefined);
  const readOnly = task.role === "viewer";
  const statuses = project?.statuses ?? [];
  const isList = (project?.kind ?? task.project_kind) === "list";
  const done = statuses.find((s) => s.id === task.status)?.category === "done";
  const checks = task.checklist;
  const fields: FieldDef[] = project?.fields ?? [];

  async function ai<T>(name: string, f: () => Promise<T>): Promise<T | undefined> {
    setAiBusy(name);
    try {
      return await f();
    } catch (e) {
      onError(e);
    } finally {
      setAiBusy("");
    }
  }

  const epic = task.parent?.type === "epic" ? task.parent : null;

  return (
    <Shell
      onClose={onClose}
      head={
        <>
          <nav className="task-crumbs" aria-label="Where this task is">
            {project && (isList ? <span className="crumb-list" title={`${task.key} in the list ${project.name}`}>{project.name}</span> : <span className="project-key">{project.key}</span>)}
            {task.parent && (
              <>
                <span className="muted">/</span>
                <button className="link small crumb" title={task.parent.title} onClick={() => openTask(task.parent!.key)}>
                  {task.parent.type === "epic" && <TypeMark t="epic" />} {task.parent.key} {task.parent.title}
                </button>
              </>
            )}
            {(!isList || task.type !== "task") && <span className="muted">/</span>}
            <TypeMark t={task.type} />
            {!isList && <span className="task-key">{task.key}</span>}
            {(() => {
              const old = (task.aliases ?? []).filter((a) => a.toUpperCase() !== task.key.toUpperCase());
              return old.length > 0 && (
                <span className="muted small" title="Its old key (from Jira) still finds it">
                  was {old.join(", ")}
                </span>
              );
            })()}
          </nav>
          <span className="spacer" />
          {readOnly && <span className="role-badge">View only</span>}
          <WatchButton api={api} target={task.key} watching={!!task.watching} onError={onError} />
          <ShareButton api={api} type="task" target={task.key} shared={task.shared} onError={onError} />
          <CopyButton text={taskLink(task.key)} icon="link" title="Copy a link to this task" share={task.title} />
          <CopyButton text={task.key} title={`Copy its key, ${task.key}`} />
        </>
      }
      readOnly={readOnly}
    >
      <div className="task-main">
        <textarea
          className="drawer-title"
          rows={1}
          value={title}
          aria-label="Title"
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), e.currentTarget.blur())}
          onBlur={() => title.trim() && title !== task.title && void save({ title: title.trim() })}
        />
        {task.from_form && (
          <p className="from-form muted small">
            <Icon name="inbox" size={12} /> From the form{" "}
            <a href={`/forms?form=${task.from_form.form_id}`}>{task.from_form.form}</a>, sent by {task.from_form.by} on{" "}
            {formatDate(task.from_form.at)}
          </p>
        )}

      <section className="drawer-section">
        <div className="section-head">
          <h3 className="label">Description</h3>
          <span className="head-actions">
            {aiOn && (
              <button
                className="link small"
                disabled={!!aiBusy}
                title="Draft a description with acceptance criteria (AI)"
                onClick={async () => {
                  const r = await ai("describe", () => api.aiDescribe(task.key));
                  if (r) {
                    setDesc(r.description);
                    setEditingDesc(true);
                  }
                }}
              >
                <Icon name="sparkle" size={14} /> {aiBusy === "describe" ? "Writing…" : "Draft"}
              </button>
            )}
            {!editingDesc && (
              <button className="link small" onClick={() => setEditingDesc(true)}>
                <Icon name="edit" size={14} /> Edit
              </button>
            )}
          </span>
        </div>
        {editingDesc ? (
          <>
            <textarea
              className="desc-edit"
              autoFocus
              rows={8}
              value={desc}
              placeholder="Details, in Markdown. Mention other tasks by key. Paste or drop pictures and files."
              onChange={(e) => setDesc(e.target.value)}
              {...fileHandlers(setDesc)}
            />
            {inserting > 0 && <p className="muted small">Uploading…</p>}
            <div className="head-actions">
              <button
                className="primary"
                disabled={inserting > 0}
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
            <Markdown text={task.description} onTask={openTask} attachments={loadAttachment} />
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
        <div className="section-head">
          <h3 className="label">Subtasks {task.children.length > 0 && <span className="muted">{task.children.length}</span>}</h3>
          {aiOn && (
            <button
              className="link small"
              disabled={!!aiBusy}
              title="Suggest subtasks (AI)"
              onClick={async () => {
                const r = await ai("breakdown", () => api.aiBreakdown(task.key));
                if (r) setSuggested(r.subtasks.map((x) => ({ ...x, pick: true })));
              }}
            >
              <Icon name="sparkle" size={14} /> {aiBusy === "breakdown" ? "Thinking…" : "Break down"}
            </button>
          )}
        </div>
        {suggested && (
          <div className="suggest">
            <p className="muted small">Suggested subtasks: untick any you don't want.</p>
            <ul>
              {suggested.map((x, i) => (
                <li key={i}>
                  <label>
                    <input type="checkbox" checked={x.pick} onChange={() => setSuggested((s) => s!.map((y, j) => (j === i ? { ...y, pick: !y.pick } : y)))} />
                    <span>
                      {x.title}
                      {x.description && <span className="muted small"> · {x.description}</span>}
                    </span>
                  </label>
                </li>
              ))}
            </ul>
            <div className="head-actions">
              <button
                className="primary"
                onClick={async () => {
                  if (!project) return;
                  try {
                    for (const x of suggested.filter((y) => y.pick))
                      await api.createTask({ project: project.key, title: x.title, description: x.description, parent_id: task.id, sprint_id: task.sprint_id });
                    setSuggested(null);
                    void load();
                  } catch (e) {
                    onError(e);
                  }
                }}
              >
                Create {suggested.filter((y) => y.pick).length}
              </button>
              <button className="secondary" onClick={() => setSuggested(null)}>
                Dismiss
              </button>
            </div>
          </div>
        )}
        <ul className="subtasks">
          {task.children.map((c) => (
            <li key={c.id} className={c.done_at ? "done" : ""}>
              <button className="link" onClick={() => openTask(c.key)}>
                {!isList && <span className="task-key">{c.key}</span>} {c.title}
              </button>
              {!isList && <span className="muted small">{statuses.find((s) => s.id === c.status)?.name}</span>}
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

      <Relations api={api} task={task} openTask={openTask} onError={onError} reload={load} />
      <Pages task={task} save={save} />
      <Attachments api={api} task={task} readOnly={readOnly} onError={onError} reload={load} />
      <GitHubLinksSection api={api} taskKey={task.key} />
      {!readOnly && !done && <ScheduleBlock api={api} taskKey={task.key} onError={onError} />}
      <TaskLinkedFrom api={api} taskKey={task.key} version={task.updated_at} />

      <section className="drawer-section feed">
        <div className="segmented small" role="tablist" aria-label="Comments and history">
          <button role="tab" aria-selected={feed === "comments"} className={feed === "comments" ? "active" : ""} onClick={() => setFeed("comments")}>
            Comments {task.comments.length > 0 && <span className="muted">{task.comments.length}</span>}
          </button>
          <button role="tab" aria-selected={feed === "history"} className={feed === "history" ? "active" : ""} onClick={() => setFeed("history")}>
            History
          </button>
        </div>
        {feed === "comments" ? (
          <>
        <ul className="comments">
          {task.comments.map((c) => (
            <li key={c.id} className={c.author === "amy" ? "by-amy" : ""}>
              <div className="comment-head">
                <strong>{isMember(c.author) ? <Person username={c.author} size={18} /> : whoDid(c.author)}</strong>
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
              <Markdown text={c.body} onTask={openTask} attachments={loadAttachment} />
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
            {...fileHandlers(setComment)}
            placeholder="Write a comment… (Ctrl+Enter to send; paste or drop pictures)"
            onKeyDown={(e) => (e.ctrlKey || e.metaKey) && e.key === "Enter" && e.currentTarget.form?.requestSubmit()}
          />
          <button className="secondary" type="submit" disabled={!comment.trim() || inserting > 0}>
            <Icon name="send" /> Comment
          </button>
        </form>
          </>
        ) : (
          <div className="activity">
        <Journey api={api} task={task} />
        <h3 className="label">All changes</h3>
        <ul>
          {task.activity.map((a, i) => (
            <li key={i} className="small">
              <strong>{whoDid(a.author)}</strong>{" "}
              {a.field === "created"
                ? "created this task"
                : a.field === "imported"
                  ? `imported this task from ${a.new}`
                  : a.field === "attachment"
                  ? a.new ? `attached ${a.new}` : `removed the attachment ${a.old}`
                  : a.field === "description" || a.old === null && a.new === null
                  ? `changed the ${FIELD_NAMES[a.field] ?? a.field}`
                  : `set ${FIELD_NAMES[a.field] ?? a.field} ${a.old ? `from ${statusText(a, statuses)[0]} ` : ""}to ${statusText(a, statuses)[1] ?? "nothing"}`}{" "}
              <span className="muted">{ago(a.at)}</span>
            </li>
          ))}
        </ul>
          </div>
        )}
      </section>
      </div>

      <aside className="task-side">
        <div className="side-status">
          {isList ? (
            <button className={done ? "secondary small" : "primary small"} onClick={async () => {
              try {
                await api.completeTask(task.key, !done);
                void load();
              } catch (e) {
                onError(e);
              }
            }}>
              <Icon name="check" size={14} /> {done ? "Done: reopen it" : "Mark done"}
            </button>
          ) : (
          <>
          <select value={task.status} onChange={(e) => void save({ status: e.target.value })} className={`status-pill cat-${statuses.find((x) => x.id === task.status)?.category ?? "todo"}`} aria-label="Status">
            {statuses.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
          {!done && statuses.some((x) => x.category === "done") && (
            <button className="secondary small" onClick={async () => {
              try {
                await api.completeTask(task.key);
                void load();
              } catch (e) {
                onError(e);
              }
            }}>
              <Icon name="check" size={14} /> Done
            </button>
          )}
          </>
          )}
        </div>

        <div className="side-card">
          <h3 className="label">Details</h3>
          <label className="prop">
            <span className="prop-label">Assignee</span>
            <AssigneeInput api={api} value={task.assignee} people={people} onChange={(v) => void save({ assignee: v })} />
          </label>
          <label className="prop">
            <span className="prop-label">Priority</span>
            <span className="with-mark">
              <PriorityMark p={task.priority} />
              <select value={task.priority} onChange={(e) => void save({ priority: e.target.value as Task["priority"] })}>
                {PRIORITIES.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.name}
                  </option>
                ))}
              </select>
            </span>
          </label>
          <label className="prop">
            <span className="prop-label">Type</span>
            <select value={task.type} onChange={(e) => void save({ type: e.target.value as Task["type"] })}>
              <option value="task">Task</option>
              <option value="bug">Bug</option>
              <option value="story">Story</option>
              <option value="epic">Epic</option>
              <option value="milestone">Milestone</option>
            </select>
          </label>
          {task.type !== "epic" && (
            <label className="prop">
              <span className="prop-label">Epic</span>
              <select
                value={epic?.id ?? (task.parent ? "__parent" : "")}
                onChange={(e) => e.target.value !== "__parent" && void save({ parent_id: e.target.value || null })}
              >
                <option value="">None</option>
                {task.parent && !epic && <option value="__parent">Under {task.parent.key}</option>}
                {epics.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.key} {x.title}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="prop">
            <span className="prop-label">Labels</span>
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
        {fields.map((f) => (
          <label key={f.id} className="prop">
            <span className="prop-label">{f.name}</span>
            <FieldInput def={f} value={task.custom[f.id]} onChange={(v) => void save({ custom: { [f.id]: v } } as never)} />
          </label>
        ))}
        </div>

        <div className="side-card">
          <h3 className="label">Planning</h3>
          {!task.parent_id && (
            <label className="prop">
              <span className="prop-label">In</span>
              <select value={task.project_key} onChange={(e) => void moveTo(e.target.value)} title="Move it to another list or project; the old key still finds it">
                {!projects.some((p) => p.key === task.project_key) && <option value={task.project_key}>{task.project_name ?? task.project_key}</option>}
                {projects
                  .filter((p) => !p.archived_at)
                  .map((p) => (
                    <option key={p.id} value={p.key}>
                      {p.name}
                    </option>
                  ))}
              </select>
            </label>
          )}
          {(sections.length > 0 || task.section_id) && !task.parent_id && (
            <label className="prop">
              <span className="prop-label">Section</span>
              <select value={task.section_id ?? ""} onChange={(e) => void save({ section_id: e.target.value || null })}>
                <option value="">No section</option>
                {sections
                  .filter((x) => !x.archived_at || x.id === task.section_id)
                  .map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name}
                      {x.archived_at ? " (archived)" : ""}
                    </option>
                  ))}
              </select>
            </label>
          )}
          {!isList && (
          <label className="prop">
            <span className="prop-label">Sprint</span>
            <select value={task.sprint_id ?? ""} onChange={(e) => void save({ sprint_id: e.target.value || null })}>
              <option value="">Backlog</option>
              {task.sprint && !sprints.some((x) => x.id === task.sprint!.id) && <option value={task.sprint.id}>{task.sprint.name}</option>}
              {sprints.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                  {x.state === "active" ? " (active)" : ""}
                </option>
              ))}
            </select>
          </label>
          )}
          {task.type !== "milestone" && (
            <label className="prop">
              <span className="prop-label">Start</span>
              <input
                type="date"
                value={task.start ?? ""}
                max={task.due ?? undefined}
                title="When to begin: until then it stays off My day"
                onChange={(e) => void save({ start: e.target.value || null })}
              />
            </label>
          )}
          <label className="prop">
            <span className="prop-label">{task.type === "milestone" ? "Date" : "Due"}</span>
            <input type="date" value={task.due ?? ""} min={task.start ?? undefined} onChange={(e) => void save({ due: e.target.value || null })} />
          </label>
          {!task.start && !task.due && (
            <label className="prop toggle-prop">
              <span className="prop-label">Someday</span>
              <input
                type="checkbox"
                checked={task.someday}
                title="Park it without a date; it leaves My day until you bring it back"
                onChange={(e) => void save({ someday: e.target.checked })}
              />
            </label>
          )}
          {!isList && (
          <label className="prop">
            <span className="prop-label">Estimate</span>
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
          )}
          <label className="prop">
            <span className="prop-label">Reminder</span>
            <input
              type="datetime-local"
              value={task.remind_at ?? ""}
              className={task.reminded ? "muted" : ""}
              title={task.reminded ? "Already sent" : ""}
              onChange={(e) => void save({ remind_at: e.target.value || null })}
            />
          </label>
          <div className="prop reminders-prop">
            <span className="prop-label">More reminders</span>
            <span className="reminder-chips">
              {(task.reminders ?? []).map((r, i) => (
                <span key={i} className="chip small">
                  <Icon name="bell" size={11} /> {reminderText(r)}
                  <button
                    className="link small"
                    aria-label={`Remove the reminder ${reminderText(r)}`}
                    onClick={() => void save({ reminders: (task.reminders ?? []).filter((_, j) => j !== i) })}
                  >
                    <Icon name="close" size={10} />
                  </button>
                </span>
              ))}
              <select
                value=""
                aria-label="Add a reminder"
                onChange={(e) => {
                  if (!e.target.value) return;
                  const [of, before] = e.target.value.split(":");
                  const r: Reminder = { of: of as "due" | "start", before: Number(before) };
                  void save({ reminders: [...(task.reminders ?? []), r] });
                }}
              >
                <option value="">Add…</option>
                {([["due", 0], ["due", 60], ["due", 1440], ["due", 2880], ["due", 10080], ["start", 0], ["start", 1440]] as const).map(([of, before]) => (
                  <option key={`${of}:${before}`} value={`${of}:${before}`} disabled={of === "due" ? !task.due : !task.start}>
                    {reminderText({ of, before })}
                  </option>
                ))}
              </select>
            </span>
          </div>
          <label className="prop">
            <span className="prop-label">Repeat</span>
            <RepeatInput value={task.repeat_text} onChange={(v) => void save({ repeat: v as never })} />
          </label>
          {task.habit && <HabitHistory api={api} taskKey={task.key} />}
          {task.repeat && (
            <label className="prop toggle small" title="Keep a streak: skipping keeps it, missing ends it. Habits get their own part of Today.">
              <input type="checkbox" checked={!!task.habit} onChange={(e) => void save({ habit: e.target.checked })} /> Keep as a habit
            </label>
          )}
        </div>

        <div className="side-card">
          <TimeSection api={api} task={task} onError={onError} reload={load} />
        </div>

        <div className="side-foot">
          <span className="muted small">
            Created {ago(task.created_at)} by {whoDid(task.created_by)}
            {task.updated_at - task.created_at > 60 && <> · updated {ago(task.updated_at)}</>}
          </span>
          <button
            className="link danger small"
            onClick={async () => {
              try {
                await api.deleteTask(task.key);
                const { id, key, title } = task;
                announce(`Deleted ${key} "${title}"`, () => api.restoreTask(id));
                onClose();
              } catch (e) {
                onError(e);
              }
            }}
          >
            <Icon name="trash" size={14} /> Delete
          </button>
        </div>
      </aside>
      {pushOffer && (
        <PushOffer api={api} taskKey={pushOffer.key} moves={pushOffer.moves} onChanged={() => void load()} onError={onError} onClose={() => setPushOffer(null)} />
      )}
    </Shell>
  );
}

export function span(seconds: number): string {
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} min`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h`;
  const days = Math.round(seconds / 86400);
  return days === 1 ? "1 day" : `${days} days`;
}

function when(ts: number): string {
  return formatDate(ts, currentPrefs(), { day: "numeric", month: "short", year: "numeric" });
}

const MOMENTS: Partial<Record<TaskHistory["events"][number]["kind"], string>> = {
  created: "Created",
  started: "Started",
  done: "Done",
  reopened: "Reopened",
};

/** The task's story from its history: created, started, each move, done, and how long it
 * sat in each status. */
function Journey({ api, task }: { api: Api; task: TaskDetail }) {
  const [h, setH] = useState<TaskHistory | null>(null);
  useEffect(() => {
    let live = true;
    api.history(task.key).then((x) => live && setH(x), () => live && setH(null));
    return () => {
      live = false;
    };
  }, [api, task.key, task.updated_at]);
  if (!h) return null;
  const total = h.in_status.reduce((n, x) => n + x.seconds, 0) || 1;
  const steps = h.events.filter((e) => e.kind !== "change");
  return (
    <div className="journey">
      <dl className="journey-facts">
        <div>
          <dt>Created</dt>
          <dd>{when(h.created_at)}</dd>
        </div>
        <div>
          <dt>Started</dt>
          <dd>{h.started_at ? when(h.started_at) : <span className="muted">Not yet</span>}</dd>
        </div>
        <div>
          <dt>{h.done_at ? "Done" : "Open for"}</dt>
          <dd>{h.done_at ? when(h.done_at) : span(Date.now() / 1000 - h.created_at)}</dd>
        </div>
        <div>
          <dt>Waited</dt>
          <dd title="From created until work started">{span(h.waited)}</dd>
        </div>
        {h.worked !== null && (
          <div>
            <dt>{h.done_at ? "Took" : "Working for"}</dt>
            <dd title="From started until done">{span(h.worked)}</dd>
          </div>
        )}
      </dl>
      {h.in_status.length > 0 && (
        <>
          <div className="journey-bar" role="img" aria-label={h.in_status.map((x) => `${x.name} ${span(x.seconds)}`).join(", ")}>
            {h.in_status.map((x) => (
              <span key={x.status} className={`cat-${x.category}`} style={{ flexGrow: Math.max(x.seconds / total, 0.02) }} title={`${x.name}: ${span(x.seconds)}`} />
            ))}
          </div>
          <ul className="journey-legend">
            {h.in_status.map((x) => (
              <li key={x.status}>
                <i className={`cat-${x.category}`} /> {x.name} <span className="muted">{span(x.seconds)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      <ol className="journey-steps">
        {steps.map((e, i) => (
          <li key={i} className={`step-${e.kind}`}>
            <span className="dot" />
            <span>
              {e.kind === "moved"
                ? `Moved from ${e.old_name} to ${e.new_name}`
                : e.kind === "scheduled"
                  ? `${e.field === "start" ? "Start" : "Due"} ${e.new ? `set to ${e.new}` : "cleared"}`
                  : e.kind === "started" && e.new_name
                    ? `Started (${e.new_name})`
                    : e.kind === "done" && e.new_name
                      ? `Done (${e.new_name})`
                      : MOMENTS[e.kind]}
            </span>
            <span className="muted small" title={formatDateTime(e.at)}>
              {when(e.at)} · {whoDid(e.author)}
            </span>
          </li>
        ))}
      </ol>
    </div>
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

function AssigneeInput({ api, value, people, onChange }: { api: Api; value: string; people: string[]; onChange: (v: string) => void }) {
  const others = people.filter((p) => !isMe(p));
  const known = value === "" || isMe(value) || value === "amy" || others.includes(value);
  const [custom, setCustom] = useState(!known);
  const [text, setText] = useState(known ? "" : value);
  const search = useMemo(() => suggestFrom((path) => api.raw(path)), [api]);
  if (custom)
    return (
      <div
        className="assignee-picker"
        onBlur={(e) => {
          if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
          const v = text.trim().replace(/^@/, "");
          if (!v) setCustom(false);
          if (v !== value) onChange(v);
        }}
      >
        <PersonPicker
          search={search}
          value={text}
          onChange={setText}
          onPick={(name) => {
            setText(name);
            if (name !== value) onChange(name);
          }}
          label="Assignee"
          placeholder="Name or username"
          autoFocus={value === ""}
        />
      </div>
    );
  return (
    <select
      value={isMe(value) ? "me" : value}
      onChange={(e) => {
        if (e.target.value === "__other") setCustom(true);
        else onChange(e.target.value);
      }}
    >
      <option value="">Nobody</option>
      <option value="me">Me</option>
      <option value="amy">Amy</option>
      {others.map((p) => (
        <option key={p} value={p}>
          {p}
        </option>
      ))}
      <option value="__other">Someone else…</option>
    </select>
  );
}

function Shell({ children, onClose, head, readOnly = false }: { children: React.ReactNode; onClose: () => void; head?: React.ReactNode; readOnly?: boolean }) {
  return (
    <>
      <div className="drawer-scrim" onClick={onClose} />
      <div className="task-modal" role="dialog" aria-label="Task">
        <div className="task-modal-head">
          {head}
          <button className="link" onClick={onClose} aria-label="Close">
            <Icon name="close" />
          </button>
        </div>
        <fieldset className="task-modal-body" disabled={readOnly}>
          {children}
        </fieldset>
      </div>
    </>
  );
}

function RepeatInput({ value, onChange }: { value: string; onChange: (v: string | null) => void }) {
  const preset = REPEATS.find(([, label]) => label.toLowerCase() === value.toLowerCase());
  const [custom, setCustom] = useState(!!value && !preset);
  if (custom)
    return (
      <input
        autoFocus={!value}
        defaultValue={value}
        placeholder="every monday and thursday"
        title="daily, weekdays, every monday, every 2 weeks, every month on the 1st, yearly, every 3 days after done"
        onBlur={(e) => {
          const v = e.target.value.trim();
          if (!v) setCustom(false);
          if (v !== value) onChange(v || null);
        }}
        onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
      />
    );
  return (
    <select
      value={preset ? preset[0] : value ? "__custom" : ""}
      onChange={(e) => {
        if (e.target.value === "__custom") setCustom(true);
        else onChange(e.target.value || null);
      }}
    >
      {REPEATS.map(([v, label]) => (
        <option key={v} value={v}>
          {label}
        </option>
      ))}
      {value && !preset && <option value="__current">{value}</option>}
      <option value="__custom">Custom…</option>
    </select>
  );
}

function FieldInput({ def, value, onChange }: { def: FieldDef; value: string | number | boolean | undefined; onChange: (v: string | number | boolean | null) => void }) {
  if (def.type === "checkbox")
    return <input type="checkbox" className="field-check" checked={!!value} onChange={(e) => onChange(e.target.checked)} />;
  if (def.type === "select")
    return (
      <select value={String(value ?? "")} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">—</option>
        {(def.options ?? []).map((o) => (
          <option key={o}>{o}</option>
        ))}
      </select>
    );
  return (
    <input
      type={def.type === "number" ? "number" : def.type === "date" ? "date" : "text"}
      defaultValue={value === undefined ? "" : String(value)}
      key={String(value)}
      onBlur={(e) => {
        const v = e.target.value;
        if (v !== String(value ?? "")) onChange(v === "" ? null : v);
      }}
    />
  );
}

const RELATION_OPTIONS: [RelationKind, string][] = [
  ["blocked_by", "is blocked by"],
  ["blocks", "blocks"],
  ["relates", "relates to"],
  ["duplicates", "duplicates"],
  ["duplicated_by", "is duplicated by"],
];

function Relations({ api, task, openTask, onError, reload }: { api: Api; task: TaskDetail; openTask: (k: string) => void; onError: (e: unknown) => void; reload: () => Promise<void> }) {
  const [kind, setKind] = useState<RelationKind>("blocked_by");
  const [other, setOther] = useState("");
  const [reason, setReason] = useState<string | null>(null);
  const setBlocked = async (value: string) => {
    try {
      await api.updateTask(task.key, { blocked_reason: value });
      setReason(null);
      void reload();
    } catch (e) {
      onError(e);
    }
  };
  return (
    <section className="drawer-section">
      <h3 className="label">Linked tasks {task.blocked && <span className="blocked-mark">Blocked</span>}</h3>
      {task.blocked_reason ? (
        <p className="blocked-reason">
          <Icon name="block" size={12} /> Blocked: {task.blocked_reason}{" "}
          <button className="link small" onClick={() => void setBlocked("")}>
            Unblock
          </button>
        </p>
      ) : reason === null ? (
        <button className="link small" onClick={() => setReason("")}>
          Mark blocked…
        </button>
      ) : (
        <form
          className="inline-add"
          onSubmit={(e) => {
            e.preventDefault();
            if (reason.trim()) void setBlocked(reason.trim());
          }}
        >
          <input autoFocus maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setReason(null)} placeholder="What is it waiting on?" aria-label="What is it waiting on?" />
        </form>
      )}
      {task.relations.length > 0 && (
        <ul className="subtasks">
          {task.relations.map((r) => (
            <li key={r.id} className={r.task.done_at ? "done" : ""}>
              <span className="muted small rel-name">{r.relation}</span>
              <button className="link" onClick={() => openTask(r.task.key)}>
                <span className="task-key">{r.task.key}</span> {r.task.title}
              </button>
              <button
                className="link small"
                aria-label={`Remove the link to ${r.task.key}`}
                onClick={async () => {
                  try {
                    await api.deleteRelation(task.key, r.id);
                    void reload();
                  } catch (e) {
                    onError(e);
                  }
                }}
              >
                <Icon name="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="inline-add rel-add"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!other.trim()) return;
          try {
            await api.addRelation(task.key, kind, other.trim().toUpperCase());
            setOther("");
            void reload();
          } catch (err) {
            onError(err);
          }
        }}
      >
        <select value={kind} onChange={(e) => setKind(e.target.value as RelationKind)} aria-label="Kind of link">
          {RELATION_OPTIONS.map(([v, label]) => (
            <option key={v} value={v}>
              This task {label}
            </option>
          ))}
        </select>
        <input value={other} onChange={(e) => setOther(e.target.value)} placeholder="Task key, like WEB-12" aria-label="Other task" />
      </form>
    </section>
  );
}

const DEFAULT_TITLES = new Set(["Document", "Spreadsheet", "Presentation"]);

/** The item's current name from its app; a title typed when linking stays in front of it. */
function linkTitle(l: Link) {
  if (!l.live_title || l.live_title === l.title) return l.title;
  return DEFAULT_TITLES.has(l.title) || l.title === l.url.slice(0, 200) ? l.live_title : `${l.title} · ${l.live_title}`;
}

function Pages({ task, save }: { task: TaskDetail; save: (f: Partial<Task>) => Promise<void> }) {
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  return (
    <section className="drawer-section">
      <h3 className="label">Documents and links</h3>
      {task.links.length > 0 && (
        <ul className="subtasks">
          {task.links.map((l, i) => (
            <li key={i}>
              <a className={`link page-link${l.missing ? " missing" : ""}`} href={l.url} target="_blank" rel="noopener noreferrer" title={l.url}>
                <Icon name={LINK_ICONS[l.kind]} size={14} /> {linkTitle(l)}
              </a>
              {l.missing && <span className="muted small">deleted</span>}
              <button className="link small" aria-label={`Remove ${l.title}`} onClick={() => void save({ links: task.links.filter((_, j) => j !== i) })}>
                <Icon name="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="inline-add page-add"
        onSubmit={(e) => {
          e.preventDefault();
          if (!url.trim()) return;
          void save({ links: [...task.links, { url: url.trim(), title: title.trim() }] as never });
          setUrl("");
          setTitle("");
        }}
      >
        <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="Paste a link to a doc, sheet, deck or page" aria-label="Link address" />
        {url && <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Title (optional)" aria-label="Link title" />}
        {url && (
          <button className="secondary" type="submit">
            Add
          </button>
        )}
      </form>
    </section>
  );
}

/** "Schedule": a time block for this task, on your day plan here and on your calendar in
 * Calendar, where dragging it moves it here too (AMY-265). */
function ScheduleBlock({ api, taskKey, onError }: { api: Api; taskKey: string; onError: (e: unknown) => void }) {
  const [open, setOpen] = useState(false);
  const [day, setDay] = useState(localToday());
  const [at, setAt] = useState("09:00");
  const [minutes, setMinutes] = useState(60);
  const [done, setDone] = useState("");
  if (!open)
    return (
      <section className="drawer-section schedule-block">
        <button className="secondary small" onClick={() => setOpen(true)} title="Set aside time for this task on your day plan and calendar">
          <Icon name="timer" size={14} /> Schedule
        </button>
        {done && <span className="muted small"> {done}</span>}
      </section>
    );
  return (
    <section className="drawer-section schedule-block">
      <form
        className="inline-add"
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            await api.addBlock({ day, task: taskKey, start: at, minutes });
            setDone(`Scheduled for ${day} at ${at}. It shows on your calendar too.`);
            setOpen(false);
          } catch (err) {
            onError(err);
          }
        }}
      >
        <input type="date" value={day} onChange={(e) => setDay(e.target.value)} aria-label="Day" required />
        <input type="time" value={at} onChange={(e) => setAt(e.target.value)} aria-label="Start" required />
        <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} aria-label="How long">
          {[15, 30, 45, 60, 90, 120, 180, 240].map((m) => (
            <option key={m} value={m}>
              {m < 60 ? `${m} min` : `${m / 60} h`}
            </option>
          ))}
        </select>
        <button className="primary" type="submit">
          Schedule
        </button>
        <button type="button" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </form>
    </section>
  );
}

/** Items in other apps that link to this task (AMY-264): a Calendar event, a Docs page. */
function TaskLinkedFrom({ api, taskKey, version }: { api: Api; taskKey: string; version: unknown }) {
  const load = useCallback(() => api.linkedFrom(taskKey), [api, taskKey]);
  return (
    <section className="drawer-section linked-from-section">
      <LinkedFrom load={load} refresh={version} />
    </section>
  );
}

/** Pull requests, commits and branches on GitHub that mention this task (when its project
 * says where to look). Loaded separately, so a slow GitHub never holds up the task. */
function GitHubLinksSection({ api, taskKey }: { api: Api; taskKey: string }) {
  const [links, setLinks] = useState<GitHubLinks | null>(null);
  useEffect(() => {
    let live = true;
    setLinks(null);
    api
      .taskGithub(taskKey)
      .then((l) => live && setLinks(l))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [api, taskKey]);
  if (!links || links.sources.length === 0) return null;
  const empty = !links.pulls.length && !links.commits.length && !links.branches.length;
  return (
    <section className="drawer-section">
      <h3 className="label">GitHub</h3>
      {links.error && <p className="muted small">{links.error}</p>}
      {!links.error && empty && (
        <p className="muted small">
          Nothing mentions {taskKey} yet. Put it in a branch name, commit message or pull request title to link them.
        </p>
      )}
      <ul className="subtasks gh-links">
        {links.pulls.map((p) => (
          <li key={`${p.repo}#${p.number}`}>
            <span className={`gh-state ${p.state}`}>{p.state}</span>
            <a className="link page-link" href={p.url} target="_blank" rel="noopener noreferrer">
              {p.title}
            </a>
            <span className="muted small">
              {p.repo}#{p.number}
              {p.author ? ` · ${p.author}` : ""}
            </span>
          </li>
        ))}
        {links.branches.map((b) => (
          <li key={`${b.repo}:${b.name}`}>
            <span className="gh-state branch">branch</span>
            <a className="link page-link" href={b.url} target="_blank" rel="noopener noreferrer">
              {b.name}
            </a>
            <span className="muted small">{b.repo}</span>
          </li>
        ))}
        {links.commits.map((c) => (
          <li key={c.url}>
            <code className="small">{c.sha}</code>
            <a className="link page-link" href={c.url} target="_blank" rel="noopener noreferrer">
              {c.message}
            </a>
            <span className="muted small">
              {c.author ?? ""}
              {c.date ? ` · ${c.date.slice(0, 10)}` : ""}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

const IMAGE = /^image\/(png|jpeg|gif|webp|avif)$/;

function size(n: number) {
  return n < 1024
    ? `${n} B`
    : n < 1 << 20
      ? `${Math.round(n / 1024)} KB`
      : `${(n / (1 << 20)).toFixed(1)} MB`;
}

/** Files on the task: pick, drop or paste them; images show as thumbnails. */
function Attachments({
  api,
  task,
  readOnly,
  onError,
  reload,
}: {
  api: Api;
  task: TaskDetail;
  readOnly: boolean;
  onError: (e: unknown) => void;
  reload: () => Promise<void>;
}) {
  const [uploading, setUploading] = useState(0);
  const [over, setOver] = useState(false);
  const [thumbs, setThumbs] = useState<Record<string, string>>({});

  useEffect(() => {
    let live = true;
    const made: string[] = [];
    for (const a of task.attachments) {
      if (!IMAGE.test(a.mime) || thumbs[a.id]) continue;
      api
        .attachmentBlob(task.key, a.id)
        .then((b) => {
          const url = URL.createObjectURL(b);
          made.push(url);
          if (live) setThumbs((t) => ({ ...t, [a.id]: url }));
        })
        .catch(() => undefined);
    }
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.attachments, task.key]);
  useEffect(
    () => () => Object.values(thumbs).forEach((u) => URL.revokeObjectURL(u)),
    [],
  ); // eslint-disable-line react-hooks/exhaustive-deps

  const upload = useCallback(
    async (files: File[]) => {
      if (!files.length || readOnly) return;
      setUploading((n) => n + files.length);
      try {
        for (const f of files) {
          try {
            await api.attach(task.key, f);
          } catch (e) {
            onError(e);
          } finally {
            setUploading((n) => n - 1);
          }
        }
      } finally {
        await reload();
      }
    },
    [api, task.key, readOnly, onError, reload],
  );

  useEffect(() => {
    if (readOnly) return;
    const onPaste = (e: ClipboardEvent) => {
      if (e.defaultPrevented) return;
      const files = Array.from(e.clipboardData?.files ?? []);
      if (!files.length) return;
      const t = e.target as HTMLElement | null;
      const typing =
        t &&
        (t.tagName === "INPUT" ||
          t.tagName === "TEXTAREA" ||
          t.isContentEditable);
      if (typing && e.clipboardData?.types.includes("text/plain")) return;
      e.preventDefault();
      void upload(files);
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [readOnly, upload]);

  async function open(a: Attachment, download = false) {
    try {
      const url = URL.createObjectURL(await api.attachmentBlob(task.key, a.id));
      const link = document.createElement("a");
      link.href = url;
      if (
        download ||
        !(
          IMAGE.test(a.mime) ||
          a.mime === "application/pdf" ||
          a.mime === "text/plain"
        )
      )
        link.download = a.name;
      else link.target = "_blank";
      link.rel = "noopener";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (e) {
      onError(e);
    }
  }

  async function remove(a: Attachment) {
    if (!(await confirmDialog({ title: `Remove ${a.name}?`, ok: "Remove", danger: true }))) return;
    try {
      await api.deleteAttachment(task.key, a.id);
      await reload();
    } catch (e) {
      onError(e);
    }
  }

  const images = task.attachments.filter((a) => IMAGE.test(a.mime));
  const files = task.attachments.filter((a) => !IMAGE.test(a.mime));
  return (
    <section
      className={`drawer-section attachments${over ? " drop-over" : ""}`}
      onDragOver={(e) => {
        if (readOnly || !e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        if (readOnly) return;
        e.preventDefault();
        setOver(false);
        void upload(Array.from(e.dataTransfer.files));
      }}
    >
      <div className="section-head">
        <h3 className="label">
          Attachments{" "}
          {task.attachments.length > 0 && (
            <span className="muted">{task.attachments.length}</span>
          )}
        </h3>
        {!readOnly && (
          <label className="link small attach-pick">
            <Icon name="attach" size={14} /> Add files
            <input
              type="file"
              multiple
              hidden
              onChange={(e) => {
                void upload(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
          </label>
        )}
      </div>
      {images.length > 0 && (
        <div className="thumbs">
          {images.map((a) => (
            <figure key={a.id} className="thumb">
              <button
                className="thumb-open"
                title={`${a.name} · ${size(a.size)} · ${person(a.author)}`}
                onClick={() => void open(a)}
              >
                {thumbs[a.id] ? (
                  <img src={thumbs[a.id]} alt={a.name} />
                ) : (
                  <Icon name="image" size={20} />
                )}
              </button>
              {!readOnly && (
                <button
                  className="thumb-remove"
                  aria-label={`Remove ${a.name}`}
                  onClick={() => void remove(a)}
                >
                  <Icon name="close" size={12} />
                </button>
              )}
            </figure>
          ))}
        </div>
      )}
      {files.length > 0 && (
        <ul className="subtasks">
          {files.map((a) => (
            <li key={a.id}>
              <button className="link page-link" onClick={() => void open(a)}>
                <Icon name="attach" size={14} /> {a.name}
              </button>
              <span className="muted small">
                {size(a.size)} · {ago(a.created_at)}
              </span>
              <button
                className="link small"
                aria-label={`Download ${a.name}`}
                onClick={() => void open(a, true)}
              >
                <Icon name="download" size={12} />
              </button>
              {!readOnly && (
                <button
                  className="link small"
                  aria-label={`Remove ${a.name}`}
                  onClick={() => void remove(a)}
                >
                  <Icon name="close" size={12} />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {uploading > 0 && <p className="muted small">Uploading {uploading}…</p>}
      {!readOnly && task.attachments.length === 0 && uploading === 0 && (
        <p className="muted small">Drop files here, or paste a screenshot.</p>
      )}
    </section>
  );
}

function TimeSection({ api, task, onError, reload }: { api: Api; task: TaskDetail; onError: (e: unknown) => void; reload: () => Promise<void> }) {
  const [minutes, setMinutes] = useState("");
  const [note, setNote] = useState("");
  const running = task.time_entries.find((e) => e.start !== null && e.end === null);
  const act = async (f: () => Promise<unknown>) => {
    try {
      await f();
      void reload();
    } catch (e) {
      onError(e);
    }
  };
  return (
    <section className="drawer-section">
      <div className="section-head">
        <h3 className="label">Time {task.minutes > 0 && <span className="muted">{hm(task.minutes)}</span>}</h3>
        {running ? (
          <button className="secondary" onClick={() => void act(() => api.stopTimer())}>
            <Icon name="stop" size={14} /> Stop timer
          </button>
        ) : (
          <button className="secondary" onClick={() => void act(() => api.startTimer(task.key))}>
            <Icon name="timer" size={14} /> Start timer
          </button>
        )}
      </div>
      {task.time_entries.length > 0 && (
        <ul className="time-list">
          {task.time_entries.map((e) => (
            <li key={e.id} className="small">
              <span>{e.day}</span>
              <strong>{e.end === null && e.start !== null ? "running" : hm(e.minutes ?? 0)}</strong>
              <span className="muted">{e.note || (e.start !== null ? "timer" : "")}</span>
              <span className="muted">{whoDid(e.author)}</span>
              <button className="link small" aria-label="Delete time entry" onClick={() => void act(() => api.deleteTime(task.key, e.id))}>
                <Icon name="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="inline-add time-add"
        onSubmit={(e) => {
          e.preventDefault();
          const m = parseDuration(minutes);
          if (!m) return onError(new Error('Enter time like "45", "1h 30m" or "1.5h".'));
          void act(() => api.logTime(task.key, { minutes: m, note, day: localToday() }));
          setMinutes("");
          setNote("");
        }}
      >
        <input value={minutes} onChange={(e) => setMinutes(e.target.value)} placeholder="Log time: 45, 1h 30m" aria-label="Time spent" />
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="What on (optional)" aria-label="Note" />
        <button className="secondary" type="submit" disabled={!minutes.trim()}>
          Log
        </button>
      </form>
    </section>
  );
}

/** "45" / "45m" → 45, "1h 30m" → 90, "1.5h" → 90. */
function parseDuration(text: string): number | null {
  const t = text.trim().toLowerCase();
  if (/^\d+(\.\d+)?$/.test(t)) return Number(t);
  const h = /(\d+(?:\.\d+)?)\s*h/.exec(t);
  const m = /(\d+)\s*m/.exec(t);
  const total = (h ? Number(h[1]) * 60 : 0) + (m ? Number(m[1]) : 0);
  return total > 0 ? total : null;
}

/** A habit's last 12 weeks: done, skipped and missed days (AMY-103). */
function HabitHistory({ api, taskKey }: { api: Api; taskKey: string }) {
  const [h, setH] = useState<Habit | null>(null);
  useEffect(() => {
    api.habits().then((hs) => setH(hs.find((x) => x.key === taskKey) ?? null)).catch(() => {});
  }, [api, taskKey]);
  if (!h) return null;
  const days: string[] = [];
  const end = new Date();
  for (let i = 83; i >= 0; i--) {
    const d = new Date(end);
    d.setDate(end.getDate() - i);
    days.push(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`);
  }
  return (
    <div className="prop habit-history">
      <span className="prop-label">
        Streak {h.streak} · best {h.best}
      </span>
      <div className="habit-grid" role="img" aria-label={`Last 12 weeks: ${h.done} done, ${h.skipped} skipped, ${h.missed} missed`}>
        {days.map((d) => (
          <span key={d} className={`habit-day ${h.history[d] ?? ""}`} title={`${d}: ${h.history[d] ?? "nothing"}`} />
        ))}
      </div>
    </div>
  );
}
