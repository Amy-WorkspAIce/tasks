import { useEffect, useState } from "react";
import { getPref, setPref, type AdminProject, type Api, type AppSettings, type GitHubStatus, type SystemInfo } from "../api";
import { SuiteThemeNote, useSuiteTheme } from "@amy-workspaice/suite/theme";
import { CalendarSettings } from "./CalendarSettings";
import { JiraImport } from "./JiraImport";
import { PushSettings } from "./PushViews";
import { ServiceKeys } from "./ServiceKeys";
import { confirmDialog } from "@amy-workspaice/suite/dialog";
import { SuiteNotificationsNote } from "@amy-workspaice/suite/inbox";

type Theme = "dark" | "light" | "system";

function applyTheme(theme: Theme) {
  if (theme === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", theme);
}

export function SettingsView({ api, onSignOut }: { api: Api; onSignOut: () => void }) {
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [theme, setTheme] = useState<Theme>(((getPref("theme") as Theme) || "dark"));
  const suite = useSuiteTheme();

  useEffect(() => {
    api.system().then(setInfo).catch(() => {});
  }, [api]);

  return (
    <div className="page settings">
      <h1>Settings</h1>

      <section className="card setting">
        <h2>Amy</h2>
        <p className="muted small">
          Amy can see what's on your plate, plan projects, create and update tasks, run sprints and keep notes from chat ("what's
          due this week?", "break the launch into tasks", "take notes from this meeting"). Installed from the hub next to the AI
          Platform, Tasks connects by itself: it's listed under <strong>Connected apps</strong> in the AI Platform's Settings.
          Everything Amy changes shows in the task's activity.
        </p>
        <p className="muted small">
          Any other MCP client can use Tasks too: the endpoint is <code>{location.origin}/mcp</code>, with Tasks' API key as a
          bearer token.
        </p>
      </section>

      <Notifications api={api} info={info} />
      <CalendarSettings api={api} />
      <AiSettings api={api} />

      <section className="card setting">
        <h2>Appearance</h2>
        {suite ? (
          <SuiteThemeNote suite={suite} />
        ) : (
          <div className="segmented" role="group" aria-label="Theme">
            {(["dark", "light", "system"] as Theme[]).map((t) => (
              <button
                key={t}
                className={theme === t ? "active" : ""}
                onClick={() => {
                  setTheme(t);
                  setPref("theme", t);
                  applyTheme(t);
                }}
              >
                {t === "system" ? "Match system" : t[0].toUpperCase() + t.slice(1)}
              </button>
            ))}
          </div>
        )}
      </section>

      <GitHubSettings api={api} />
      <JiraImport api={api} />
      <PushSettings api={api} />
      <ServiceKeys api={api} />
      <EveryProject api={api} />

      <section className="card setting">
        <h2>API key</h2>
        <p className="muted small">
          This browser remembers the key you signed in with. Scripts and other apps use the same key (see{" "}
          <code>/data/secrets/api_key</code>, or the hub's <strong>Copy API key</strong>).
        </p>
        <div>
          <button className="secondary" onClick={onSignOut}>
            Sign out of this browser
          </button>
        </div>
      </section>

      <section className="card setting">
        <h2>About</h2>
        <p className="muted small">
          Amy-WorkspAIce Tasks {info ? `v${info.version}` : ""}
          {info && ` · deleted tasks and notes are kept ${info.trash_days} days`}
        </p>
      </section>
    </div>
  );
}

function EveryProject({ api }: { api: Api }) {
  const [rows, setRows] = useState<AdminProject[] | null>(null);
  useEffect(() => {
    api.everyProject().then(setRows).catch(() => setRows(null));
  }, [api]);
  if (!rows) return null;
  return (
    <section className="card setting">
      <h2>Every project</h2>
      <p className="muted small">
        As a hub admin you see every project and list, who owns it and who it's shared with, so nothing a bot or person made
        is hidden from you.
      </p>
      <table className="table every-project">
        <thead>
          <tr>
            <th>Key</th>
            <th>Name</th>
            <th>Owner</th>
            <th>Shared with</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((p) => (
            <tr key={p.key} className={p.archived ? "muted" : ""}>
              <td>
                <a href={`/p/${p.key}`}>{p.key}</a>
              </td>
              <td>
                {p.name}
                {p.kind === "list" ? " (list)" : ""}
                {p.archived ? " (archived)" : ""}
              </td>
              <td>{p.owner ?? "nobody"}</td>
              <td>{p.shares.length ? p.shares.map((s) => `${s.username === "*" ? "everyone" : s.username} (${s.role})`).join(", ") : "nobody"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Notifications({ api, info }: { api: Api; info: SystemInfo | null }) {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [appUrl, setAppUrl] = useState("");
  const [digest, setDigest] = useState(false);
  const [digestTime, setDigestTime] = useState("08:00");
  const [message, setMessage] = useState("");
  const [permission, setPermission] = useState(() => ("Notification" in window ? Notification.permission : "unsupported"));

  const [tokenSet, setTokenSet] = useState(false);
  const [managed, setManaged] = useState(false);
  useEffect(() => {
    api
      .settings()
      .then((s) => {
        setSettings(s);
        setAppUrl(s.app_url ?? location.origin);
      })
      .catch(() => {});
    api
      .myNotify()
      .then((n) => {
        setUrl(n.ntfy_url ?? "");
        setTokenSet(n.ntfy_token_set);
        setManaged(!!n.suite_notifications);
        setDigest(n.digest_enabled);
        setDigestTime(n.digest_time);
      })
      .catch(() => {});
  }, [api]);

  async function save(test = false) {
    setMessage("");
    try {
      const body: { ntfy_url?: string | null; digest_enabled: boolean; digest_time: string; ntfy_token?: string } = managed
        ? { digest_enabled: digest, digest_time: digestTime }
        : { ntfy_url: url.trim() || null, digest_enabled: digest, digest_time: digestTime };
      if (token) body.ntfy_token = token;
      const n = await api.saveMyNotify(body);
      setTokenSet(n.ntfy_token_set);
      if (settings && (appUrl.trim() || null) !== (settings.app_url ?? null) && appUrl.trim() !== location.origin) {
        setSettings(await api.saveSettings({ app_url: appUrl.trim() || null } as Partial<AppSettings>));
      }
      setToken("");
      if (test) {
        await api.testMyNotify();
        setMessage("Sent a test notification.");
      } else setMessage("Saved.");
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <section className="card setting">
      <h2>Reminders</h2>
      <p className="muted small">
        Tasks with a reminder pop up here when it's time{info?.timezone ? ` (the server's clock: ${info.timezone}${info.now ? `, now ${info.now.slice(11)}` : ""})` : ""}.
        Set the container's <code>TZ</code> if that's not your time zone.
      </p>
      <div className="setting-row">
        <span>Browser notifications</span>
        {permission === "granted" ? (
          <span className="ok small">On</span>
        ) : permission === "unsupported" ? (
          <span className="muted small">Not available in this browser (they need HTTPS)</span>
        ) : (
          <button className="secondary" onClick={async () => setPermission(await Notification.requestPermission())}>
            {permission === "denied" ? "Blocked: allow them in the browser's site settings" : "Turn on"}
          </button>
        )}
      </div>
      <h3 className="label">On your phone{managed ? "" : ", with ntfy"}</h3>
      <SuiteNotificationsNote managed={managed} app="Tasks" />
      {!managed && (
        <>
          <p className="muted small">
            These are yours: reminders for your tasks, things you watch and your daily list go to your own topic, and everyone
            signed in sets their own.{" "}
            <a href="https://ntfy.sh" target="_blank" rel="noreferrer">ntfy</a> is a free push service (and app) you can also run yourself. Pick a hard-to-guess topic,
            subscribe to it in the ntfy app, and paste its address here.
          </p>
          <label className="field">
            <span className="field-label">Topic address</span>
            <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://ntfy.sh/my-tasks-7f3k2" />
          </label>
          <label className="field">
            <span className="field-label">Access token (optional)</span>
            <input type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder={tokenSet ? "Saved (type to replace)" : "tk_..."} />
          </label>
          <label className="field">
            <span className="field-label">This app's address (for links in notifications)</span>
            <input value={appUrl} onChange={(e) => setAppUrl(e.target.value)} />
          </label>
        </>
      )}
      <label className="toggle">
        <input type="checkbox" checked={digest} onChange={(e) => setDigest(e.target.checked)} /> Send a daily list of what's overdue and due today at
        <input type="time" value={digestTime} onChange={(e) => setDigestTime(e.target.value)} className="time-input" />
      </label>
      <div className="head-actions">
        <button className="primary" onClick={() => void save()}>
          Save
        </button>
        {!managed && (
          <button className="secondary" disabled={!url.trim()} onClick={() => void save(true)}>
            Save and send a test
          </button>
        )}
        {message && <span className="small muted">{message}</span>}
      </div>
    </section>
  );
}

function AiSettings({ api }: { api: Api }) {
  const [state, setState] = useState<Awaited<ReturnType<Api["aiModels"]>> | null>(null);
  useEffect(() => {
    api.aiModels().then(setState).catch(() => {});
  }, [api]);
  if (!state) return null;
  return (
    <section className="card setting">
      <h2>AI helpers</h2>
      {!state.configured ? (
        <p className="muted small">
          Break tasks down, draft descriptions, plan your day, summarize sprints and turn notes into tasks, using your AI Platform. Install
          Tasks from the hub next to the AI Platform to connect it (or set <code>AMY_AI_URL</code> and <code>AMY_AI_KEY</code>).
        </p>
      ) : state.error ? (
        <p className="warn small">{state.error}</p>
      ) : (
        <label className="field">
          <span className="field-label">Model</span>
          <select
            value={state.selected ?? ""}
            onChange={async (e) => {
              await api.saveSettings({ ai_model: e.target.value || null });
              setState({ ...state, selected: e.target.value || null });
            }}
          >
            <option value="">
              {state.suite_default
                ? `Suite default (${state.suite_default.name ?? state.suite_default.model ?? "none available"})`
                : `Automatic (${state.models[0] ?? "none available"})`}
            </option>
            {state.models.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
          <span className="muted small">The suite default is the writing model chosen once in the AI Platform's Settings, for every app.</span>
        </label>
      )}
    </section>
  );
}

/** The GitHub token behind GitHub links on tasks (admins set it). */
function GitHubSettings({ api }: { api: Api }) {
  const [status, setStatus] = useState<GitHubStatus | null>(null);
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api.githubStatus().then(setStatus).catch(() => {});
  }, [api]);

  async function act(fn: () => Promise<GitHubStatus>) {
    setBusy(true);
    setError("");
    try {
      setStatus(await fn());
      setToken("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  if (!status) return null;
  return (
    <section className="card setting">
      <h2>GitHub</h2>
      <p className="muted small">
        Tasks shows the pull requests, commits and branches that mention a task's key (WEB-12) on the task. Pick where to look in each
        project's settings. A token lets Tasks read private repos (a fine-grained token with read access to Contents, Pull requests
        and Metadata is enough).
      </p>
      {status.token_set ? (
        <p className="small">
          Connected{status.login ? ` as ${status.login}` : ""}
          {status.source === "env" ? " (set by AMY_GITHUB_TOKEN)" : ""}.{" "}
          {status.source !== "env" && (
            <button className="link small danger" disabled={busy} onClick={async () => (await confirmDialog({ title: "Remove the GitHub token?", ok: "Remove", danger: true })) && void act(api.clearGithubToken)}>
              Remove
            </button>
          )}
        </p>
      ) : (
        <form
          className="inline-add"
          onSubmit={(e) => {
            e.preventDefault();
            if (token.trim()) void act(() => api.setGithubToken(token.trim()));
          }}
        >
          <input type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder="GitHub token (admins)" aria-label="GitHub token" />
          <button className="secondary" type="submit" disabled={busy || token.trim().length < 8}>
            {busy ? "Checking…" : "Save"}
          </button>
        </form>
      )}
      {error && <p className="error small">{error}</p>}
    </section>
  );
}
