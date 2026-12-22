import { copyText } from "../components";
import { useCallback, useEffect, useState } from "react";
import type { Api, CalendarFeed, CalendarSource, PlannerPrefs } from "../api";
import { Icon } from "@amy-workspaice/suite/icons";
import { confirmDialog } from "@amy-workspaice/suite/dialog";

const COLORS = ["", "cyan", "magenta", "violet", "amber", "green", "red"];

/** Calendars and the day plan (AMY-104): read-only calendars shown in the planner, a private
 * feed of your dated tasks and time blocks for your phone's calendar, and working hours. */
export function CalendarSettings({ api }: { api: Api }) {
  const [cals, setCals] = useState<CalendarSource[] | null>(null);
  const [feed, setFeed] = useState<CalendarFeed | null>(null);
  const [prefs, setPrefs] = useState<PlannerPrefs | null>(null);
  const [url, setUrl] = useState("");
  const [name, setName] = useState("");
  const [color, setColor] = useState("cyan");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const onError = useCallback((e: unknown) => setMessage(e instanceof Error ? e.message : String(e)), []);

  const load = useCallback(async () => {
    try {
      const [c, f, p] = await Promise.all([api.calendars(), api.calendarFeed(), api.plannerPrefs()]);
      setCals(c);
      setFeed(f);
      setPrefs(p);
    } catch (e) {
      onError(e);
    }
  }, [api, onError]);

  useEffect(() => {
    void load();
  }, [load]);

  async function add() {
    setBusy(true);
    setMessage("");
    try {
      await api.addCalendar({ url: url.trim(), name: name.trim() || undefined, color });
      setUrl("");
      setName("");
      await load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function savePrefs(body: Partial<PlannerPrefs>) {
    try {
      setPrefs(await api.setPlannerPrefs(body));
    } catch (e) {
      onError(e);
    }
  }

  const feedUrl = feed?.on ? feed.url ?? `${location.origin}${feed.path}` : "";

  return (
    <section className="card setting">
      <h2>Calendars and day plan</h2>
      <h3 className="label">Calendars to show in your day plan</h3>
      <p className="muted small">
        Paste a calendar's private ICS address (Google: Settings → your calendar → "Secret address in iCal format"; Outlook: Publish calendar → ICS). Tasks only reads it.
      </p>
      {cals?.length ? (
        <ul className="calendar-list">
          {cals.map((c) => (
            <li key={c.id}>
              <span className={`cal-swatch ${c.color}`} aria-hidden />
              <span className="grow">
                {c.name}
                {c.error ? <span className="small late"> · {c.error}</span> : c.fetched_at ? <span className="small muted"> · updated {new Date(c.fetched_at * 1000).toLocaleTimeString()}</span> : null}
              </span>
              <button className="link small" onClick={async () => { try { await api.refreshCalendar(c.id); } catch (e) { onError(e); } void load(); }}>
                <Icon name="restart" size={12} /> Refresh
              </button>
              <button
                className="link small"
                onClick={async () => {
                  if (!(await confirmDialog({ title: `Remove ${c.name}?`, text: "Its events leave your day plan. The calendar itself isn't changed.", ok: "Remove", danger: true }))) return;
                  try {
                    await api.deleteCalendar(c.id);
                  } catch (e) {
                    onError(e);
                  }
                  void load();
                }}
              >
                <Icon name="trash" size={12} /> Remove
              </button>
            </li>
          ))}
        </ul>
      ) : (
        cals && <p className="muted small">No calendars yet.</p>
      )}
      <div className="calendar-add">
        <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://… or webcal://… (.ics)" aria-label="Calendar address" />
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name (optional)" aria-label="Calendar name" />
        <select value={color} onChange={(e) => setColor(e.target.value)} aria-label="Color">
          {COLORS.filter(Boolean).map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
        <button disabled={busy || !url.trim()} onClick={() => void add()}>
          {busy ? "Checking…" : "Add"}
        </button>
      </div>
      {message && <p className="small late">{message}</p>}

      <h3 className="label">Your tasks in your phone's calendar</h3>
      <p className="muted small">A private address with your dated tasks and time blocks. Subscribe to it in Google Calendar, Apple Calendar or Outlook. Anyone with the address can read it, so make a new one if it leaks.</p>
      {feed?.on ? (
        <div className="calendar-feed">
          <input readOnly value={feedUrl} aria-label="Your calendar feed address" onFocus={(e) => e.target.select()} />
          <button className="secondary small" onClick={() => void copyText(feedUrl).then((ok) => setMessage(ok ? "Copied." : "Couldn't copy. Select the address and copy it."))}>
            Copy
          </button>
          <button
            className="secondary small"
            onClick={async () => {
              if (!(await confirmDialog({ title: "Make a new address?", text: "The old address stops working; calendars subscribed to it stop updating.", ok: "New address" }))) return;
              try {
                setFeed(await api.newCalendarFeed());
              } catch (e) {
                onError(e);
              }
            }}
          >
            New address
          </button>
          <button
            className="link small"
            onClick={async () => {
              try {
                await api.stopCalendarFeed();
                setFeed({ on: false, path: null, url: null });
              } catch (e) {
                onError(e);
              }
            }}
          >
            Turn off
          </button>
          {!feed.url && <p className="muted small">Set this app's address under Reminders so the feed link works from outside this browser.</p>}
        </div>
      ) : (
        <button className="secondary" onClick={async () => { try { setFeed(await api.newCalendarFeed()); } catch (e) { onError(e); } }}>
          <Icon name="calendar" size={14} /> Turn on the feed
        </button>
      )}

      <h3 className="label">Working hours</h3>
      {prefs && (
        <div className="calendar-hours">
          <input type="time" aria-label="Day starts" value={prefs.work_start} onChange={(e) => e.target.value && void savePrefs({ work_start: e.target.value })} />
          <span>to</span>
          <input type="time" aria-label="Day ends" value={prefs.work_end} onChange={(e) => e.target.value && void savePrefs({ work_end: e.target.value })} />
          <label className="toggle">
            <input type="checkbox" checked={prefs.estimate_hours} onChange={(e) => void savePrefs({ estimate_hours: e.target.checked })} /> Estimates are hours (a block lasts the estimate)
          </label>
        </div>
      )}
    </section>
  );
}
