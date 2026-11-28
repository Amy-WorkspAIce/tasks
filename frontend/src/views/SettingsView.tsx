import { useEffect, useState } from "react";
import { getPref, setPref, type Api, type SystemInfo } from "../api";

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
