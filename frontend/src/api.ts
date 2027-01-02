import type { LinkedFromAnswer, ShareableItem } from "@amy-workspaice/suite/links";
import { formatDate, timeZone } from "@amy-workspaice/suite/prefs";
import { personName, type PersonInfo } from "@amy-workspaice/suite/people";

const PREFIX = "amy.tasks.";

function storageGet(key: string): string {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function storageSet(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {}
}

export const getApiKey = () => storageGet(`${PREFIX}apiKey`);
export const setApiKey = (key: string) => storageSet(`${PREFIX}apiKey`, key);
export const getPref = (name: string) => storageGet(PREFIX + name);
export const setPref = (name: string, value: string) => storageSet(PREFIX + name, value);

/** The hub's Open button signs you in by passing the key after "#amy-key=". */
export function takeKeyFromUrl(): void {
  const match = window.location.hash.match(/amy-key=([^&]+)/);
  if (!match) return;
  setApiKey(decodeURIComponent(match[1]));
  history.replaceState(null, "", window.location.pathname + window.location.search);
}

/** The hub's Open button signs you in with your account: a one-time token after "#amy-id=",
 * exchanged here for a Tasks session (kept like a key). */
export async function takeIdentityFromUrl(): Promise<string> {
  const match = window.location.hash.match(/amy-id=([^&]+)/);
  if (!match) return "";
  history.replaceState(null, "", window.location.pathname + window.location.search);
  try {
    const resp = await fetch("/api/auth/hub", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: decodeURIComponent(match[1]) }),
    });
    const body = await resp.json();
    if (!resp.ok) return typeof body.detail === "string" ? body.detail : "Couldn't sign you in.";
    setApiKey(body.session);
    return "";
  } catch {
    return "Couldn't reach Tasks to sign you in.";
  }
}

let currentUser = "me";
export const setCurrentUser = (name: string) => {
  currentUser = name || "me";
};
export const isMe = (name?: string | null) => !!name && (name === "me" || name === currentUser);

export class AuthError extends Error {}

export const CLIENT = Math.random().toString(36).slice(2, 10);

export class Api {
  constructor(private key: string) {}

  authHeader() {
    return { Authorization: `Bearer ${this.key}` };
  }

  async raw(path: string, init: RequestInit = {}): Promise<Response> {
    const json = typeof init.body === "string";
    const resp = await fetch(path, {
      ...init,
      headers: { ...this.authHeader(), "X-Client": CLIENT, ...(json ? { "Content-Type": "application/json" } : {}), ...init.headers },
    });
    if (resp.status === 401) throw new AuthError("Invalid API key");
    if (!resp.ok) {
      let detail: unknown = await resp.text();
      try {
        detail = JSON.parse(detail as string).detail ?? detail;
      } catch {}
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return resp;
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const resp = await this.raw(path, init);
    return (resp.status === 204 ? undefined : await resp.json()) as T;
  }

  private send<T>(method: string, path: string, body?: unknown) {
    return this.request<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });
  }

  system = () => this.request<SystemInfo>("/api/system");
  me = () => this.request<Me>("/api/me");
  everyProject = () => this.request<AdminProject[]>("/api/admin/projects");
  progress = (days = 30) => this.request<Progress>(`/api/me/progress?days=${days}`);
  setProgress = (enabled: boolean) => this.send<Progress>("PUT", "/api/me/progress", { enabled });
  people = (names: string[]) =>
    this.request<{ people: Record<string, PersonInfo> }>(`/api/people/cards?u=${encodeURIComponent(names.join(","))}`).then((r) => r.people);
  users = () => this.request<{ username: string; role: string; last_seen: number }[]>("/api/users");
  shared = () => this.request<SharedWithMe>("/api/shared");
  linkedFrom = (ref: string) => this.request<LinkedFromAnswer>(`/api/links/from/${encodeURIComponent(ref)}`);
  askAccess = (ref: string) => this.send<{ asked: string }>("POST", `/api/links/ask/${encodeURIComponent(ref)}`);
  shareCheck = (ids: string[], person: string) => this.send<{ items: ShareableItem[] }>("POST", "/api/links/share-check", { ids, person });
  shareLinked = (ids: string[], person: string, role: string, items: { app: string; id: string }[]) =>
    this.send<{ shared: number; failed: string[] }>("POST", "/api/links/share-linked", { ids, person, role, items });
  shares = (type: ShareType, ref: string) => this.request<ShareInfo>(`/api/shares/${type}/${encodeURIComponent(ref)}`);
  share = (type: ShareType, ref: string, username: string, role: ShareRole) =>
    this.send<{ shares: Share[] }>("PUT", `/api/shares/${type}/${encodeURIComponent(ref)}`, { username, role });
  unshare = (type: ShareType, ref: string, username: string) =>
    this.send<{ shares: Share[] }>("DELETE", `/api/shares/${type}/${encodeURIComponent(ref)}?username=${encodeURIComponent(username)}`);
  transfer = (type: "project" | "note", ref: string, username: string) =>
    this.send<{ owner: string }>("POST", `/api/shares/${type}/${encodeURIComponent(ref)}/transfer`, { username });
  signOut = () => this.send<{ signed_out: boolean }>("POST", "/api/auth/sign-out");

  templates = (key: string) => this.request<Template[]>(`/api/projects/${key}/templates`);
  timeline = (key: string, includeDone = true, baseline = "") =>
    this.request<Timeline>(`/api/projects/${key}/timeline?include_done=${includeDone}${baseline ? `&baseline=${encodeURIComponent(baseline)}` : ""}`);
  baselines = (key: string) => this.request<BaselineInfo[]>(`/api/projects/${key}/baselines`);
  saveBaseline = (key: string, name: string) => this.send<BaselineInfo>("POST", `/api/projects/${key}/baselines`, { name });
  deleteBaseline = (key: string, id: string) => this.send<void>("DELETE", `/api/projects/${key}/baselines/${encodeURIComponent(id)}`);
  pushDependents = (ref: string, dryRun = false) => this.send<PushResult>("POST", `/api/tasks/${encodeURIComponent(ref)}/push-dependents`, { dry_run: dryRun });
  flow = (key: string, days = 90, type = "", label = "", epic = "", assignee = "") => {
    const q = new URLSearchParams({ days: String(days) });
    for (const [k, v] of Object.entries({ type, label, epic, assignee })) if (v) q.set(k, v);
    return this.request<Flow>(`/api/projects/${key}/flow?${q}`);
  };
  history = (key: string) => this.request<TaskHistory>(`/api/tasks/${encodeURIComponent(key)}/history`);
  automations = (key: string) => this.request<Automation[]>(`/api/projects/${key}/automations`);
  createAutomation = (key: string, body: AutomationInput) => this.send<Automation>("POST", `/api/projects/${key}/automations`, body);
  updateAutomation = (id: string, body: Partial<AutomationInput>) => this.send<Automation>("PATCH", `/api/automations/${id}`, body);
  deleteAutomation = (id: string) => this.send<void>("DELETE", `/api/automations/${id}`);
  automationPresets = (key: string) => this.request<AutomationPreset[]>(`/api/automation-presets?project=${encodeURIComponent(key)}`);
  runAutomation = (id: string, dryRun: boolean) => this.send<{ count: number; keys: string[]; ran: boolean }>("POST", `/api/automations/${id}/run${dryRun ? "?dry_run=true" : ""}`);
  automationRuns = (id: string) => this.request<AutomationRun[]>(`/api/automations/${id}/runs`);
  createTemplate = (key: string, body: Partial<Template>) => this.send<Template>("POST", `/api/projects/${key}/templates`, body);
  updateTemplate = (id: string, body: Partial<Template> & { new_link?: boolean }) => this.send<Template>("PATCH", `/api/templates/${id}`, body);
  deleteTemplate = (id: string) => this.send<void>("DELETE", `/api/templates/${id}`);
  taskFromTemplate = (id: string, fields: Partial<Task> = {}) => this.send<Task>("POST", `/api/templates/${id}/tasks`, { fields });
  forms = () => this.request<FormSummary[]>("/api/forms");
  overview = (key: string) => this.request<ProjectOverview>(`/api/projects/${key}/overview`);
  postUpdate = (key: string, status: StatusKind, body: string) => this.send<unknown>("POST", `/api/projects/${key}/updates`, { status, body });
  draftUpdate = (key: string) => this.send<{ status: StatusKind; body: string }>("POST", `/api/projects/${key}/updates/draft`);
  portfolio = () => this.request<PortfolioRow[]>("/api/portfolio");
  capture = (body: { title?: string; text?: string; url?: string }) => this.send<Task>("POST", "/api/capture", body);
  brainDump = (text: string) => this.send<{ tasks: { title: string; due?: string; priority?: string; project?: string }[] }>("POST", "/api/ai/brain-dump", { text });
  transcribe = async (audio: Blob) => {
    const form = new FormData();
    form.append("file", audio, "speech.webm");
    return (await (await this.raw("/api/transcribe", { method: "POST", body: form })).json()) as { text: string };
  };
  habits = () => this.request<Habit[]>("/api/habits");
  skipHabit = (key: string) => this.send<Habit>("POST", `/api/tasks/${key}/skip`);
  myNotify = () => this.request<NotifyPrefs>("/api/me/notify");
  saveMyNotify = (body: Partial<NotifyPrefs> & { ntfy_token?: string }) => this.send<NotifyPrefs>("PUT", "/api/me/notify", body);
  testMyNotify = () => this.send<{ sent: boolean }>("POST", "/api/me/notify/test");
  formRequests = (id: string) => this.request<FormRequests>(`/api/forms/${id}/requests`);
  memberForm = (token: string) => this.request<FormDef>(`/api/forms/${token}`);
  answerMemberForm = (token: string, answers: Record<string, string>) => this.send<FormReceipt>("POST", `/api/forms/${token}`, { answers });
  githubStatus = () => this.request<GitHubStatus>("/api/github");
  setGithubToken = (token: string) => this.send<GitHubStatus>("PUT", "/api/github", { token });
  clearGithubToken = () => this.send<GitHubStatus>("DELETE", "/api/github");
  taskGithub = (key: string) => this.request<GitHubLinks>(`/api/tasks/${key}/github`);
  jiraProjects = (site: JiraSite) => this.send<JiraPreview>("POST", "/api/import/jira/projects", site);
  jiraCsv = async (file: File) => {
    const form = new FormData();
    form.append("file", file, file.name || "jira.csv");
    return (await (await this.raw("/api/import/jira/csv", { method: "POST", body: form })).json()) as JiraPreview;
  };
  startJiraImport = (body: { cloud?: JiraSite; file?: string; projects: { jira: string; key: string }[]; attachments: boolean }) =>
    this.send<JiraJob>("POST", "/api/import/jira", body);
  jiraJob = (id: string) => this.request<JiraJob>(`/api/import/jira/${id}`);
  attach = async (key: string, file: File) => {
    const form = new FormData();
    form.append("file", file, file.name || "pasted-image.png");
    return (await (await this.raw(`/api/tasks/${key}/attachments`, { method: "POST", body: form })).json()) as Attachment;
  };
  attachmentBlob = async (key: string, id: string) => (await this.raw(`/api/tasks/${key}/attachments/${id}`)).blob();
  deleteAttachment = (key: string, id: string) => this.request<void>(`/api/tasks/${key}/attachments/${id}`, { method: "DELETE" });

  sidebar = () => this.request<Sidebar>("/api/sidebar");
  moveProject = (body: { project: string; after?: string; before?: string; position?: "first" | "last"; area?: string | null }) =>
    this.send<Sidebar>("POST", "/api/me/project-order/move", body);
  resetProjectOrder = () => this.send<Sidebar>("DELETE", "/api/me/project-order");
  createArea = (name: string) => this.send<Area>("POST", "/api/areas", { name });
  updateArea = (id: string, body: Partial<{ name: string; collapsed: boolean; after: string; position: "first" | "last" }>) => this.send<Area>("PATCH", `/api/areas/${id}`, body);
  deleteArea = (id: string) => this.send<void>("DELETE", `/api/areas/${id}`);
  sections = (key: string) => this.request<Section[]>(`/api/projects/${key}/sections`);
  createSection = (key: string, name: string, after?: string) => this.send<Section>("POST", `/api/projects/${key}/sections`, { name, after });
  updateSection = (id: string, body: Partial<{ name: string; archived: boolean; after: string; position: "first" | "last" }>) => this.send<Section>("PATCH", `/api/sections/${id}`, body);
  deleteSection = (id: string) => this.send<void>("DELETE", `/api/sections/${id}`);
  inboxWaiting = () => this.request<Task[]>("/api/inbox/waiting");
  counts = () => this.request<Counts>("/api/counts");
  triageHints = (keys: string[]) => this.request<TriageHint[]>(`/api/inbox/suggest?keys=${encodeURIComponent(keys.join(","))}`);
  aiTriage = (keys: string[]) => this.send<{ suggestions: { key: string; project: string; project_name: string; section: string | null; reason: string }[] }>("POST", "/api/ai/triage", { keys });
  quickPreview = (text: string, project?: string, section?: string) => this.send<QuickPreview>("POST", "/api/quick/preview", { text, project, section });
  bulk = (keys: string[], action: BulkAction, fields?: Partial<Task> & { project?: string; section?: string | null }) =>
    this.send<BulkResult>("POST", "/api/tasks/bulk", { keys, action, fields });
  moveToProject = (ref: string, project: string, section?: string | null) =>
    this.send<TaskDetail>("PATCH", `/api/tasks/${ref}`, section ? { project, section } : { project });
  projects = (archived = false) => this.request<Project[]>(`/api/projects${archived ? "?archived=true" : ""}`);
  project = (key: string) => this.request<Project & { sprints: Sprint[]; watching?: boolean; shared?: boolean }>(`/api/projects/${key}`);
  createProject = (body: { key: string; name: string; description?: string; kind?: ProjectKind; template?: string }) => this.send<Project>("POST", "/api/projects", body);
  updateProject = (key: string, body: Partial<{ name: string; description: string; statuses: Status[]; fields: FieldDef[]; github: string[]; archived: boolean; kind: ProjectKind }>) =>
    this.send<Project>("PATCH", `/api/projects/${key}`, body);
  boardSettings = (key: string) => this.request<BoardView>(`/api/projects/${key}/board-settings`);
  setBoardSettings = (key: string, settings: Partial<BoardSettings> | null, which: "mine" | "default" = "mine") =>
    this.send<BoardView>("PUT", `/api/projects/${key}/board-settings`, { settings, which });

  sprints = (key: string, closed = false) => this.request<Sprint[]>(`/api/projects/${key}/sprints${closed ? "?closed=true" : ""}`);
  createSprint = (key: string, body: Partial<Sprint> = {}) => this.send<Sprint>("POST", `/api/projects/${key}/sprints`, body);
  updateSprint = (id: string, body: Partial<Sprint> & { move_open_to?: string }) => this.send<Sprint>("PATCH", `/api/sprints/${id}`, body);

  tasks = (filters: Record<string, string | boolean | undefined>) => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) if (v !== undefined && v !== "") q.set(k, String(v));
    return this.request<Task[]>(`/api/tasks?${q}`);
  };
  task = (ref: string) => this.request<TaskDetail>(`/api/tasks/${ref}`);
  createTask = (body: Partial<Task> & { project: string; title: string }) => this.send<Task>("POST", "/api/tasks", body);
  quickAdd = (text: string, project?: string, section?: string) => this.send<Task>("POST", "/api/quick", { text, project, section });
  updateTask = (ref: string, body: Partial<Task>) => this.send<TaskDetail & { would_push?: PushMove[] }>("PATCH", `/api/tasks/${ref}`, body);
  moveTask = (ref: string, status: string, after: string | null) => this.send<Task>("POST", `/api/tasks/${ref}/move`, { status, after });
  view = (name: SmartView["view"], who: "me" | "amy" = "me", days = 28) => this.request<SmartView>(`/api/views/${name}?who=${who}&days=${days}`);
  planTask = (ref: string, day: string | null, evening = false, after?: string) => this.send<Task>("PUT", `/api/tasks/${ref}/plan`, { day, evening, after });
  find = (q: string, sort = "", group = "") =>
    this.request<FindResult>(`/api/find?q=${encodeURIComponent(q)}&sort=${encodeURIComponent(sort)}&group=${encodeURIComponent(group)}`);
  filters = () => this.request<SavedFilter[]>("/api/filters");
  saveFilter = (body: Partial<SavedFilter>) => this.send<SavedFilter>("POST", "/api/filters", body);
  updateFilter = (id: string, body: Partial<SavedFilter>) => this.send<SavedFilter>("PATCH", `/api/filters/${id}`, body);
  deleteFilter = (id: string) => this.request<void>(`/api/filters/${id}`, { method: "DELETE" });
  uncheckAll = (key: string) => this.send<{ project: string; reopened: number }>("POST", `/api/projects/${key}/uncheck`);
  saveListTemplate = (key: string, name: string) => this.send<ListTemplate>("POST", `/api/projects/${key}/list-template`, { name });
  listTemplates = () => this.request<ListTemplate[]>("/api/list-templates");
  deleteListTemplate = (id: string) => this.request<void>(`/api/list-templates/${id}`, { method: "DELETE" });
  reorderTask = (ref: string, after: string | null, last = false, more: { parent?: string | null; before?: string | null; section?: string | null } = {}) =>
    this.send<Task>("POST", `/api/tasks/${ref}/reorder`, { after, last, ...more });
  taskTitles = (keys: string[]) => this.request<TaskTitle[]>(`/api/tasks/titles?keys=${encodeURIComponent(keys.join(","))}`);
  completeTask = (ref: string, done = true) => this.send<Task>("POST", `/api/tasks/${ref}/complete?done=${done}`);
  comment = (ref: string, body: string) => this.send<Comment>("POST", `/api/tasks/${ref}/comments`, { body });
  deleteComment = (ref: string, id: string) => this.send<void>("DELETE", `/api/tasks/${ref}/comments/${id}`);
  deleteTask = (ref: string) => this.send<void>("DELETE", `/api/tasks/${ref}`);
  restoreTask = (id: string) => this.send<Task>("POST", `/api/tasks/${id}/restore`);
  purgeTask = (id: string) => this.send<void>("DELETE", `/api/tasks/${id}?forever=true`);

  notes = (project?: string, q = "", order: Record<string, string> = {}) =>
    this.request<NoteSummary[]>(`/api/notes?${new URLSearchParams({ ...(project ? { project } : {}), q, ...order })}`);
  note = (id: string) => this.request<Note>(`/api/notes/${id}`);
  createNote = (body: { title?: string; body?: string; project?: string }) => this.send<Note>("POST", "/api/notes", body);
  updateNote = (id: string, body: Partial<{ title: string; body: string; pinned: boolean; project: string | null }>) =>
    this.send<Note>("PATCH", `/api/notes/${id}`, body);
  deleteNote = (id: string) => this.send<void>("DELETE", `/api/notes/${id}`);
  restoreNote = (id: string) => this.send<Note>("POST", `/api/notes/${id}/restore`);
  purgeNote = (id: string) => this.send<void>("DELETE", `/api/notes/${id}?forever=true`);

  snooze = (ref: string, body: { minutes?: number; until?: "tomorrow" }) => this.send<Task>("POST", `/api/tasks/${ref}/snooze`, body);
  addRelation = (ref: string, relation: RelationKind, other: string) =>
    this.send<TaskDetail>("POST", `/api/tasks/${ref}/relations`, { relation, other });
  deleteRelation = (ref: string, id: string) => this.send<void>("DELETE", `/api/tasks/${ref}/relations/${id}`);
  timer = () => this.request<{ running: RunningTimer | null; now: number }>("/api/timer");
  startTimer = (ref: string) => this.send<RunningTimer>("POST", `/api/tasks/${ref}/timer`);
  stopTimer = () => this.send<{ stopped: RunningTimer | null }>("POST", "/api/timer/stop");
  logTime = (ref: string, body: { minutes: number; note?: string; day?: string }) => this.send<TimeEntry>("POST", `/api/tasks/${ref}/time`, body);
  deleteTime = (ref: string, id: string) => this.send<void>("DELETE", `/api/tasks/${ref}/time/${id}`);
  sprintReport = (id: string) => this.request<SprintReport>(`/api/sprints/${id}/report`);
  settings = () => this.request<AppSettings>("/api/settings");

  activity = (q: { project?: string; task?: string; types?: string; before?: number; limit?: number } = {}) => {
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== "") p.set(k, String(v));
    return this.request<{ events: PushEvent[]; last_id: number }>(`/api/activity?${p}`);
  };
  eventTypes = () => this.request<Record<string, string>>("/api/event-types");
  watch = (target: string, events?: string[]) => this.send<Watch>("POST", "/api/watches", { target, events });
  unwatch = (target: string) => this.send<void>("DELETE", `/api/watches?target=${encodeURIComponent(target)}`);
  watches = () => this.request<Watch[]>("/api/watches?watcher=me");
  notifications = (unread = false) => this.request<{ notifications: AppNotification[]; unread: number }>(`/api/notifications?unread=${unread}`);
  readNotifications = (ids?: number[]) => this.send<{ unread: number }>("POST", "/api/notifications/read", { ids });
  serviceKeys = () => this.request<ServiceKey[]>("/api/service-keys");
  createServiceKey = (body: { name: string; projects: string[]; role: string }) =>
    this.send<ServiceKey & { key: string }>("POST", "/api/service-keys", body);
  setServiceKeyScope = (id: string, body: { projects: string[]; role: string }) => this.send<ServiceKey>("PUT", `/api/service-keys/${id}`, body);
  rotateServiceKey = (id: string) => this.send<{ key: string }>("POST", `/api/service-keys/${id}/rotate`);
  revokeServiceKey = (id: string) => this.send<void>("DELETE", `/api/service-keys/${id}`);
  webhooks = () => this.request<Webhook[]>("/api/webhooks");
  webhook = (id: string, reveal = false) => this.request<Webhook & { deliveries: Delivery[] }>(`/api/webhooks/${id}?reveal=${reveal}`);
  createWebhook = (body: { name: string; url: string; events: string[]; project?: string | null }) => this.send<Webhook>("POST", "/api/webhooks", body);
  updateWebhook = (id: string, body: Partial<{ name: string; url: string; events: string[]; project: string | null; active: boolean; rotate_secret: boolean }>) =>
    this.send<Webhook>("PATCH", `/api/webhooks/${id}`, body);
  deleteWebhook = (id: string) => this.send<void>("DELETE", `/api/webhooks/${id}`);
  testWebhook = (id: string) => this.send<Delivery>("POST", `/api/webhooks/${id}/test`);
  redeliver = (id: string) => this.send<Delivery>("POST", `/api/deliveries/${id}/redeliver`);
  saveSettings = (body: Partial<AppSettings & { ntfy_token: string | null }>) => this.send<AppSettings>("PUT", "/api/settings", body);
  testNtfy = () => this.send<{ sent: boolean }>("POST", "/api/settings/ntfy/test");
  aiModels = () =>
    this.request<{
      configured: boolean;
      models: string[];
      selected: string | null;
      error?: string;
      suite_default?: { model: string | null; name: string | null } | null;
    }>("/api/ai/models");
  aiBreakdown = (task: string) => this.send<{ subtasks: { title: string; description: string }[] }>("POST", "/api/ai/breakdown", { task });
  aiDescribe = (task: string) => this.send<{ description: string }>("POST", "/api/ai/describe", { task });
  aiSprintSummary = (sprint: string) => this.send<{ summary: string }>("POST", "/api/ai/sprint-summary", { sprint });
  aiPlanDay = () => this.send<{ plan: string }>("POST", "/api/ai/plan-day");
  planner = (day: string) => this.request<DayPlan>(`/api/planner?day=${encodeURIComponent(day)}`);
  addBlock = (body: BlockIn) => this.send<Block>("POST", "/api/planner/blocks", body);
  updateBlock = (id: string, body: Partial<BlockIn>) => this.send<Block>("PATCH", `/api/planner/blocks/${id}`, body);
  deleteBlock = (id: string) => this.request<void>(`/api/planner/blocks/${id}`, { method: "DELETE" });
  suggestPlan = (day: string) => this.send<PlanSuggestion>("POST", `/api/planner/suggest?day=${encodeURIComponent(day)}`);
  acceptPlan = (day: string, blocks: BlockIn[]) => this.send<Block[]>("POST", "/api/planner/accept", { day, blocks });
  plannerPrefs = () => this.request<PlannerPrefs>("/api/me/planner");
  setPlannerPrefs = (body: Partial<PlannerPrefs>) => this.send<PlannerPrefs>("PUT", "/api/me/planner", body);
  calendars = () => this.request<CalendarSource[]>("/api/me/calendars");
  addCalendar = (body: { url: string; name?: string; color?: string }) => this.send<CalendarSource>("POST", "/api/me/calendars", body);
  refreshCalendar = (id: string) => this.send<CalendarSource>("POST", `/api/me/calendars/${id}/refresh`);
  deleteCalendar = (id: string) => this.request<void>(`/api/me/calendars/${id}`, { method: "DELETE" });
  calendarApp = () => this.request<CalendarApp>("/api/me/calendar-app");
  moveCalendars = () => this.send<CalendarMove>("POST", "/api/me/calendars/move");
  moveCalendarBack = (id: string) => this.send<CalendarSource>("POST", `/api/me/calendars/${id}/move-back`);
  calendarFeed = () => this.request<CalendarFeed>("/api/me/calendar-feed");
  newCalendarFeed = () => this.send<CalendarFeed>("POST", "/api/me/calendar-feed");
  stopCalendarFeed = () => this.request<void>("/api/me/calendar-feed", { method: "DELETE" });
  review = () => this.request<WeeklyReview>("/api/review");
  reviewStep = (step: string, done: boolean) => this.send<WeeklyReview>("PUT", `/api/review/steps/${step}`, { done });
  finishReview = (done = true) => this.send<WeeklyReview>("POST", "/api/review/finish", { done });
  reviewSummary = () => this.request<{ line: string | null; due: boolean; week: string }>("/api/review/summary");
  setReviewPrefs = (body: Partial<ReviewPrefs>) => this.send<ReviewPrefs>("PUT", "/api/me/review", body);
  aiWeekSummary = () => this.send<{ summary: string }>("POST", "/api/ai/week-summary");
  aiNoteTasks = (note: string) =>
    this.send<{ tasks: { title: string; due?: string; priority?: Priority; assignee?: string }[] }>("POST", "/api/ai/note-tasks", { note });

  search = (q: string) => this.request<{ tasks: Task[]; notes: NoteSummary[] }>(`/api/search?q=${encodeURIComponent(q)}`);
  trash = () => this.request<{ tasks: Task[]; notes: NoteSummary[] }>("/api/trash");
}

export type SystemInfo = { version: string; ai: boolean; trash_days: number; today: string; now: string; timezone: string };

export type FieldDef = { id: string; name: string; type: "text" | "number" | "date" | "select" | "checkbox"; options?: string[]; card?: boolean };

export type RepeatRule = { unit: "day" | "week" | "month" | "year"; every: number; days?: number[]; monthday?: number; from: "due" | "done" };

export type Link = {
  url: string;
  title: string;
  kind: "docs" | "sheets" | "slides" | "link";
  live_title?: string;
  missing?: boolean;
};

export type RelationKind = "blocks" | "blocked_by" | "duplicates" | "duplicated_by" | "relates";

export type TimeEntry = { id: string; task_id: string; start: number | null; end: number | null; minutes: number | null; day: string; note: string; author: string };

export type RunningTimer = TimeEntry & { key: string; title: string };

export type SprintReport = {
  sprint: Sprint;
  unit: "points" | "tasks";
  days: { date: string; remaining: number | null; ideal: number }[];
  committed: number;
  done: Brief[];
  not_done: Brief[];
  added: Brief[];
  minutes: number;
};

export type AppSettings = {
  ntfy_url?: string | null;
  ntfy_token_set?: boolean;
  digest_enabled?: boolean;
  digest_time?: string | null;
  app_url?: string | null;
  ai_model?: string | null;
  watch_assigned?: boolean | null;
};

export type PushEvent = {
  id: number;
  type: string;
  types: string[];
  kind: string;
  by: string;
  at: string;
  task?: { id: string; key: string; title: string; status_name: string; assignee: string; done: boolean; project_name?: string; project_kind?: ProjectKind };
  project?: { id: string; key: string; name: string };
  sprint?: { id: string; name: string };
  note?: { id: string; title: string };
  changes: { field: string; old: unknown; new: unknown }[];
  comment?: { body: string };
  link?: { relation?: string; other: string };
  minutes?: number;
};

export type Watch = { id: string; watcher: string; target_type: "task" | "project"; target_id: string; events: string[]; target?: { key: string; title?: string; name?: string } | null };

export type AppNotification = { id: number; title: string; message: string; task_key: string | null; created_at: number; read_at: number | null };

export type Webhook = {
  id: string;
  name: string;
  url: string;
  secret: string;
  events: string[];
  project_id: string | null;
  task_id: string | null;
  active: boolean;
  failures: number;
  disabled_reason: string | null;
  last_status: number | null;
  last_at: number | null;
  created_at: number;
};

export type Delivery = {
  id: string;
  event_id: number;
  event_type?: string;
  status: "pending" | "sending" | "ok" | "failed";
  attempts: number;
  next_at: number;
  response_status: number | null;
  error: string | null;
  created_at: number;
};

/** Your progress stats (AMY-112); only the switch when they're off. */
export type Block = {
  id: string;
  day: string;
  start: string;
  end: string;
  minutes: number;
  title: string;
  task: string | null;
  done: boolean;
  project: string | null;
};
export type BlockIn = { day?: string; start?: string | number; minutes?: number; task?: string; title?: string };
export type CalendarEvent = {
  uid: string;
  title: string;
  start: string;
  end: string;
  all_day: boolean;
  location: string;
  source: string;
  source_name: string;
  color: string;
  busy?: boolean;
};
export type PlannerPrefs = { work_start: string; work_end: string; estimate_hours: boolean };
export type CalendarSource = { id: string; name: string; color: string; fetched_at: number | null; error: string | null; moved?: boolean };
export type CalendarApp = { linked: boolean; error: string | null };
export type CalendarMove = { moved: { id: string; name: string }[]; failed: { id: string; name: string; error: string }[] };
export type PlanTask = { key: string; title: string; minutes: number; due: string | null; project: string | null };
export type DayPlan = {
  day: string;
  blocks: Block[];
  events: CalendarEvent[];
  unscheduled: PlanTask[];
  prefs: PlannerPrefs;
  calendars: CalendarSource[];
  calendar_app?: CalendarApp;
};
export type PlanSuggestion = { day: string; blocks: { task: string; title: string; start: string; minutes: number }[]; left_over: PlanTask[] };
export type CalendarFeed = { on: boolean; path: string | null; url: string | null };
export type ReviewItem = {
  key: string;
  title?: string;
  name?: string;
  due?: string | null;
  start?: string | null;
  project?: string | null;
  blocked_since?: number | null;
  blocked_reason?: string | null;
  someday?: boolean;
  kind?: string;
  open?: number;
  quiet_days?: number;
};
export type ReviewStep = { id: string; name: string; hint: string; items: ReviewItem[]; done: boolean };
export type ReviewPrefs = { day: number; time: string; remind: boolean };
export type WeeklyReview = {
  week: string;
  today: string;
  steps: ReviewStep[];
  progress: { done: number; total: number };
  started: boolean;
  finished: boolean;
  due: boolean;
  prefs: ReviewPrefs;
  report: {
    since: string;
    finished: { key: string; title: string; project: string | null }[];
    stats_on: boolean;
    stats: { finished: number; week_before: number; streak: number; best_streak: number; by_project: { key: string; name: string; count: number }[] } | null;
  };
};

export type Progress =
  | { enabled: false }
  | {
      enabled: true;
      days: { date: string; count: number }[];
      weeks: { start: string; count: number }[];
      by_project: { key: string; name: string; count: number }[];
      by_label: { label: string; count: number }[];
      streak: { current: number; best: number; since: string };
      totals: { today: number; this_week: number; last_week: number; period: number; per_day: number };
    };
export type Status = { id: string; name: string; category: "todo" | "doing" | "done" };
/** The board's Blocked column: tasks waiting on another task or on something written in blocked_reason. */
export type Column = { id: string; name: string; category: Status["category"] | "blocked" };

export type ProjectKind = "list" | "project";
export type TaskPlan = { day: string; evening: boolean } | null;
export type TodayGroup = { id: "overdue" | "today" | "evening" | "habits" | "blocked"; name: string; tasks: Task[] };
export type UpcomingItem = { task: Task; kind: "due" | "start" | "repeat" };
export type SmartView =
  | { view: "today"; today: string; groups: TodayGroup[] }
  | { view: "upcoming"; today: string; days: { date: string; items: UpcomingItem[] }[] }
  | { view: "anytime" | "someday" | "logbook"; today: string; tasks: Task[] };
export const FILTER_SORTS = { "": "List order", due: "Due date", priority: "Priority", created: "Newest", updated: "Last changed", title: "Title", blocked: "Blocked longest" } as const;
export const FILTER_GROUPS = { "": "No groups", list: "List or project", due: "Due day", assignee: "Assignee", priority: "Priority" } as const;
export type FilterSort = keyof typeof FILTER_SORTS;
export type FilterGroup = keyof typeof FILTER_GROUPS;
export type FindResult = {
  query: string;
  description: string;
  count: number;
  tasks: Task[];
  sort: FilterSort;
  group: FilterGroup;
  groups: { id: string; name: string; ids: string[] }[];
};
export const FILTER_COLORS = ["magenta", "cyan", "violet", "amber", "green", "red"] as const;
export type SavedFilter = {
  id: string;
  name: string;
  query: string;
  color: string;
  pinned: boolean;
  sort: FilterSort;
  group: FilterGroup;
  count?: number;
  description?: string;
  error?: string;
};
export type ListItem = { title: string; labels: string[]; checklist?: string[]; children: ListItem[] };
export type ListTemplate = { id: string; name: string; description: string; items: ListItem[]; built_in: boolean };
export type Project = {
  id: string;
  key: string;
  kind: ProjectKind;
  name: string;
  description: string;
  statuses: Status[];
  fields: FieldDef[];
  github?: string[];
  archived_at: number | null;
  owner?: string | null;
  personal?: number;
  role?: Role | null;
  /** Your own place for it in the sidebar (AMY-181), and its area (AMY-97). */
  order?: number;
  area?: string | null;
};

export type Area = { id: string; name: string; rank: number; collapsed: boolean };
export type Sidebar = { areas: Area[]; projects: { id: string; key: string; area: string | null; order: number }[] };
export type Section = { id: string; project_id: string; name: string; rank: number; archived_at: number | null; open: number };
export type QuickToken = { field: "priority" | "label" | "assignee" | "project" | "section" | "repeat" | "remind" | "start" | "due" | "someday"; text: string; value: string | boolean };
export type QuickPreview = {
  title: string;
  tokens: QuickToken[];
  project: { key: string; name: string; kind: ProjectKind } | null;
  section?: { name: string; new: boolean };
  error?: string;
};
export type BulkAction = "update" | "move" | "complete" | "reopen" | "delete" | "restore";
export type BulkResult = { done: { key: string; id: string; title: string }[]; failed: { key: string; error: string }[]; before: Record<string, Record<string, unknown>> };
export type Counts = { inbox: number; inbox_key: string; today: number };
export type TriageHint = { key: string; title: string; suggestions: { project: string; project_name: string; section: string | null; reason: string }[] };

export type CardPart = "epic" | "fields" | "labels" | "type" | "priority" | "checklist" | "subtasks" | "points" | "due" | "assignee";
/** How a project's board looks (AMY-117): the project's default, and each person's own. */
export type BoardSettings = {
  hidden: string[];
  group: "none" | "epic" | "assignee" | "priority" | "type" | "label";
  sort: "rank" | "priority" | "due" | "created" | "updated" | "title";
  done_days: number;
  compact: boolean;
  card_hide: CardPart[];
  blocked_column: boolean;
  hide_empty: boolean;
  hide_empty_columns: boolean;
};
export type BoardView = {
  project: string;
  default: Partial<BoardSettings>;
  mine: Partial<BoardSettings> | null;
  effective: BoardSettings;
  can_set_default: boolean;
};

export type Role = "owner" | "editor" | "viewer" | "guest";
export type ShareRole = "viewer" | "editor";
export type ShareType = "project" | "task" | "note";
export type Share = { username: string; role: ShareRole; created_at: number; created_by: string };
export type ShareInfo = { owner: string | null; role: Role | null; can_share: boolean; shares: Share[] };
export type StatusKind = "on_track" | "at_risk" | "off_track";
export type ProjectOverview = {
  project: { key: string; name: string; description?: string };
  counts: { open: number; done: number; total: number; overdue: number; blocked: number; unassigned: number };
  by_status: { status: string; name: string; category: Status["category"]; count: number }[];
  epics: { key: string; title: string; done: number; total: number; closed: boolean; due: string | null; late: boolean }[];
  milestones: { key: string; title: string; due: string | null; done: boolean; late: boolean }[];
  recent: { key: string; title: string; author: string; field: string; old: string | null; new: string | null; at: number }[];
  status: { status: StatusKind; body: string; author: string; created_at: number } | null;
  workload: { weeks: string[]; people: { who: string; overdue: number; later: number; undated: number; weeks: number[]; estimate: number; open: number }[] };
};
export type PortfolioRow = {
  key: string;
  name: string;
  owner: string | null;
  done: number;
  total: number;
  overdue: number;
  blocked: number;
  status: StatusKind | null;
  status_at: number | null;
  next_milestone: { key: string; title: string; due: string } | null;
};

export type Habit = { key: string; title: string; streak: number; best: number; done: number; skipped: number; missed: number; due: string | null; late: boolean; history: Record<string, "done" | "skipped" | "missed"> };

export type Reminder = { at: string } | { before: number; of: "due" | "start" };

export function reminderText(r: Reminder): string {
  if ("at" in r) return r.at.replace("T", " ");
  if (r.before === 0) return `on the ${r.of} date`;
  for (const [size, word] of [[10080, "week"], [1440, "day"], [60, "hour"], [1, "minute"]] as const) {
    if (r.before % size === 0) {
      const n = r.before / size;
      return `${n} ${word}${n === 1 ? "" : "s"} before ${r.of}`;
    }
  }
  return `${r.before} minutes before ${r.of}`;
}

export type NotifyPrefs = { ntfy_url: string | null; ntfy_token_set: boolean; digest_enabled: boolean; digest_time: string; suite_notifications?: boolean };

export type FormSummary = {
  id: string;
  name: string;
  intro: string;
  mode: FormMode;
  project: string;
  project_name: string;
  link: string | null;
  can_edit: boolean;
  requests: number | null;
  last_request_at: number | null;
  files_under: string | null;
};
export type FormRequests = {
  form: { id: string; name: string; project: string };
  requests: { key: string | null; title: string | null; status: string | null; done: boolean; gone: boolean; by: string; at: number }[];
};

export type AdminProject = {
  key: string;
  name: string;
  kind: string;
  owner: string | null;
  personal: boolean;
  archived: boolean;
  shares: { username: string; role: string }[];
};

export type Me = {
  username: string;
  role: "admin" | "member" | "service";
  service: boolean;
  owner: string | null;
  accounts: boolean;
  personal_project: string | null;
};
type SharedMeta = { role: ShareRole; shared_by: string; shared_at: number };
export type SharedWithMe = {
  projects: ({ id: string; key: string; name: string; owner: string | null } & SharedMeta)[];
  tasks: ({ id: string; key: string; title: string; status: string; due: string | null; done_at: number | null; project_id: string } & SharedMeta)[];
  notes: ({ id: string; title: string; owner: string | null; updated_at: number } & SharedMeta)[];
};

export type Sprint = {
  id: string;
  project_id: string;
  name: string;
  goal: string;
  start: string | null;
  end: string | null;
  state: "planned" | "active" | "closed";
};

/** A project's "when this, then that" rule (AMY-111). */
export type AutomationTrigger = {
  on: "status" | "created" | "completed" | "overdue" | "due_soon" | "assigned" | "unassigned" | "commented" | "labeled" | "subtasks_done";
  status?: string;
  from_form?: boolean;
  days?: number;
  to?: string;
  label?: string;
};
export type AutomationPreset = { id: string; name: string; trigger: AutomationTrigger; conditions?: AutomationInput["conditions"]; actions: AutomationAction[] };
export type AutomationAction = { do: "assign" | "label" | "move" | "priority" | "comment" | "follow_up"; value: string };
export type AutomationInput = {
  name?: string;
  enabled?: boolean;
  trigger: AutomationTrigger;
  conditions?: { label?: string; type?: TaskType; priority?: Priority; title_has?: string; assignee?: string; field?: string; field_value?: string };
  actions: AutomationAction[];
};
export type Automation = AutomationInput & { id: string; name: string; enabled: boolean; runs: number; last_run_at: number | null; created_by: string };
export type AutomationRun = { task_key: string; at: number; ok: boolean; message: string };
export type TimelineItem = Pick<Task, "id" | "key" | "title" | "type" | "status" | "priority" | "assignee" | "parent_id" | "start" | "due" | "someday" | "blocked" | "created_at" | "done_at" | "estimate"> & {
  category: Status["category"];
  started_at: number | null;
};
export type BaselineChange = { id: string; key: string; title: string; was: [string | null, string | null]; now: [string | null, string | null]; days: number };
export type BaselineInfo = { id: string; name: string; created_by: string; created_at: number; tasks: number };
export type BaselineCompare = {
  id: string;
  name: string;
  created_at: number;
  created_by: string;
  dates: Record<string, [string | null, string | null]>;
  slipped: BaselineChange[];
  early: BaselineChange[];
  added: { id: string; key: string; title: string }[];
  finish_then: string | null;
  finish_now: string | null;
};
export type Timeline = {
  project: { key: string; name: string; statuses: Status[] };
  today: string;
  items: TimelineItem[];
  links: { from: string; to: string }[];
  critical: string[];
  baseline: BaselineCompare | null;
};
export type PushMove = { key: string; title: string; start: string | null; due: string | null; was_start: string | null; was_due: string | null; days: number };
export type PushResult = { key: string; moves: PushMove[]; locked: string[]; applied: boolean };
export type KeepingUp = {
  weeks: { week: string; opened: number; closed: number; net: number }[];
  opened: number;
  closed: number;
  net: number;
  close_rate: number | null;
  open_now: number;
};
export type FlowSummary = { count: number; avg: number; median: number; p85: number };
export type Flow = {
  project: { key: string; name: string; statuses: Status[] };
  days: number;
  since: string;
  today: string;
  filter: { type: string | null; label: string | null; epic: string | null; assignee: string | null };
  finished: number;
  in_progress: number;
  cycle: FlowSummary | null;
  lead: FlowSummary | null;
  by_type: ({ type: string } & FlowSummary)[];
  in_status: { status: string; name: string; category: Status["category"]; tasks: number; avg_days: number; share: number }[];
  throughput: { week: string; done: number }[];
  keeping_up: KeepingUp;
  cfd: { date: string; counts: Record<string, number> }[];
};
export type HistoryEvent = {
  at: number;
  author: string;
  field: string;
  old: string | null;
  new: string | null;
  kind: "created" | "started" | "moved" | "done" | "reopened" | "scheduled" | "change";
  old_name?: string;
  new_name?: string;
};
export type TaskHistory = {
  key: string;
  created_at: number;
  started_at: number | null;
  done_at: number | null;
  start: string | null;
  due: string | null;
  waited: number;
  worked: number | null;
  in_status: { status: string; name: string; category: Status["category"]; seconds: number }[];
  events: HistoryEvent[];
};
export type Priority = "urgent" | "high" | "medium" | "low" | "none";
export type TaskType = "task" | "bug" | "story" | "epic" | "milestone";

export type TaskTitle = { ref: string; key: string; title: string; kind: ProjectKind; done: boolean };

export type Task = {
  id: string;
  key: string;
  project_id: string;
  project_key: string;
  project_kind?: ProjectKind;
  project_name?: string;
  plan?: TaskPlan;
  number: number;
  title: string;
  description: string;
  type: TaskType;
  status: string;
  priority: Priority;
  assignee: string;
  labels: string[];
  due: string | null;
  start: string | null;
  someday: boolean;
  estimate: number | null;
  sprint_id: string | null;
  parent_id: string | null;
  parent_key?: string | null;
  section_id?: string | null;
  section?: string | null;
  rank: number;
  checklist: { text: string; done: boolean }[];
  created_at: number;
  updated_at: number;
  created_by: string;
  updated_by: string;
  done_at: number | null;
  deleted_at: number | null;
  subtasks: number;
  comment_count: number;
  repeat: RepeatRule | null;
  series_id: string | null;
  remind_at: string | null;
  reminders?: Reminder[];
  habit?: boolean;
  reminded: boolean;
  custom: Record<string, string | number | boolean>;
  links: Link[];
  blocked: boolean;
  blocked_reason: string | null;
  blocked_since: number | null;
  minutes: number;
};

export type Brief = Pick<Task, "id" | "key" | "title" | "status" | "priority" | "assignee" | "due" | "done_at" | "type" | "blocked">;

export type Comment = { id: string; task_id: string; author: string; body: string; created_at: number };

export type QuestionKind = "short" | "long" | "choice" | "date" | "priority";
export type Question = { id?: string; label: string; kind: QuestionKind; to: string; required?: boolean; help?: string; options?: string[] };
export type FormMode = "off" | "members" | "public";
export type Template = {
  id: string;
  project_id: string;
  name: string;
  intro: string;
  defaults: Partial<Pick<Task, "title" | "description" | "type" | "priority" | "labels" | "assignee" | "status" | "parent_id" | "checklist">>;
  questions: Question[];
  form: FormMode;
  form_token: string;
};
export type FormQuestion = Question & { id: string; required: boolean };
export type FormDef = { name: string; intro: string; questions: FormQuestion[]; project: string; mode: FormMode };
export type FormReceipt = { key: string; title: string; status_url: string };
export type FormStatus = { key?: string; title?: string; status?: string; done?: boolean; project?: string; updated_at?: number; gone?: boolean };

/** Public forms work without signing in. */
export async function publicForm<T>(path: string, body?: unknown): Promise<T> {
  const resp = await fetch(`/api/public/forms/${path}`, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Something went wrong");
  return data as T;
}

export type JiraSite = { site: string; email: string; token: string };
export type JiraPreview = {
  source: string;
  file?: string;
  projects: { key: string; name: string; issues?: number; statuses?: string[]; suggested: string; resume: boolean }[];
};
export type JiraJob = {
  id: string;
  state: "running" | "done" | "failed";
  step: string;
  done: number;
  total: number;
  projects: { jira: string; key: string; name: string; imported: number; skipped: number }[];
  warnings: string[];
  kept_names: string[];
  error: string;
};
export type GitHubStatus = { token_set: boolean; login: string | null; source: "env" | "ui" | null };
export type GitHubLinks = {
  sources: string[];
  pulls: { repo: string; number: number; title: string; state: "open" | "draft" | "merged" | "closed"; author: string | null; url: string }[];
  commits: { repo: string | null; sha: string; message: string; author: string | null; date: string | null; url: string }[];
  branches: { repo: string; name: string; url: string }[];
  error?: string;
  partial?: boolean;
};

export type Attachment = { id: string; task_id: string; name: string; mime: string; size: number; author: string; created_at: number };

export type TaskDetail = Task & {
  comments: Comment[];
  attachments: Attachment[];
  activity: { author: string; field: string; old: string | null; new: string | null; at: number }[];
  children: Brief[];
  parent: Brief | null;
  sprint: Sprint | null;
  repeat_text: string;
  relations: { id: string; relation: string; task: Brief }[];
  aliases?: string[];
  time_entries: TimeEntry[];
  watchers?: string[];
  watching?: boolean;
  role?: Role | null;
  shared?: boolean;
  from_form?: { form: string; form_id: string; by: string; at: number } | null;
};

export type NoteSummary = {
  id: string;
  project_id: string | null;
  title: string;
  preview: string;
  pinned: boolean;
  version: number;
  updated_at: number;
  updated_by: string;
  deleted_at: number | null;
};

export type Note = Omit<NoteSummary, "preview"> & { body: string; owner?: string | null; role?: Role | null; shared?: boolean };

export type ChangeEvent = {
  kind: "task" | "note" | "project" | "sprint" | "reminder" | "timer" | "notification" | "share";
  type: string;
  id: string;
  project?: string;
  by?: string;
  client?: string | null;
  key?: string;
  title?: string;
  due?: string | null;
  watcher?: string;
  message?: string;
};

export function hm(minutes: number): string {
  const m = Math.round(minutes);
  return m >= 60 ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m` : `${m}m`;
}

export function whoDid(by: string): string {
  return by === "amy" ? "Amy" : by === "you" || isMe(by) ? "You" : personName(by);
}

/** A real member (not Amy, "you" or the signed-in person), who has a Directory card to show. */
export function isMember(name: string): boolean {
  return !!name && name !== "amy" && name !== "you" && name !== "me" && !isMe(name);
}

export function person(a: string): string {
  return isMe(a) ? "Me" : a === "amy" ? "Amy" : personName(a);
}

export function ago(ts: number): string {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 7 * 86400) return `${Math.floor(s / 86400)} days ago`;
  return formatDate(ts);
}

/** Today's date where the person is: their time zone from Home's preferences (AMY-263), else
 * the browser's. */
export function localToday(): string {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", { timeZone: timeZone(), year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date()).map((p) => [p.type, p.value]),
  );
  return `${parts.year}-${parts.month}-${parts.day}`;
}

/** "Today", "Tomorrow", "Fri 5 Dec", with how late it is. */
export function dueLabel(due: string): { text: string; tone: "late" | "soon" | "" } {
  const today = localToday();
  const days = Math.round((Date.parse(due) - Date.parse(today)) / 86400000);
  if (days === 0) return { text: "Today", tone: "soon" };
  if (days === 1) return { text: "Tomorrow", tone: "soon" };
  if (days === -1) return { text: "Yesterday", tone: "late" };
  const d = new Date(`${due}T00:00:00`);
  const text = d.toLocaleDateString(undefined, { weekday: days > -7 && days < 7 ? "short" : undefined, day: "numeric", month: "short", year: d.getFullYear() !== new Date().getFullYear() ? "numeric" : undefined });
  return { text, tone: days < 0 ? "late" : "" };
}

/** A key for scripts and agents, acting as a named bot on chosen projects. */
export type ServiceKey = {
  id: string;
  name: string;
  hint: string;
  created_by: string;
  created_at: number;
  last_used_at: number | null;
  /** A service account managed in the hub (its key is rotated and revoked there). */
  from_hub: boolean;
  projects: { key: string; name: string; role: string }[];
};
