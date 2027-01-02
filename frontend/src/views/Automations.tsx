import { useCallback, useEffect, useState } from "react";
import type { Api, Automation, AutomationAction, AutomationInput, AutomationPreset, AutomationRun, Priority, Project } from "../api";
import { PRIORITIES } from "../components";
import { Icon } from "@amy-workspaice/suite/icons";

const TRIGGERS: [AutomationInput["trigger"]["on"], string][] = [
  ["status", "A task moves to"],
  ["created", "A task is created"],
  ["completed", "A task is completed"],
  ["overdue", "A task passes its due date"],
  ["due_soon", "A task's due date is near"],
  ["assigned", "A task is assigned"],
  ["unassigned", "A task is unassigned"],
  ["commented", "Someone comments"],
  ["labeled", "A label is added"],
  ["subtasks_done", "All of a task's subtasks are done"],
];

const ACTIONS: [AutomationAction["do"], string][] = [
  ["assign", "Assign to"],
  ["label", "Add label"],
  ["move", "Move to"],
  ["priority", "Set priority"],
  ["comment", "Comment"],
  ["follow_up", "Create a follow-up task"],
];

const blankAction = (): AutomationAction => ({ do: "assign", value: "" });

/** Project settings: "when this happens to a task, do that" rules (AMY-111). */
export function AutomationsSettings({ api, project, onError }: { api: Api; project: Project; onError: (e: unknown) => void }) {
  const [rules, setRules] = useState<Automation[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [log, setLog] = useState<{ id: string; runs: AutomationRun[] } | null>(null);
  const [presets, setPresets] = useState<AutomationPreset[]>([]);
  const [preview, setPreview] = useState<{ id: string; count: number; keys: string[] } | null>(null);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    api.automationPresets(project.key).then(setPresets).catch(() => setPresets([]));
  }, [api, project.key]);
  const unused = presets.filter((p) => !(rules ?? []).some((r) => r.name === p.name));
  const load = useCallback(() => api.automations(project.key).then(setRules).catch(onError), [api, project.key, onError]);
  useEffect(() => {
    void load();
  }, [load]);

  async function act(fn: () => Promise<unknown>) {
    try {
      await fn();
      await load();
    } catch (e) {
      onError(e);
    }
  }

  return (
    <section className="card setting automations">
      <h2>Automations</h2>
      <p className="muted small">
        When something happens to a task, do something for you: assign it, label it, move it, comment, or add a follow-up. Changes made by
        automations never start other automations. Only the project's owner or an admin can change them.
      </p>
      {rules === null ? (
        <p className="muted small">Loading…</p>
      ) : (
        <ul className="automation-list">
          {rules.map((r) => (
            <li key={r.id} className={r.enabled ? "" : "off"}>
              <label className="toggle small" title={r.enabled ? "On" : "Off"}>
                <input type="checkbox" checked={r.enabled} aria-label={`${r.name}: ${r.enabled ? "on" : "off"}`} onChange={(e) => void act(() => api.updateAutomation(r.id, { enabled: e.target.checked }))} />
              </label>
              <span className="automation-name">{r.name}</span>
              <span className="muted small">
                {r.runs === 0 ? "Hasn't run yet" : `Ran ${r.runs} ${r.runs === 1 ? "time" : "times"}`}
                {r.last_run_at ? `, last ${new Date(r.last_run_at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : ""}
              </span>
              <button
                className="link small"
                onClick={async () => {
                  if (log?.id === r.id) return setLog(null);
                  try {
                    setLog({ id: r.id, runs: await api.automationRuns(r.id) });
                  } catch (e) {
                    onError(e);
                  }
                }}
              >
                {log?.id === r.id ? "Hide log" : "Log"}
              </button>
              <button
                className="link small"
                title="Run this on the tasks that already match it"
                onClick={async () => {
                  try {
                    const got = await api.runAutomation(r.id, true);
                    setPreview({ id: r.id, count: got.count, keys: got.keys });
                  } catch (e) {
                    onError(e);
                  }
                }}
              >
                Run on existing
              </button>
              <button className="link danger" aria-label={`Delete ${r.name}`} title="Delete" onClick={() => void act(() => api.deleteAutomation(r.id))}>
                <Icon name="close" size={14} />
              </button>
              {preview?.id === r.id && (
                <div className="automation-preview">
                  {preview.count === 0 ? (
                    <span className="small">No tasks match it right now.</span>
                  ) : (
                    <span className="small">
                      {preview.count} task{preview.count === 1 ? "" : "s"} match{preview.count === 1 ? "es" : ""}: {preview.keys.slice(0, 8).join(", ")}
                      {preview.count > 8 ? "…" : ""}
                    </span>
                  )}
                  {preview.count > 0 && (
                    <button
                      className="primary small"
                      onClick={() =>
                        void act(async () => {
                          const got = await api.runAutomation(r.id, false);
                          setPreview(null);
                          setNotice(`Ran “${r.name}” on ${got.count} task${got.count === 1 ? "" : "s"}.`);
                        })
                      }
                    >
                      Run on {preview.count}
                    </button>
                  )}
                  <button className="link small" onClick={() => setPreview(null)}>
                    Cancel
                  </button>
                </div>
              )}
              {log?.id === r.id && (
                <ul className="automation-log">
                  {log.runs.length === 0 && <li className="muted small">Nothing yet.</li>}
                  {log.runs.map((run, i) => (
                    <li key={i} className={run.ok ? "" : "failed"}>
                      <span className="task-key">{run.task_key}</span> <span className="small">{run.message}</span>{" "}
                      <span className="muted small">{new Date(run.at * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</span>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
          {rules.length === 0 && !adding && <li className="muted small">No automations yet.</li>}
        </ul>
      )}
      {notice && (
        <p className="small" role="status">
          {notice}
        </p>
      )}
      {!adding && unused.length > 0 && (
        <div className="automation-presets">
          <span className="muted small">Start from:</span>
          {unused.map((p) => (
            <button key={p.id} className="chip" onClick={() => void act(() => api.createAutomation(project.key, { name: p.name, trigger: p.trigger, conditions: p.conditions, actions: p.actions }))}>
              <Icon name="plus" size={12} /> {p.name}
            </button>
          ))}
        </div>
      )}
      {adding ? (
        <NewAutomation
          project={project}
          onCancel={() => setAdding(false)}
          onSave={(body) =>
            act(async () => {
              await api.createAutomation(project.key, body);
              setAdding(false);
            })
          }
        />
      ) : (
        <button className="link small" onClick={() => setAdding(true)}>
          <Icon name="plus" size={14} /> Add an automation
        </button>
      )}
    </section>
  );
}

function NewAutomation({ project, onSave, onCancel }: { project: Project; onSave: (b: AutomationInput) => Promise<void>; onCancel: () => void }) {
  const [on, setOn] = useState<AutomationInput["trigger"]["on"]>("status");
  const [status, setStatus] = useState(project.statuses[1]?.id ?? project.statuses[0].id);
  const [fromForm, setFromForm] = useState(false);
  const [label, setLabel] = useState("");
  const [titleHas, setTitleHas] = useState("");
  const [days, setDays] = useState(1);
  const [to, setTo] = useState("");
  const [onLabel, setOnLabel] = useState("");
  const [assignee, setAssignee] = useState("");
  const [field, setField] = useState("");
  const [fieldValue, setFieldValue] = useState("");
  const fields = project.fields ?? [];
  const [actions, setActions] = useState<AutomationAction[]>([blankAction()]);
  const [busy, setBusy] = useState(false);
  const setAction = (i: number, patch: Partial<AutomationAction>) => setActions((xs) => xs.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const ready = actions.every((a) => a.do === "assign" || a.value.trim());

  return (
    <form
      className="automation-form"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!ready) return;
        setBusy(true);
        await onSave({
          trigger: {
            on,
            ...(on === "status" ? { status } : {}),
            ...(on === "created" && fromForm ? { from_form: true } : {}),
            ...(on === "due_soon" ? { days } : {}),
            ...(on === "assigned" && to.trim() ? { to: to.trim() } : {}),
            ...(on === "labeled" && onLabel.trim() ? { label: onLabel.trim() } : {}),
          },
          conditions: {
            ...(label.trim() ? { label: label.trim() } : {}),
            ...(titleHas.trim() ? { title_has: titleHas.trim() } : {}),
            ...(assignee.trim() ? { assignee: assignee.trim() === "nobody" ? "" : assignee.trim() } : {}),
            ...(field ? { field, field_value: fieldValue.trim() } : {}),
          },
          actions: actions.map((a) => ({ ...a, value: a.value.trim() })),
        });
        setBusy(false);
      }}
    >
      <div className="automation-row">
        <strong className="small">When</strong>
        <select value={on} onChange={(e) => setOn(e.target.value as AutomationInput["trigger"]["on"])} aria-label="When">
          {TRIGGERS.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        {on === "status" && (
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
            {project.statuses.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        )}
        {on === "due_soon" && (
          <label className="small">
            <input type="number" min={0} max={60} value={days} onChange={(e) => setDays(Math.max(0, Math.min(60, Number(e.target.value) || 0)))} aria-label="Days before due" style={{ width: 60 }} /> day(s) before
          </label>
        )}
        {on === "assigned" && <input value={to} onChange={(e) => setTo(e.target.value)} placeholder="to (anyone if blank)" aria-label="Assigned to" />}
        {on === "labeled" && <input value={onLabel} onChange={(e) => setOnLabel(e.target.value)} placeholder="label (any if blank)" aria-label="Which label" />}
        {on === "created" && (
          <label className="toggle small">
            <input type="checkbox" checked={fromForm} onChange={(e) => setFromForm(e.target.checked)} /> only from a form
          </label>
        )}
      </div>
      <div className="automation-row">
        <strong className="small">Only if</strong>
        <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="it has label (optional)" aria-label="Only if it has this label" />
        <input value={titleHas} onChange={(e) => setTitleHas(e.target.value)} placeholder="its title contains (optional)" aria-label="Only if its title contains" />
        <input value={assignee} onChange={(e) => setAssignee(e.target.value)} placeholder="assigned to (or nobody)" aria-label="Only if assigned to" />
        {fields.length > 0 && (
          <>
            <select value={field} onChange={(e) => setField(e.target.value)} aria-label="Only if a field">
              <option value="">any field value</option>
              {fields.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name} is
                </option>
              ))}
            </select>
            {field && <input value={fieldValue} onChange={(e) => setFieldValue(e.target.value)} placeholder="value" aria-label="Field value" />}
          </>
        )}
      </div>
      {actions.map((a, i) => (
        <div key={i} className="automation-row">
          <strong className="small">{i === 0 ? "Then" : "And"}</strong>
          <select value={a.do} onChange={(e) => setAction(i, { do: e.target.value as AutomationAction["do"], value: e.target.value === "move" ? project.statuses[0].id : e.target.value === "priority" ? "high" : "" })} aria-label="Do">
            {ACTIONS.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
          <ActionValue project={project} action={a} onChange={(value) => setAction(i, { value })} />
          {actions.length > 1 && (
            <button type="button" className="link danger" aria-label="Remove this step" onClick={() => setActions((xs) => xs.filter((_, j) => j !== i))}>
              <Icon name="close" size={14} />
            </button>
          )}
        </div>
      ))}
      <div className="automation-row">
        {actions.length < 5 && (
          <button type="button" className="link small" onClick={() => setActions((xs) => [...xs, blankAction()])}>
            <Icon name="plus" size={14} /> Another step
          </button>
        )}
        <span className="spacer" />
        <button type="button" className="link" onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className="primary" disabled={busy || !ready}>
          Save automation
        </button>
      </div>
    </form>
  );
}

function ActionValue({ project, action, onChange }: { project: Project; action: AutomationAction; onChange: (v: string) => void }) {
  if (action.do === "move")
    return (
      <select value={action.value} onChange={(e) => onChange(e.target.value)} aria-label="Status">
        {project.statuses.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </select>
    );
  if (action.do === "priority")
    return (
      <select value={action.value} onChange={(e) => onChange(e.target.value as Priority)} aria-label="Priority">
        {PRIORITIES.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </select>
    );
  const placeholder = { assign: "username, or me (blank unassigns)", label: "label", comment: "what to say", follow_up: "the new task's title" }[action.do];
  return <input value={action.value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-label={placeholder} maxLength={action.do === "comment" ? 2000 : 300} />;
}
