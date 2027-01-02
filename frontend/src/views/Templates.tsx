import { formatDateTime } from "@amy-workspaice/suite/prefs";
import { copyText } from "../components";
import { useEffect, useState } from "react";
import {
  getApiKey,
  publicForm,
  type Api,
  type FormDef,
  type FormMode,
  type FormQuestion,
  type FormReceipt,
  type FormStatus,
  type Project,
  type Question,
  type QuestionKind,
  type Task,
  type Template,
  Api as ApiClient,
} from "../api";
import { Icon } from "@amy-workspaice/suite/icons";
import { confirmDialog } from "@amy-workspaice/suite/dialog";

const KINDS: [QuestionKind, string][] = [
  ["short", "Short answer"],
  ["long", "Paragraph"],
  ["choice", "Choice"],
  ["date", "Date"],
  ["priority", "Priority"],
];
const PRIORITIES = ["urgent", "high", "medium", "low", "none"];
const MODES: [FormMode, string][] = [
  ["off", "Off"],
  ["members", "Hub members"],
  ["public", "Anyone with the link"],
];

/** "New from template" next to the board's filters: makes the task and opens it. */
export function FromTemplate({ api, project, openTask, reload, onError, version }: {
  api: Api;
  project: Project;
  openTask: (key: string) => void;
  reload: () => Promise<void> | void;
  onError: (e: unknown) => void;
  version?: number;
}) {
  const [list, setList] = useState<Template[]>([]);
  useEffect(() => {
    api.templates(project.key).then(setList).catch(() => setList([]));
  }, [api, project.key, version]);
  if (!list.length || project.role === "viewer" || project.role === "guest") return null;
  return (
    <select
      className="from-template"
      aria-label="New from template"
      value=""
      onChange={async (e) => {
        const id = e.target.value;
        if (!id) return;
        try {
          const t = await api.taskFromTemplate(id);
          await reload();
          openTask(t.key);
        } catch (err) {
          onError(err);
        }
      }}
    >
      <option value="">New from template…</option>
      {list.map((t) => (
        <option key={t.id} value={t.id}>
          {t.name}
        </option>
      ))}
    </select>
  );
}

/** Project settings: templates, each optionally an intake form. */
export function TemplatesSettings({ api, project, onError }: { api: Api; project: Project; onError: (e: unknown) => void }) {
  const [list, setList] = useState<Template[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const load = () => api.templates(project.key).then(setList).catch(onError);
  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, project.key]);

  async function add() {
    try {
      const t = await api.createTemplate(project.key, { name: "New template", defaults: { type: "task" } });
      setList((l) => [...(l ?? []), t]);
      setOpen(t.id);
    } catch (e) {
      onError(e);
    }
  }

  return (
    <section className="card setting">
      <h2>Templates and forms</h2>
      <p className="muted small">
        A template fills in a new task (type, priority, labels, assignee, checklist, description): pick it from <strong>New from
        template</strong> on the board. Give it questions and turn its <strong>form</strong> on, and people can ask for things without
        seeing the board: each answer becomes a task here, and they get a link to follow it.
      </p>
      {list === null ? (
        <p className="muted small">Loading…</p>
      ) : (
        <ul className="templates">
          {list.map((t) =>
            open === t.id ? (
              <TemplateEditor
                key={t.id}
                api={api}
                project={project}
                template={t}
                onError={onError}
                onClose={() => setOpen(null)}
                onSaved={(n) => setList((l) => (l ?? []).map((x) => (x.id === n.id ? n : x)))}
                onDeleted={() => {
                  setList((l) => (l ?? []).filter((x) => x.id !== t.id));
                  setOpen(null);
                }}
              />
            ) : (
              <li key={t.id} className="template-row">
                <button className="link" onClick={() => setOpen(t.id)}>
                  {t.name}
                </button>
                <span className="muted small">
                  {t.questions.length} question{t.questions.length === 1 ? "" : "s"}
                  {t.form !== "off" && ` · form on (${t.form === "public" ? "anyone with the link" : "hub members"})`}
                </span>
              </li>
            ),
          )}
        </ul>
      )}
      <button className="link small" onClick={() => void add()}>
        <Icon name="plus" size={14} /> Add a template
      </button>
    </section>
  );
}

function formLink(t: Template) {
  return `${location.origin}/f/${t.form_token}`;
}

function TemplateEditor({ api, project, template, onError, onClose, onSaved, onDeleted }: {
  api: Api;
  project: Project;
  template: Template;
  onError: (e: unknown) => void;
  onClose: () => void;
  onSaved: (t: Template) => void;
  onDeleted: () => void;
}) {
  const [t, setT] = useState<Template>(template);
  const [labels, setLabels] = useState((template.defaults.labels ?? []).join(", "));
  const [checklist, setChecklist] = useState((template.defaults.checklist ?? []).map((c) => c.text).join("\n"));
  const [saved, setSaved] = useState(false);
  const [epics, setEpics] = useState<Task[]>([]);
  useEffect(() => {
    api.tasks({ project: project.key, include_done: false }).then((ts) => setEpics(ts.filter((x) => x.type === "epic"))).catch(() => {});
  }, [api, project.key]);
  const d = t.defaults;
  const setD = (patch: Partial<Template["defaults"]>) => setT((x) => ({ ...x, defaults: { ...x.defaults, ...patch } }));
  const setQ = (i: number, patch: Partial<Question>) => setT((x) => ({ ...x, questions: x.questions.map((q, j) => (j === i ? { ...q, ...patch } : q)) }));
  const targets: [string, string][] = [
    ["description", "Description"],
    ["title", "Title"],
    ["due", "Due date"],
    ["priority", "Priority"],
    ["label", "A label"],
    ...(project.fields ?? []).map((f) => [`field:${f.id}`, f.name] as [string, string]),
  ];

  async function save(extra: Partial<Template> & { new_link?: boolean } = {}) {
    try {
      const defaults = {
        ...d,
        labels: labels.split(",").map((x) => x.trim()).filter(Boolean),
        checklist: checklist.split("\n").map((x) => x.trim()).filter(Boolean).map((text) => ({ text, done: false })),
      };
      const n = await api.updateTemplate(t.id, { name: t.name, intro: t.intro, defaults, questions: t.questions, form: t.form, ...extra });
      setT(n);
      onSaved(n);
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (e) {
      onError(e);
    }
  }

  return (
    <li className="template-edit">
      <div className="template-grid">
        <label className="field">
          <span className="field-label">Name</span>
          <input value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} />
        </label>
        <label className="field">
          <span className="field-label">Task title</span>
          <input value={d.title ?? ""} placeholder={t.name} onChange={(e) => setD({ title: e.target.value })} />
        </label>
        <label className="field">
          <span className="field-label">Type</span>
          <select value={d.type ?? "task"} onChange={(e) => setD({ type: e.target.value as never })}>
            {["task", "bug", "story", "epic", "milestone"].map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field-label">Priority</span>
          <select value={d.priority ?? "none"} onChange={(e) => setD({ priority: e.target.value as never })}>
            {PRIORITIES.map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field-label">Status</span>
          <select value={d.status ?? project.statuses[0]?.id} onChange={(e) => setD({ status: e.target.value })}>
            {project.statuses.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field-label">Assignee</span>
          <input value={d.assignee ?? ""} placeholder="Nobody" onChange={(e) => setD({ assignee: e.target.value })} />
        </label>
        <label className="field">
          <span className="field-label">Files under (epic)</span>
          <select value={d.parent_id ?? ""} onChange={(e) => setD({ parent_id: e.target.value || null })}>
            <option value="">No epic</option>
            {epics.map((x) => (
              <option key={x.id} value={x.id}>
                {x.key} {x.title}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field-label">Labels</span>
          <input value={labels} placeholder="bug, customer" onChange={(e) => setLabels(e.target.value)} />
        </label>
      </div>
      <label className="field">
        <span className="field-label">Description</span>
        <textarea rows={3} value={d.description ?? ""} onChange={(e) => setD({ description: e.target.value })} />
      </label>
      <label className="field">
        <span className="field-label">Checklist (one item per line)</span>
        <textarea rows={3} value={checklist} onChange={(e) => setChecklist(e.target.value)} />
      </label>

      <h3 className="label">Questions</h3>
      <p className="muted small">Asked on the form (and optional when making a task from the template). Each answer goes where you say.</p>
      <ul className="questions">
        {t.questions.map((q, i) => (
          <li key={i} className="question-edit">
            <input value={q.label} placeholder="Question" aria-label="Question" onChange={(e) => setQ(i, { label: e.target.value })} />
            <select value={q.kind} aria-label="Answer type" onChange={(e) => setQ(i, { kind: e.target.value as QuestionKind })}>
              {KINDS.map(([k, n]) => (
                <option key={k} value={k}>
                  {n}
                </option>
              ))}
            </select>
            <select value={q.to} aria-label="Goes to" onChange={(e) => setQ(i, { to: e.target.value })}>
              {targets.map(([k, n]) => (
                <option key={k} value={k}>
                  → {n}
                </option>
              ))}
            </select>
            <label className="toggle small">
              <input type="checkbox" checked={!!q.required || q.to === "title"} disabled={q.to === "title"} onChange={(e) => setQ(i, { required: e.target.checked })} /> Required
            </label>
            <button className="link danger small" aria-label={`Remove ${q.label}`} onClick={() => setT((x) => ({ ...x, questions: x.questions.filter((_, j) => j !== i) }))}>
              <Icon name="close" size={12} />
            </button>
            {q.kind === "choice" && (
              <input
                className="question-options"
                value={(q.options ?? []).join(", ")}
                placeholder="Choices, separated by commas"
                aria-label="Choices"
                onChange={(e) => setQ(i, { options: e.target.value.split(",").map((o) => o.trimStart()) })}
              />
            )}
          </li>
        ))}
      </ul>
      <button className="link small" onClick={() => setT((x) => ({ ...x, questions: [...x.questions, { label: "", kind: "short", to: x.questions.some((q) => q.to === "title") ? "description" : "title" }] }))}>
        <Icon name="plus" size={14} /> Add a question
      </button>

      <h3 className="label">Form</h3>
      <div className="segmented small" role="group" aria-label="Who can answer the form">
        {MODES.map(([m, n]) => (
          <button key={m} className={t.form === m ? "active" : ""} onClick={() => setT({ ...t, form: m })}>
            {n}
          </button>
        ))}
      </div>
      {t.form !== "off" && (
        <>
          <label className="field">
            <span className="field-label">Introduction (shown at the top of the form)</span>
            <textarea rows={2} value={t.intro} onChange={(e) => setT({ ...t, intro: e.target.value })} />
          </label>
          {template.form !== "off" ? (
            <p className="small form-link">
              <code>{formLink(t)}</code>{" "}
              <button className="link small" onClick={() => void copyText(formLink(t))}>
                Copy link
              </button>{" "}
              <button className="link small" onClick={async () => (await confirmDialog({ title: "Make a new link?", text: "The old one stops working.", ok: "New link" })) && void save({ new_link: true })}>
                New link
              </button>
            </p>
          ) : (
            <p className="muted small">Save to get the form's link.</p>
          )}
          <p className="muted small">
            Each request becomes a {d.type ?? "task"} in {project.key}
            {d.parent_id ? ` under ${epics.find((x) => x.id === d.parent_id)?.key ?? "its epic"}` : ""}
            {labels.trim() ? `, labelled ${labels}` : ""}
            {d.assignee ? `, assigned to ${d.assignee}` : ""}. See them all on the <a href="/forms">Forms</a> page.
          </p>
          {!t.questions.some((q) => q.to === "title") && <p className="muted small">Tip: make one question go to the title, or every task is called "{d.title || t.name}".</p>}
        </>
      )}

      <div className="head-actions">
        <button className="primary" onClick={() => void save()}>
          {saved ? "Saved" : "Save template"}
        </button>
        <button className="secondary" onClick={onClose}>
          Close
        </button>
        <button
          className="secondary danger"
          onClick={async () => {
            if (!(await confirmDialog({ title: `Delete the template ${t.name}?`, text: "Its form stops working; tasks made from it stay.", ok: "Delete", danger: true }))) return;
            try {
              await api.deleteTemplate(t.id);
              onDeleted();
            } catch (e) {
              onError(e);
            }
          }}
        >
          Delete
        </button>
      </div>
    </li>
  );
}

/** /f/<token> (a form) and /f/<token>/s/<secret> (where a request is now). Works signed out. */
export function FormPage({ path }: { path: string }) {
  const m = /^\/f\/([\w-]+)(?:\/s\/([\w-]+))?/.exec(path);
  if (!m) return null;
  return (
    <div className="form-page">
      <div className="form-card">{m[2] ? <FormStatusView token={m[1]} secret={m[2]} /> : <FormFill token={m[1]} />}</div>
      <p className="muted small form-foot">Amy-WorkspAIce Tasks</p>
    </div>
  );
}

function FormFill({ token }: { token: string }) {
  const key = getApiKey();
  const api = key ? new ApiClient(key) : null;
  const [form, setForm] = useState<FormDef | null>(null);
  const [error, setError] = useState("");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [name, setName] = useState("");
  const [website, setWebsite] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<FormReceipt | null>(null);
  const [signedIn, setSignedIn] = useState(false);

  useEffect(() => {
    const viaAccount = api ? api.memberForm(token).then((f) => (setSignedIn(true), f)) : Promise.reject(new Error());
    viaAccount
      .catch(() => publicForm<FormDef>(token))
      .then(setForm)
      .catch((e) => setError(e instanceof Error && e.message !== "Something went wrong" ? e.message : "This form isn't available."));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      setDone(signedIn && api ? await api.answerMemberForm(token, answers) : await publicForm<FormReceipt>(token, { answers, name, website }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <>
        <h1>Thanks, it's in</h1>
        <p>
          Your request is <strong>{done.key}</strong>: {done.title}.
        </p>
        <p className="small">
          Follow it here (keep this link; it's only for you):{" "}
          <a className="link" href={done.status_url}>
            {location.origin}
            {done.status_url}
          </a>
        </p>
        <button className="secondary" onClick={() => (setDone(null), setAnswers({}))}>
          Send another
        </button>
      </>
    );
  }
  if (!form) return error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>;
  return (
    <form onSubmit={(e) => void submit(e)}>
      <p className="muted small">{form.project}</p>
      <h1>{form.name}</h1>
      {form.intro && <p className="form-intro">{form.intro}</p>}
      {form.questions.map((q) => (
        <FormField key={q.id} q={q} value={answers[q.id] ?? ""} onChange={(v) => setAnswers((a) => ({ ...a, [q.id]: v }))} />
      ))}
      {!signedIn && (
        <label className="field">
          <span className="field-label">Your name (optional)</span>
          <input value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
        </label>
      )}
      <input className="hp" tabIndex={-1} autoComplete="off" aria-hidden="true" value={website} onChange={(e) => setWebsite(e.target.value)} name="website" />
      {error && <p className="error small">{error}</p>}
      <button className="primary" type="submit" disabled={busy}>
        {busy ? "Sending…" : "Send"}
      </button>
    </form>
  );
}

function FormField({ q, value, onChange }: { q: FormQuestion; value: string; onChange: (v: string) => void }) {
  const label = (
    <span className="field-label">
      {q.label}
      {q.required && <span className="required"> *</span>}
    </span>
  );
  return (
    <label className="field">
      {label}
      {q.kind === "long" ? (
        <textarea rows={4} required={q.required} value={value} onChange={(e) => onChange(e.target.value)} />
      ) : q.kind === "choice" ? (
        <select required={q.required} value={value} onChange={(e) => onChange(e.target.value)}>
          <option value="">Choose…</option>
          {(q.options ?? []).map((o) => (
            <option key={o}>{o}</option>
          ))}
        </select>
      ) : q.kind === "priority" ? (
        <select required={q.required} value={value} onChange={(e) => onChange(e.target.value)}>
          <option value="">Choose…</option>
          {PRIORITIES.map((o) => (
            <option key={o} value={o}>
              {o === "none" ? "Not urgent" : o[0].toUpperCase() + o.slice(1)}
            </option>
          ))}
        </select>
      ) : (
        <input type={q.kind === "date" ? "date" : "text"} required={q.required} value={value} onChange={(e) => onChange(e.target.value)} />
      )}
      {q.help && <span className="muted small">{q.help}</span>}
    </label>
  );
}

function FormStatusView({ token, secret }: { token: string; secret: string }) {
  const [s, setS] = useState<FormStatus | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    publicForm<FormStatus>(`${token}/status/${secret}`).then(setS).catch(() => setError("We couldn't find that request."));
  }, [token, secret]);
  if (error) return <p className="error">{error}</p>;
  if (!s) return <p className="muted">Loading…</p>;
  if (s.gone) return <p>This request was removed.</p>;
  return (
    <>
      <p className="muted small">{s.project}</p>
      <h1>
        {s.key}: {s.title}
      </h1>
      <p>
        Status: <strong className={s.done ? "status-done" : ""}>{s.status}</strong>
        {s.done && " (finished)"}
      </p>
      {s.updated_at && <p className="muted small">Last changed {formatDateTime(s.updated_at)}</p>}
    </>
  );
}
