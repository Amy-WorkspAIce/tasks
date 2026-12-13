import { useEffect, useState } from "react";
import { getPref, setPref, type Api, type AppSettings, type SystemInfo } from "../api";
import { PushSettings } from "./PushViews";
import { ServiceKeys } from "./ServiceKeys";

type Theme = "dark" | "light" | "system";

function applyTheme(theme: Theme) {
  if (theme === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", theme);
}

export function SettingsView({ api, onSignOut }: { api: Api; onSignOut: () => void }) {
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [theme, setTheme] = useState<Theme>(((getPref("theme") as Theme) || "dark"));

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
      <AiSettings api={api} />

      <section className="card setting">
        <h2>Appearance</h2>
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
      </section>

      <PushSettings api={api} />
      <ServiceKeys api={api} />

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

function Notifications({ api, info }: { api: Api; info: SystemInfo | null }) {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [appUrl, setAppUrl] = useState("");
  const [digest, setDigest] = useState(false);
  const [digestTime, setDigestTime] = useState("08:00");
  const [message, setMessage] = useState("");
  const [permission, setPermission] = useState(() => ("Notification" in window ? Notification.permission : "unsupported"));

  useEffect(() => {
    api
      .settings()
      .then((s) => {
        setSettings(s);
        setUrl(s.ntfy_url ?? "");
        setAppUrl(s.app_url ?? location.origin);
        setDigest(!!s.digest_enabled);
        setDigestTime(s.digest_time ?? "08:00");
      })
      .catch(() => {});
  }, [api]);

  async function save(test = false) {
    setMessage("");
    try {
      const body: Partial<AppSettings & { ntfy_token: string | null }> = { ntfy_url: url.trim() || null, app_url: appUrl.trim() || null, digest_enabled: digest, digest_time: digestTime };
      if (token) body.ntfy_token = token;
      setSettings(await api.saveSettings(body));
      setToken("");
      if (test) {
        await api.testNtfy();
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
      <h3 className="label">On your phone, with ntfy</h3>
      <p className="muted small">
        <a href="https://ntfy.sh" target="_blank" rel="noreferrer">ntfy</a> is a free push service (and app) you can also run yourself. Pick a hard-to-guess topic,
        subscribe to it in the ntfy app, and paste its address here.
      </p>
      <label className="field">
        <span className="field-label">Topic address</span>
        <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://ntfy.sh/my-tasks-7f3k2" />
      </label>
      <label className="field">
        <span className="field-label">Access token (optional)</span>
        <input type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder={settings?.ntfy_token_set ? "Saved (type to replace)" : "tk_..."} />
      </label>
      <label className="field">
        <span className="field-label">This app's address (for links in notifications)</span>
        <input value={appUrl} onChange={(e) => setAppUrl(e.target.value)} />
      </label>
      <label className="toggle">
        <input type="checkbox" checked={digest} onChange={(e) => setDigest(e.target.checked)} /> Send a daily list of what's overdue and due today at
        <input type="time" value={digestTime} onChange={(e) => setDigestTime(e.target.value)} className="time-input" />
      </label>
      <div className="head-actions">
        <button className="primary" onClick={() => void save()}>
          Save
        </button>
        <button className="secondary" disabled={!url.trim()} onClick={() => void save(true)}>
          Save and send a test
        </button>
        {message && <span className="small muted">{message}</span>}
      </div>
    </section>
  );
}

function AiSettings({ api }: { api: Api }) {
  const [state, setState] = useState<{ configured: boolean; models: string[]; selected: string | null; error?: string } | null>(null);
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
            <option value="">Automatic ({state.models[0] ?? "none available"})</option>
            {state.models.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
        </label>
      )}
    </section>
  );
}
