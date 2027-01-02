import { usePrefs } from "@amy-workspaice/suite/prefs";
import { NewMenu } from "@amy-workspaice/suite/newmenu";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Api, AuthError, CLIENT, getApiKey, hm, isMe, person, setApiKey, setCurrentUser, type Area, type Counts, type Me, type Project, type ListTemplate, type RunningTimer, type SavedFilter } from "./api";
import { Announcements, QuickAddDialog, SidebarProjects, Triage, useTaskKeys } from "./organize";
import { DialogHost } from "@amy-workspaice/suite/dialog";
import { configurePeople } from "@amy-workspaice/suite/people";
import { useFeature, useSuiteTheme } from "@amy-workspaice/suite/theme";
import { follow } from "./events";
import { setTaskTitleSource } from "./components";
import { Icon } from "@amy-workspaice/suite/icons";
import { SearchView, TrashView } from "./views/ListsView";
import { NotesView } from "./views/NotesView";
import { ProjectView } from "./views/ProjectView";
import { SettingsView } from "./views/SettingsView";
import { TaskDrawer } from "./views/TaskDrawer";
import { TodayView } from "./views/TodayView";
import { FilterView, SmartListView } from "./views/SmartViews";
import { CaptureView } from "./views/CaptureView";
import { FormsView } from "./views/FormsView";
import { PortfolioView } from "./views/OverviewView";
import { ProgressView } from "./views/ProgressView";
import { ReviewView } from "./views/ReviewView";
import { ActivityView, NotificationBell } from "./views/PushViews";
import { SharedView } from "./views/ShareViews";

type Tab = "overview" | "board" | "list" | "backlog" | "calendar" | "timeline" | "insights" | "notes" | "settings";
export type Route =
  | { view: "today" }
  | { view: "upcoming" | "anytime" | "someday" | "logbook" }
  | { view: "filter"; id?: string; q?: string }
  | { view: "project"; key: string; tab?: Tab; note?: string }
  | { view: "notes"; id?: string }
  | { view: "search"; q: string }
  | { view: "trash" }
  | { view: "activity" }
  | { view: "progress" }
  | { view: "review" }
  | { view: "shared" }
  | { view: "forms" }
  | { view: "capture" }
  | { view: "portfolio" }
  | { view: "settings" };

/** Routes are real paths (/p/WEB/backlog, /notes/<id>); an open task is ?task=WEB-12. */
function parse(path: string, search: string): Route {
  const p = /^\/p\/([A-Za-z0-9]+)(?:\/(overview|board|list|backlog|calendar|timeline|insights|notes|settings))?(?:\/([\w-]+))?/.exec(path);
  if (p) return { view: "project", key: p[1].toUpperCase(), tab: p[2] as Tab | undefined, note: p[3] };
  const n = /^\/notes(?:\/([\w-]+))?/.exec(path);
  if (n) return { view: "notes", id: n[1] };
  if (path.startsWith("/search")) return { view: "search", q: new URLSearchParams(search).get("q") ?? "" };
  for (const v of ["upcoming", "anytime", "someday", "logbook"] as const) if (path === `/${v}`) return { view: v };
  const f = /^\/filters(?:\/([\w-]+))?/.exec(path);
  if (f) return { view: "filter", id: f[1], q: new URLSearchParams(search).get("q") ?? undefined };
  if (path.startsWith("/trash")) return { view: "trash" };
  if (path.startsWith("/activity")) return { view: "activity" };
  if (path.startsWith("/progress")) return { view: "progress" };
  if (path.startsWith("/review")) return { view: "review" };
  if (path.startsWith("/shared")) return { view: "shared" };
  if (path.startsWith("/forms")) return { view: "forms" };
  if (path.startsWith("/portfolio")) return { view: "portfolio" };
  if (path.startsWith("/share") || path.startsWith("/capture")) return { view: "capture" };
  if (path.startsWith("/settings")) return { view: "settings" };
  return { view: "today" };
}

function pathOf(r: Route): string {
  switch (r.view) {
    case "project":
      return `/p/${r.key}${r.tab ? `/${r.tab}` : ""}${r.note ? `/${r.note}` : ""}`;
    case "notes":
      return r.id ? `/notes/${r.id}` : "/notes";
    case "search":
      return `/search?q=${encodeURIComponent(r.q)}`;
    case "today":
      return "/";
    case "filter":
      return r.id ? `/filters/${r.id}` : `/filters${r.q ? `?q=${encodeURIComponent(r.q)}` : ""}`;
    default:
      return `/${r.view}`;
  }
}

const browseKey = () => /^\/browse\/([A-Za-z][A-Za-z0-9_]*-\d+)\/?$/.exec(location.pathname)?.[1] ?? null;
const taskParam = () => new URLSearchParams(location.search).get("task") ?? browseKey();

export function App({ signInError = "" }: { signInError?: string }) {
  const notesOn = useFeature("notes");
  const activityOn = useFeature("activity");
  const [key, setKey] = useState(getApiKey);
  const [me, setMe] = useState<Me | null>(null);
  const api = useMemo(() => new Api(key), [key]);
  useEffect(() => configurePeople((names) => api.people(names)), [api]);
  useEffect(() => {
    setTaskTitleSource((keys) => api.taskTitles(keys));
    return () => setTaskTitleSource(null);
  }, [api]);
  const [route, setRoute] = useState<Route>(() => parse(location.pathname, location.search));
  const [task, setTask] = useState<string | null>(taskParam);
  const [projects, setProjects] = useState<Project[]>([]);
  const [error, setError] = useState(signInError);
  const [toast, setToast] = useState("");
  const [version, setVersion] = useState(0);
  const [reviewDue, setReviewDue] = useState(false);
  const [appVersion, setAppVersion] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);
  const [filters, setFilters] = useState<SavedFilter[]>([]);
  const [reminders, setReminders] = useState<{ key: string; title: string; due?: string | null }[]>([]);
  const [areas, setAreas] = useState<Area[]>([]);
  const [counts, setCounts] = useState<Counts | null>(null);
  const [adding, setAdding] = useState(false);
  const [triaging, setTriaging] = useState(false);
  const [sideMenu, setSideMenu] = useState(false);

  useEffect(() => {
    const jira = browseKey();
    if (jira) history.replaceState(null, "", `/?task=${encodeURIComponent(jira)}`);
    fetch("/health")
      .then((r) => r.json())
      .then((h) => setAppVersion(h.version ?? ""))
      .catch(() => {});
    const onPop = () => {
      setRoute(parse(location.pathname, location.search));
      setTask(taskParam());
    };
    addEventListener("popstate", onPop);
    return () => removeEventListener("popstate", onPop);
  }, []);

  const logout = useCallback(() => {
    setApiKey("");
    setKey("");
    setMe(null);
    setCurrentUser("me");
  }, []);

  const onError = useCallback(
    (e: unknown) => {
      if (e instanceof AuthError) logout();
      setError(e instanceof Error ? e.message : String(e));
    },
    [logout],
  );

  const loadProjects = useCallback(() => {
    if (!key) return;
    api.projects().then(setProjects).catch(onError);
    api
      .sidebar()
      .then((s) => setAreas(s.areas))
      .catch(() => setAreas([]));
  }, [api, key, onError]);
  useEffect(() => {
    if (key) api.counts().then(setCounts).catch(() => setCounts(null));
  }, [api, key, version]);
  useEffect(loadProjects, [loadProjects]);
  const loadFilters = useCallback(() => {
    if (key) api.filters().then(setFilters).catch(onError);
  }, [api, key, onError]);
  useEffect(loadFilters, [loadFilters, version]);

  useEffect(() => {
    if (!key) return;
    api
      .me()
      .then((m) => {
        setCurrentUser(m.username);
        setMe(m);
        setVersion((v) => v + 1);
      })
      .catch(onError);
  }, [api, key, onError]);

  useEffect(() => {
    if (!key) return;
    return follow(api, (e) => {
      if (e.kind === "notification") {
        if (!isMe(e.watcher)) return;
        setVersion((v) => v + 1);
        setToast(`${e.title}: ${e.message}`);
        setTimeout(() => setToast(""), 5000);
        try {
          if ("Notification" in window && Notification.permission === "granted" && document.visibilityState !== "visible") {
            const n = new Notification(e.title ?? "Tasks", { body: e.message, tag: `n${e.id}` });
            n.onclick = () => {
              window.focus();
              if (e.key) openTask(e.key);
            };
          }
        } catch {}
        return;
      }
      if (e.kind === "reminder" && e.key) {
        setReminders((r) => [...r.filter((x) => x.key !== e.key), { key: e.key!, title: e.title ?? "", due: e.due }]);
        try {
          if ("Notification" in window && Notification.permission === "granted") {
            const n = new Notification(`${e.key}: ${e.title}`, { body: e.due ? `Due ${e.due}` : "Reminder", tag: e.key });
            n.onclick = () => {
              window.focus();
              openTask(e.key!);
            };
          }
        } catch {}
        return;
      }
      setVersion((v) => v + 1);
      if (e.kind === "project" || e.kind === "share") loadProjects();
      if (e.by === "amy" && e.client !== CLIENT) {
        setToast(`Amy ${e.type === "created" ? "added" : e.type === "deleted" ? "deleted" : "updated"} a ${e.kind}`);
        setTimeout(() => setToast(""), 4000);
      }
    });
  }, [api, key, loadProjects]); // eslint-disable-line react-hooks/exhaustive-deps

  const go = useCallback((r: Route, replace = false) => {
    const t = taskParam();
    const url = pathOf(r) + (t ? `${pathOf(r).includes("?") ? "&" : "?"}task=${t}` : "");
    if (replace) history.replaceState(null, "", url);
    else history.pushState(null, "", url);
    setRoute(r);
    setMenuOpen(false);
    setError("");
  }, []);

  const openTask = useCallback((k: string | null) => {
    const u = new URL(location.href);
    if (k) u.searchParams.set("task", k);
    else u.searchParams.delete("task");
    history.pushState(null, "", u.pathname + u.search);
    setTask(k);
  }, []);

  const keys = useTaskKeys({ api, projects, openTask, onError, quickAdd: () => setAdding(true), enabled: !!key && !!me });
  const clearSelection = keys.clear;
  useEffect(() => clearSelection(), [route, clearSelection]);

  useEffect(() => {
    if (!me) return;
    api
      .reviewSummary()
      .then((r) => setReviewDue(r.due))
      .catch(() => setReviewDue(false));
  }, [api, me, version, route.view]);

  if (!key) {
    return (
      <KeyPrompt
        error={error}
        onSubmit={(k) => {
          setError("");
          setApiKey(k);
          setKey(k);
        }}
      />
    );
  }

  const navButton = (r: Route, icon: Parameters<typeof Icon>[0]["name"], label: string, active: boolean, count?: number) => (
    <button className={active ? "active" : ""} onClick={() => go(r)}>
      <Icon name={icon} /> {label}
      {!!count && <span className="muted small count">{count}</span>}
    </button>
  );
  const inboxKey = counts?.inbox_key ?? me?.personal_project ?? null;
  const inInbox = route.view === "project" && !!inboxKey && route.key === inboxKey;

  return (
    <div className="shell">
      <DialogHost />
      <aside className={`sidebar ${menuOpen ? "open" : ""}`}>
        <div className="brand">
          <Logo />
          {appVersion && <span className="version">v{appVersion}</span>}
        </div>
        <div className="product-row">
          <p className="readout product">Tasks</p>
          <NotificationBell api={api} openTask={(k) => openTask(k)} version={version} />
          <NewMenu app="tasks" own={[{ label: "Task", icon: "task", onClick: () => setAdding(true) }]} />
        </div>
        <form
          className="side-search"
          onSubmit={(e) => {
            e.preventDefault();
            if (search.trim()) go({ view: "search", q: search.trim() });
          }}
        >
          <Icon name="search" size={14} />
          <input type="search" placeholder="Search" aria-label="Search tasks and notes" value={search} onChange={(e) => setSearch(e.target.value)} />
        </form>
        <SidebarTimer api={api} version={version} openTask={(k) => openTask(k)} onError={onError} />
        <nav>
          {inboxKey && navButton({ view: "project", key: inboxKey }, "inbox", "Inbox", inInbox, counts?.inbox)}
          {navButton({ view: "today" }, "sun", "Today", route.view === "today", counts?.today)}
          {navButton({ view: "upcoming" }, "calendar", "Upcoming", route.view === "upcoming")}
          {navButton({ view: "anytime" }, "listTask", "Anytime", route.view === "anytime")}
          {navButton({ view: "someday" }, "orbit", "Someday", route.view === "someday")}
          {navButton({ view: "logbook" }, "book", "Logbook", route.view === "logbook")}
        </nav>
        <div className="side-head">
          <span className="label">Filters</span>
          <button className="link small" aria-label="New filter" title="New filter" onClick={() => go({ view: "filter" })}>
            <Icon name="plus" size={14} />
          </button>
        </div>
        <nav className="filter-nav">
          {filters
            .filter((f) => f.pinned)
            .map((f) => (
              <button key={f.id} className={route.view === "filter" && route.id === f.id ? "active" : ""} onClick={() => go({ view: "filter", id: f.id })} title={f.error ?? f.description}>
                <span className={`dot dot-${f.color || "magenta"}`} /> <span className="filter-name">{f.name}</span>
                <span className="muted small count">{f.error ? "!" : f.count}</span>
              </button>
            ))}
          {!filters.some((f) => f.pinned) && (
            <button className={route.view === "filter" && !route.id ? "active" : ""} onClick={() => go({ view: "filter" })}>
              <Icon name="filter" /> Find with a filter
            </button>
          )}
        </nav>
        <div className="side-head">
          <span className="label">Lists and projects</span>
          <span className="list-menu-wrap">
            <button className="link small" aria-label="Arrange lists and projects" title="Areas and order" aria-expanded={sideMenu} onClick={() => setSideMenu((m) => !m)}>
              <Icon name="more" size={14} />
            </button>
            {sideMenu && (
              <div className="list-menu" role="menu" onClick={() => setSideMenu(false)}>
                <button
                  role="menuitem"
                  onClick={async () => {
                    try {
                      await api.createArea(areas.some((a) => a.name === "New area") ? `Area ${areas.length + 1}` : "New area");
                      loadProjects();
                    } catch (e) {
                      onError(e);
                    }
                  }}
                >
                  <Icon name="folder" size={14} /> New area (Work, Home…)
                </button>
                <button
                  role="menuitem"
                  onClick={async () => {
                    try {
                      await api.resetProjectOrder();
                      loadProjects();
                    } catch (e) {
                      onError(e);
                    }
                  }}
                >
                  <Icon name="restart" size={14} /> Sort A to Z again
                </button>
              </div>
            )}
          </span>
          <button className="link small" aria-label="New list or project" title="New list or project" onClick={() => setCreating(true)}>
            <Icon name="plus" size={14} />
          </button>
        </div>
        <SidebarProjects
          api={api}
          projects={projects}
          areas={areas}
          activeKey={route.view === "project" ? route.key : null}
          open={(k) => go({ view: "project", key: k })}
          reload={loadProjects}
          onError={onError}
          hide={inboxKey}
          person={person}
        />
        <nav className="side-more">
          {notesOn && navButton({ view: "notes" }, "note", "Notes", route.view === "notes")}
          {activityOn && navButton({ view: "activity" }, "pulse", "Activity", route.view === "activity")}
          <button className={route.view === "review" ? "active" : ""} onClick={() => go({ view: "review" })} title={reviewDue ? "Your weekly review is due" : undefined}>
            <Icon name="listTask" /> Weekly review {reviewDue && <span className="nav-dot" aria-label="due" />}
          </button>
          {navButton({ view: "progress" }, "chart", "Progress", route.view === "progress")}
          {navButton({ view: "portfolio" }, "board", "Portfolio", route.view === "portfolio")}
          {navButton({ view: "forms" }, "doc", "Forms", route.view === "forms")}
          {navButton({ view: "capture" }, "mic", "Capture", route.view === "capture")}
          {me?.accounts && !me.service && navButton({ view: "shared" }, "users", "Shared with me", route.view === "shared")}
        </nav>
        <nav className="side-foot">
          {navButton({ view: "trash" }, "trash", "Trash", route.view === "trash")}
          {navButton({ view: "settings" }, "settings", "Settings", route.view === "settings")}
          {me?.service && me.accounts && (
            <div className="side-account app-key" title="Signed in with Tasks' app key, which sees every project. Your phone shows only what you can see as yourself.">
              <Icon name="lock" size={14} />
              <span>App key: you see every project</span>
              <button className="link small" onClick={logout}>
                Sign in as yourself
              </button>
            </div>
          )}
          {me && !me.service && (
            <div className="side-account">
              <Icon name="user" size={14} />
              <span title={me.role === "admin" ? "Hub admin" : "Hub member"}>{me.username}</span>
              <button
                className="link small"
                aria-label="Sign out"
                title="Sign out"
                onClick={async () => {
                  await api.signOut().catch(() => {});
                  logout();
                }}
              >
                <Icon name="logout" size={14} />
              </button>
            </div>
          )}
        </nav>
      </aside>
      {menuOpen && <div className="scrim" onClick={() => setMenuOpen(false)} />}
      <div className="main">
        <button className="menu-toggle" aria-label="Menu" onClick={() => setMenuOpen((o) => !o)}>
          <Icon name="menu" size={20} />
        </button>
        {error && (
          <p className="error banner" onClick={() => setError("")}>
            {error}
          </p>
        )}
        {route.view === "today" && <TodayView api={api} projects={projects} onError={onError} openTask={openTask} version={version} />}
        {(route.view === "upcoming" || route.view === "anytime" || route.view === "someday" || route.view === "logbook") && (
          <SmartListView name={route.view} api={api} projects={projects} onError={onError} openTask={openTask} version={version} />
        )}
        {route.view === "filter" && (
          <FilterView
            key={route.id ?? "new"}
            filterId={route.id}
            initial={route.q}
            api={api}
            projects={projects}
            onError={onError}
            openTask={openTask}
            version={version}
            onSaved={(f) => {
              loadFilters();
              if (route.id !== f.id) go({ view: "filter", id: f.id });
            }}
            onDeleted={() => {
              loadFilters();
              go({ view: "filter" });
            }}
          />
        )}
        {inInbox && (counts?.inbox ?? 0) > 0 && (
          <div className="inbox-bar">
            <span>
              {counts!.inbox} in your Inbox. Give each a place, a date, or let it go.
            </span>
            <button className="primary small" onClick={() => setTriaging(true)}>
              <Icon name="inbox" size={14} /> Triage
            </button>
          </div>
        )}
        {route.view === "project" && (
          <ProjectView
            key={route.key}
            api={api}
            projectKey={route.key}
            tab={route.tab}
            noteId={route.note}
            go={go}
            onError={onError}
            openTask={openTask}
            onProjectChanged={loadProjects}
            version={version}
          />
        )}
        {route.view === "notes" && <NotesView api={api} noteId={route.id} go={go} onError={onError} openTask={openTask} version={version} />}
        {route.view === "search" && <SearchView api={api} q={route.q} projects={projects} onError={onError} openTask={openTask} go={go} version={version} />}
        {route.view === "trash" && <TrashView api={api} onError={onError} version={version} />}
        {route.view === "shared" && (
          <SharedView
            api={api}
            onError={onError}
            openTask={openTask}
            goProject={(k) => go({ view: "project", key: k })}
            goNote={(id) => go({ view: "notes", id })}
            version={version}
          />
        )}
        {route.view === "review" && (
          <ReviewView api={api} onError={onError} openTask={openTask} openProject={(k) => go({ view: "project", key: k })} openProgress={() => go({ view: "progress" })} version={version} />
        )}
        {route.view === "capture" && <CaptureView api={api} projects={projects} openTask={openTask} onError={onError} />}
        {route.view === "portfolio" && <PortfolioView api={api} openProject={(k) => go({ view: "project", key: k, tab: "overview" })} onError={onError} />}
        {route.view === "forms" && <FormsView api={api} openTask={openTask} onError={onError} />}
        {route.view === "progress" && <ProgressView api={api} onError={onError} openProject={(k) => go({ view: "project", key: k })} />}
        {route.view === "activity" && <ActivityView api={api} projects={projects} openTask={openTask} onError={onError} version={version} />}
        {route.view === "settings" && <SettingsView api={api} onSignOut={logout} />}
      </div>
      {task && (
        <TaskDrawer key={task} api={api} taskKey={task} projects={projects} onClose={() => openTask(null)} onError={onError} openTask={openTask} version={version} />
      )}
      {creating && (
        <NewProject
          api={api}
          onClose={() => setCreating(false)}
          onCreated={(p) => {
            setCreating(false);
            loadProjects();
            go({ view: "project", key: p.key });
          }}
          onError={onError}
        />
      )}
      {toast && (
        <div className="toast" role="status">
          {toast}
        </div>
      )}
      <Announcements onError={onError} />
      {keys.layer}
      <button className="quick-fab" aria-label="Add a task (Q)" title="Add a task (Q)" onClick={() => setAdding(true)}>
        <Icon name="plus" size={22} />
      </button>
      <nav className="bottom-bar" aria-label="Main">
        {inboxKey && (
          <button className={inInbox ? "active" : ""} onClick={() => go({ view: "project", key: inboxKey })}>
            <Icon name="inbox" />
            <span>Inbox{counts?.inbox ? ` ${counts.inbox}` : ""}</span>
          </button>
        )}
        <button className={route.view === "today" ? "active" : ""} onClick={() => go({ view: "today" })}>
          <Icon name="sun" />
          <span>Today{counts?.today ? ` ${counts.today}` : ""}</span>
        </button>
        <button className={route.view === "upcoming" ? "active" : ""} onClick={() => go({ view: "upcoming" })}>
          <Icon name="calendar" />
          <span>Upcoming</span>
        </button>
        <button onClick={() => setMenuOpen(true)}>
          <Icon name="menu" />
          <span>More</span>
        </button>
      </nav>
      {adding && <QuickAddDialog api={api} onClose={() => setAdding(false)} onError={onError} project={route.view === "project" && !inInbox ? route.key : undefined} />}
      {triaging && inboxKey && (
        <Triage
          api={api}
          inbox={inboxKey}
          projects={projects}
          onError={onError}
          openTask={openTask}
          onClose={() => {
            setTriaging(false);
            setVersion((v) => v + 1);
          }}
        />
      )}
      {reminders.length > 0 && (
        <div className="reminders" role="alert">
          {reminders.map((r) => {
            const close = () => setReminders((x) => x.filter((y) => y.key !== r.key));
            const snooze = async (body: { minutes?: number; until?: "tomorrow" }) => {
              try {
                await api.snooze(r.key, body);
                close();
              } catch (e) {
                onError(e);
              }
            };
            return (
              <div key={r.key} className="reminder card">
                <div className="reminder-head">
                  <Icon name="bell" />
                  <button className="link" onClick={() => openTask(r.key)}>
                    <span className="task-key">{r.key}</span> {r.title}
                  </button>
                  <button className="link small" aria-label="Dismiss" onClick={close}>
                    <Icon name="close" size={14} />
                  </button>
                </div>
                <div className="reminder-actions">
                  <span className="muted small">Snooze</span>
                  <button className="secondary" onClick={() => void snooze({ minutes: 10 })}>10 min</button>
                  <button className="secondary" onClick={() => void snooze({ minutes: 60 })}>1 hour</button>
                  <button className="secondary" onClick={() => void snooze({ until: "tomorrow" })}>Tomorrow</button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** The running timer, if any: which task, how long so far, and a stop button. */
function SidebarTimer({ api, version, openTask, onError }: { api: Api; version: number; openTask: (k: string) => void; onError: (e: unknown) => void }) {
  const [running, setRunning] = useState<RunningTimer | null>(null);
  const [offset, setOffset] = useState(0);
  const [, tick] = useState(0);
  useEffect(() => {
    api
      .timer()
      .then((t) => {
        setRunning(t.running);
        setOffset(t.now - Date.now() / 1000);
      })
      .catch(() => {});
  }, [api, version]);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [running]);
  if (!running || running.start === null) return null;
  const secs = Math.max(0, Date.now() / 1000 + offset - running.start);
  const clock = `${Math.floor(secs / 3600)}:${String(Math.floor((secs % 3600) / 60)).padStart(2, "0")}:${String(Math.floor(secs % 60)).padStart(2, "0")}`;
  return (
    <div className="side-timer" title={`Timing ${running.key} (${hm(secs / 60)})`}>
      <Icon name="timer" size={14} />
      <button className="link" onClick={() => openTask(running.key)}>
        <span className="task-key">{running.key}</span> {running.title}
      </button>
      <span className="timer-clock">{clock}</span>
      <button
        className="link small"
        aria-label="Stop the timer"
        onClick={async () => {
          try {
            await api.stopTimer();
            setRunning(null);
          } catch (e) {
            onError(e);
          }
        }}
      >
        <Icon name="stop" size={14} />
      </button>
    </div>
  );
}

function NewProject({ api, onClose, onCreated, onError }: { api: Api; onClose: () => void; onCreated: (p: Project) => void; onError: (e: unknown) => void }) {
  const [kind, setKind] = useState<"list" | "project">("list");
  const [templates, setTemplates] = useState<ListTemplate[]>([]);
  const [template, setTemplate] = useState("");
  useEffect(() => {
    api.listTemplates().then(setTemplates).catch(() => setTemplates([]));
  }, [api]);
  const chosen = templates.find((t) => t.id === template);
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [touched, setTouched] = useState(false);
  const suggested = name
    .split(/\s+/)
    .filter(Boolean)
    .map((w) => w[0])
    .join("")
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "");
  const k = touched ? key : (suggested.length >= 2 ? suggested : name.replace(/[^A-Za-z0-9]/g, "").slice(0, 4).toUpperCase()).slice(0, 10);
  return (
    <>
      <div className="drawer-scrim" onClick={onClose} />
      <form
        className="dialog card"
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            onCreated(await api.createProject({ key: kind === "list" && !touched ? "" : k, name: name.trim(), kind, template: kind === "list" && template ? template : undefined }));
          } catch (err) {
            onError(err);
          }
        }}
      >
        <h2>New list or project</h2>
        <div className="kind-pick" role="radiogroup" aria-label="A list or a project?">
          <button type="button" role="radio" aria-checked={kind === "list"} className={kind === "list" ? "on" : ""} onClick={() => setKind("list")}>
            <Icon name="listBullet" />
            <strong>A list</strong>
            <span className="muted small">Tick things off and drag them in order. Groceries, errands, ideas.</span>
          </button>
          <button type="button" role="radio" aria-checked={kind === "project"} className={kind === "project" ? "on" : ""} onClick={() => setKind("project")}>
            <Icon name="board" />
            <strong>A project</strong>
            <span className="muted small">Statuses, a board, sprints and a timeline. Work with stages and a team.</span>
          </button>
        </div>
        <p className="muted small">You can turn one into the other later without losing anything.</p>
        <label className="field">
          <span className="field-label">Name</span>
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder={kind === "list" ? "Groceries" : "Website relaunch"} />
        </label>
        {kind === "list" && templates.length > 0 && (
          <label className="field">
            <span className="field-label">Start from</span>
            <select
              value={template}
              onChange={(e) => {
                setTemplate(e.target.value);
                const t = templates.find((x) => x.id === e.target.value);
                if (t && !name.trim()) setName(t.name);
              }}
            >
              <option value="">An empty list</option>
              {templates.some((t) => !t.built_in) && (
                <optgroup label="Your templates">
                  {templates.filter((t) => !t.built_in).map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </optgroup>
              )}
              <optgroup label="Examples">
                {templates.filter((t) => t.built_in).map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </optgroup>
            </select>
            {chosen && (
              <span className="muted small">
                {chosen.description || `${chosen.items.length} items`} ({chosen.items.map((i) => i.title).slice(0, 4).join(", ")}
                {chosen.items.length > 4 ? "…" : ""})
              </span>
            )}
          </label>
        )}
        {kind === "project" && (
        <label className="field">
          <span className="field-label">Key</span>
          <input
            value={k}
            maxLength={10}
            onChange={(e) => {
              setTouched(true);
              setKey(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""));
            }}
          />
          <span className="muted small">Tasks are named after it: {k || "KEY"}-1, {k || "KEY"}-2…</span>
        </label>
        )}
        <div className="head-actions">
          <button className="primary" type="submit" disabled={!name.trim() || (kind === "project" && k.length < 2)}>
            Create
          </button>
          <button className="secondary" type="button" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </>
  );
}

function KeyPrompt({ error, onSubmit }: { error: string; onSubmit: (key: string) => void }) {
  const [value, setValue] = useState("");
  return (
    <form
      className="key-prompt"
      onSubmit={(e) => {
        e.preventDefault();
        if (value.trim()) onSubmit(value.trim());
      }}
    >
      <div className="brand big">
        <Logo />
        <p className="readout product">Tasks</p>
      </div>
      <p className="muted">
        Installed from the hub? Use its <strong>Open</strong> button: you're signed in with your hub account. Otherwise enter Tasks' API key
        (it sees everything): it's printed in the container logs on first start and saved to <code>/data/secrets/api_key</code>.
      </p>
      <input type="password" autoFocus placeholder="amy-..." value={value} onChange={(e) => setValue(e.target.value)} />
      <button type="submit" className="primary">
        Continue
      </button>
      {error && <p className="error">{error}</p>}
    </form>
  );
}

function Logo() {
  const suite = useSuiteTheme();
  usePrefs();
  if (suite?.brand.logo || suite?.brand.name) {
    return (
      <span className="brand-custom">
        {suite.brand.logo && <img className="brand-logo custom" src={suite.brand.logo} alt={suite.brand.name ?? "Logo"} />}
        {suite.brand.name && !suite.brand.logo && <span className="brand-name">{suite.brand.name}</span>}
      </span>
    );
  }
  return (
    <>
      <img className="brand-logo on-dark" src="/brand/amy-workspaice-lockup.svg" alt="Amy-WorkspAIce" />
      <img className="brand-logo on-light" src="/brand/amy-workspaice-lockup-light.svg" alt="Amy-WorkspAIce" />
    </>
  );
}
