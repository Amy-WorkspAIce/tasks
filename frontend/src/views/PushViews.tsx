import { currentPrefs, formatDate, formatTime } from "@amy-workspaice/suite/prefs";
import { copyText } from "../components";
import { useCallback, useEffect, useRef, useState } from "react";
import { ago, isMe, whoDid, type Api, type AppNotification, type Delivery, type Project, type PushEvent, type Webhook } from "../api";
import { Icon } from "@amy-workspaice/suite/icons";
import { confirmDialog } from "@amy-workspaice/suite/dialog";

/** One line describing an event: "Amy moved WEB-3 to In review", or for a list "Sam finished "Milk" in Groceries". */
export function describe(e: PushEvent): string {
  const who = whoDid(e.by);
  const key = e.task?.project_kind === "list" && e.task.project_name ? `"${e.task.title}" in ${e.task.project_name}` : (e.task?.key ?? "");
  const change = (f: string) => e.changes.find((c) => c.field === f);
  const t = new Set(e.types);
  if (t.has("task.created")) return `${who} created ${key}`;
  if (t.has("task.completed")) return `${who} finished ${key}`;
  if (t.has("task.reopened")) return `${who} reopened ${key}`;
  if (t.has("task.status_changed")) return `${who} moved ${key} to ${e.task?.status_name}`;
  if (t.has("task.assigned")) {
    const to = change("assignee")?.new as string | null;
    return to ? `${who} assigned ${key} to ${isMe(to) ? "you" : to === "amy" ? "Amy" : to}` : `${who} unassigned ${key}`;
  }
  if (t.has("task.commented")) return `${who} commented on ${key}`;
  if (t.has("task.linked")) return `${who} linked ${key} (${e.link?.relation ?? ""} ${e.link?.other ?? ""})`;
  if (t.has("task.unlinked")) return `${who} unlinked ${key} from ${e.link?.other ?? ""}`;
  if (t.has("task.time_logged")) return `${who} logged ${e.minutes ?? 0} min on ${key}`;
  if (t.has("task.moved")) return `${who} reordered ${key}`;
  if (t.has("task.deleted")) return `${who} deleted ${key}`;
  if (t.has("task.restored")) return `${who} restored ${key}`;
  if (t.has("task.reminder")) return `Reminder for ${key}`;
  if (e.kind === "task") return `${who} changed ${e.changes.map((c) => c.field.replace("_id", "").replace("_", " ")).join(", ") || "something on"} ${key}`;
  const [, verb] = e.type.split(".");
  if (e.kind === "sprint") return `${who} ${verb} ${e.sprint?.name ?? "a sprint"}`;
  if (e.kind === "note") return `${who} ${verb} the note ${e.note?.title ?? ""}`;
  if (e.kind === "project") return `${who} ${verb} ${e.project?.name ?? "a project"}`;
  return `${who}: ${e.type}`;
}

/** Everything that happened, newest first, across projects or in one. */
export function ActivityView({ api, projects, openTask, onError, version }: {
  api: Api;
  projects: Project[];
  openTask: (key: string) => void;
  onError: (e: unknown) => void;
  version: number;
}) {
  const [project, setProject] = useState("");
  const [events, setEvents] = useState<PushEvent[] | null>(null);
  const [more, setMore] = useState(false);

  const load = useCallback(
    async (before?: number) => {
      try {
        const r = await api.activity({ project: project || undefined, before, limit: 50 });
        setEvents((cur) => (before && cur ? [...cur, ...r.events] : r.events));
        setMore(r.events.length === 50);
      } catch (e) {
        onError(e);
      }
    },
    [api, project, onError],
  );

  useEffect(() => {
    void load();
  }, [load, version]);

  const days: [string, PushEvent[]][] = [];
  for (const e of events ?? []) {
    const day = formatDate(new Date(e.at), currentPrefs(), { weekday: "long", day: "numeric", month: "long" });
    if (!days.length || days[days.length - 1][0] !== day) days.push([day, []]);
    days[days.length - 1][1].push(e);
  }

  return (
    <div className="page">
      <div className="section-head">
        <div>
          <h1>Activity</h1>
          <p className="muted small">Everything that changed, by you, Amy or anything connected. Kept for 30 days.</p>
        </div>
        <select value={project} onChange={(e) => setProject(e.target.value)} aria-label="Project">
          <option value="">All projects</option>
          {projects.map((p) => (
            <option key={p.id} value={p.key}>
              {p.name}
            </option>
          ))}
        </select>
      </div>
      {events === null ? (
        <p className="muted">Loading…</p>
      ) : events.length === 0 ? (
        <p className="muted">Nothing yet.</p>
      ) : (
        days.map(([day, items]) => (
          <section key={day} className="task-group">
            <h2 className="label">{day}</h2>
            <ul className="activity-feed">
              {items.map((e) => (
                <li key={e.id} className={e.by === "amy" ? "by-amy" : ""}>
                  <span className="muted small feed-time">{formatTime(new Date(e.at))}</span>
                  <span className="feed-text">
                    {e.task ? (
                      <button className="link" onClick={() => openTask(e.task!.key)}>
                        {describe(e)}
                      </button>
                    ) : (
                      describe(e)
                    )}
                    {e.task && e.task.project_kind !== "list" && <span className="muted small"> · {e.task.title}</span>}
                    {e.comment && <span className="feed-quote small">{e.comment.body.slice(0, 200)}</span>}
                  </span>
                  <span className="chip small">{e.type}</span>
                </li>
              ))}
            </ul>
          </section>
        ))
      )}
      {more && events && (
        <button className="secondary" onClick={() => void load(events[events.length - 1].id)}>
          Show older
        </button>
      )}
    </div>
  );
}

/** The bell: unread notifications about watched tasks and projects. */
export function NotificationBell({ api, openTask, version }: { api: Api; openTask: (key: string) => void; version: number }) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AppNotification[]>([]);
  const [unread, setUnread] = useState(0);
  const ref = useRef<HTMLDivElement>(null);

  const load = useCallback(() => {
    api
      .notifications()
      .then((r) => {
        setItems(r.notifications);
        setUnread(r.unread);
      })
      .catch(() => {});
  }, [api]);

  useEffect(load, [load, version]);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    addEventListener("mousedown", close);
    return () => removeEventListener("mousedown", close);
  }, [open]);

  return (
    <div className="bell" ref={ref}>
      <button className={`link bell-button ${unread ? "has" : ""}`} aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`} onClick={() => setOpen((o) => !o)}>
        <Icon name="bell" />
        {unread > 0 && <span className="bell-count">{unread > 99 ? "99+" : unread}</span>}
      </button>
      {open && (
        <div className="bell-panel card" role="dialog" aria-label="Notifications">
          <div className="section-head">
            <strong>Notifications</strong>
            {unread > 0 && (
              <button
                className="link small"
                onClick={async () => {
                  const r = await api.readNotifications();
                  setUnread(r.unread);
                  load();
                }}
              >
                Mark all read
              </button>
            )}
          </div>
          {items.length === 0 ? (
            <p className="muted small">
              Nothing yet. Watch a task or project (the eye button) to hear when someone else changes it; tasks assigned to you are watched already.
            </p>
          ) : (
            <ul className="bell-list">
              {items.map((n) => (
                <li key={n.id} className={n.read_at ? "" : "unread"}>
                  <button
                    className="link"
                    onClick={async () => {
                      if (!n.read_at) setUnread((await api.readNotifications([n.id])).unread);
                      if (n.task_key) openTask(n.task_key);
                      setOpen(false);
                      load();
                    }}
                  >
                    <strong>{n.title}</strong>
                    <span>{n.message}</span>
                    <span className="muted small">{ago(n.created_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

/** Watch / Watching toggle for a task (WEB-12) or a whole project (WEB). */
export function WatchButton({ api, target, watching, onChange, onError, additions }: {
  api: Api;
  target: string;
  watching: boolean;
  additions?: boolean;
  onChange?: (w: boolean) => void;
  onError: (e: unknown) => void;
}) {
  const [on, setOn] = useState(watching);
  useEffect(() => setOn(watching), [watching]);
  return (
    <button
      className={`secondary watch ${on ? "active" : ""}`}
      aria-pressed={on}
      title={
        additions
          ? on
            ? "You're notified when someone else adds to this list. Click to stop."
            : "Get notified when someone else adds to this list"
          : on
            ? "You're notified when someone else changes this. Click to stop."
            : "Get notified when someone else changes this"
      }
      onClick={async () => {
        try {
          if (on) await api.unwatch(target);
          else await api.watch(target, additions ? ["task.created"] : undefined);
          setOn(!on);
          onChange?.(!on);
        } catch (e) {
          onError(e);
        }
      }}
    >
      <Icon name={additions ? "bell" : "eye"} size={14} /> {additions ? (on ? "Notifying" : "Notify me") : on ? "Watching" : "Watch"}
    </button>
  );
}

const PRESETS: [string, string[]][] = [
  ["Everything", ["*"]],
  ["Task changes", ["task.*"]],
  ["Status and completion", ["task.status_changed", "task.completed", "task.reopened"]],
  ["New tasks and comments", ["task.created", "task.commented"]],
  ["Sprints", ["sprint.*"]],
];

/** Settings: notification rules and webhooks (URLs that get events as they happen). */
export function PushSettings({ api }: { api: Api }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [watchAssigned, setWatchAssigned] = useState(true);
  const [hooks, setHooks] = useState<Webhook[] | null>(null);
  const [types, setTypes] = useState<Record<string, string>>({});
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState<string[]>(["*"]);
  const [project, setProject] = useState("");
  const [secret, setSecret] = useState<{ id: string; secret: string } | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [message, setMessage] = useState("");

  const load = useCallback(() => {
    api.webhooks().then(setHooks).catch(() => setHooks([]));
  }, [api]);
  useEffect(() => {
    load();
    api.eventTypes().then(setTypes).catch(() => {});
    api.projects().then(setProjects).catch(() => {});
    api.settings().then((s) => setWatchAssigned(s.watch_assigned !== false)).catch(() => {});
  }, [api, load]);

  async function create() {
    setMessage("");
    try {
      const h = await api.createWebhook({ name, url, events, project: project || null });
      setSecret({ id: h.id, secret: h.secret });
      setAdding(false);
      setName("");
      setUrl("");
      setEvents(["*"]);
      setProject("");
      load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    }
  }

  const toggle = (t: string) => setEvents((ev) => (ev.includes(t) ? ev.filter((x) => x !== t) : [...ev.filter((x) => x !== "*"), t]));

  return (
    <>
      <section className="card setting">
        <h2>Notifications</h2>
        <p className="muted small">
          Watch a task or a whole project (the eye button) to be told when someone else, like Amy, changes it: in the bell here and in Home's
          inbox, and on your phone as set under Reminders.
        </p>
        <label className="toggle">
          <input
            type="checkbox"
            checked={watchAssigned}
            onChange={async (e) => {
              const on = e.target.checked;
              setWatchAssigned(on);
              await api.saveSettings({ watch_assigned: on }).catch(() => setWatchAssigned(!on));
            }}
          />{" "}
          Notify me about tasks
          assigned to me
        </label>
      </section>

      <section className="card setting">
        <div className="section-head">
          <h2>Webhooks</h2>
          {!adding && (
            <button className="secondary" onClick={() => setAdding(true)}>
              <Icon name="plus" /> Add webhook
            </button>
          )}
        </div>
        <p className="muted small">
          Other systems can follow your tasks: each matching event is POSTed as JSON to the address, signed with the webhook's secret (
          <code>X-Amy-Signature</code>), and retried until it's accepted. Programs can also read <code>/api/stream</code> (live, resumable) or{" "}
          <code>/api/activity</code>.
        </p>
        {secret && (
          <div className="banner-row info-row secret-row">
            <span>
              The webhook's secret (shown once; it signs every delivery): <code>{secret.secret}</code>
            </span>
            <button className="link small" onClick={() => void copyText(secret.secret)}>
              Copy
            </button>
            <button className="link small" onClick={() => setSecret(null)}>
              Done
            </button>
          </div>
        )}
        {adding && (
          <div className="webhook-form">
            <label className="field">
              <span className="field-label">Name</span>
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Home Assistant" />
            </label>
            <label className="field">
              <span className="field-label">URL</span>
              <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/hooks/tasks" />
            </label>
            <label className="field">
              <span className="field-label">Project</span>
              <select value={project} onChange={(e) => setProject(e.target.value)}>
                <option value="">All projects</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.key}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <div className="field">
              <span className="field-label">Events</span>
              <div className="chips">
                {PRESETS.map(([label, ev]) => (
                  <button key={label} type="button" className={`chip-button ${JSON.stringify(ev) === JSON.stringify(events) ? "on" : ""}`} onClick={() => setEvents(ev)}>
                    {label}
                  </button>
                ))}
              </div>
              <details className="small">
                <summary className="muted">Pick event types</summary>
                <div className="event-types">
                  {Object.entries(types)
                    .filter(([t]) => t !== "ping")
                    .map(([t, desc]) => (
                      <label key={t} className="toggle small" title={desc}>
                        <input type="checkbox" checked={events.includes(t) || events.includes("*") || events.includes(`${t.split(".")[0]}.*`)} onChange={() => toggle(t)} />
                        <code>{t}</code>
                      </label>
                    ))}
                </div>
              </details>
            </div>
            <div className="head-actions">
              <button className="primary" disabled={!url.trim()} onClick={() => void create()}>
                Add
              </button>
              <button className="secondary" onClick={() => setAdding(false)}>
                Cancel
              </button>
            </div>
          </div>
        )}
        {message && <p className="error small">{message}</p>}
        {hooks === null ? (
          <p className="muted small">Loading…</p>
        ) : hooks.length === 0 ? (
          !adding && <p className="muted small">No webhooks yet.</p>
        ) : (
          <ul className="webhooks">
            {hooks.map((h) => (
              <li key={h.id}>
                <div className="webhook-head">
                  <span className={`dot ${h.active ? (h.failures ? "warn" : "ok") : "off"}`} aria-hidden="true" />
                  <strong>{h.name}</strong>
                  <code className="small muted webhook-url">{h.url}</code>
                  <span className="spacer" />
                  <button className="link small" onClick={() => setOpen(open === h.id ? null : h.id)}>
                    {open === h.id ? "Hide" : "Details"}
                  </button>
                </div>
                <p className="muted small">
                  {h.events.join(", ")}
                  {h.project_id && ` · ${projects.find((p) => p.id === h.project_id)?.name ?? "one project"}`}
                  {h.last_at && ` · last answer ${h.last_status ?? "none"} ${ago(h.last_at)}`}
                  {!h.active && <span className="warn"> · {h.disabled_reason ?? "Switched off"}</span>}
                </p>
                {open === h.id && <WebhookDetails api={api} hook={h} onChanged={load} onSecret={(s) => setSecret({ id: h.id, secret: s })} />}
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}

function WebhookDetails({ api, hook, onChanged, onSecret }: { api: Api; hook: Webhook; onChanged: () => void; onSecret: (s: string) => void }) {
  const [deliveries, setDeliveries] = useState<Delivery[] | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    api.webhook(hook.id).then((w) => setDeliveries(w.deliveries)).catch(() => setDeliveries([]));
  }, [api, hook.id]);
  useEffect(load, [load]);

  async function act(f: () => Promise<unknown>) {
    setBusy(true);
    try {
      await f();
    } finally {
      setBusy(false);
      load();
      onChanged();
    }
  }

  return (
    <div className="webhook-details">
      <div className="head-actions">
        <button className="secondary" disabled={busy} onClick={() => void act(() => api.testWebhook(hook.id))}>
          <Icon name="send" /> Send a test
        </button>
        <button className="secondary" disabled={busy} onClick={() => void act(() => api.updateWebhook(hook.id, { active: !hook.active }))}>
          {hook.active ? "Switch off" : "Switch on"}
        </button>
        <button
          className="secondary"
          disabled={busy}
          onClick={() =>
            void act(async () => {
              const w = await api.updateWebhook(hook.id, { rotate_secret: true });
              onSecret(w.secret);
            })
          }
        >
          New secret
        </button>
        <button className="link danger" disabled={busy} onClick={async () => (await confirmDialog({ title: `Delete the webhook ${hook.name}?`, ok: "Delete", danger: true })) && void act(() => api.deleteWebhook(hook.id))}>
          <Icon name="trash" /> Delete
        </button>
      </div>
      <h3 className="label">Recent deliveries</h3>
      {deliveries === null ? (
        <p className="muted small">Loading…</p>
      ) : deliveries.length === 0 ? (
        <p className="muted small">None yet.</p>
      ) : (
        <table className="deliveries small">
          <thead>
            <tr>
              <th>Event</th>
              <th>Result</th>
              <th>When</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {deliveries.map((d) => (
              <tr key={d.id}>
                <td>
                  <code>{d.event_type}</code>
                </td>
                <td className={d.status === "ok" ? "ok" : d.status === "failed" ? "error" : "warn"} title={d.error ?? ""}>
                  {d.status === "ok"
                    ? `Delivered (${d.response_status})`
                    : d.status === "failed"
                      ? `Gave up after ${d.attempts} tries`
                      : d.attempts
                        ? `Retrying (${d.attempts} failed)`
                        : "Waiting"}
                  {d.error && <span className="muted"> · {d.error.slice(0, 80)}</span>}
                </td>
                <td className="muted">{ago(d.created_at)}</td>
                <td>
                  <button className="link small" onClick={() => void act(() => api.redeliver(d.id))}>
                    Resend
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
