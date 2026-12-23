import { enhance } from "@amy-workspaice/suite/code";
import { useEffect, useMemo, useRef, useState } from "react";
import { Avatar, personName } from "@amy-workspaice/suite/people";
import { dueLabel, isMember, localToday, person, type Api, type Priority, type Project, type PushMove, type QuickPreview, type QuickToken, type Task, type TaskTitle } from "./api";
import { Icon } from "@amy-workspaice/suite/icons";
import { render } from "./markdown";

export const PRIORITIES: { id: Priority; name: string }[] = [
  { id: "urgent", name: "Urgent" },
  { id: "high", name: "High" },
  { id: "medium", name: "Medium" },
  { id: "low", name: "Low" },
  { id: "none", name: "No priority" },
];

export function PriorityMark({ p }: { p: Priority }) {
  if (p === "none") return null;
  const bars = { urgent: 4, high: 3, medium: 2, low: 1 }[p];
  return (
    <span className={`prio prio-${p}`} title={`${p[0].toUpperCase()}${p.slice(1)} priority`} aria-label={`${p} priority`}>
      {p === "urgent" ? "!" : [1, 2, 3].map((i) => <i key={i} className={i <= bars ? "on" : ""} />)}
    </span>
  );
}

export function TypeMark({ t }: { t: Task["type"] }) {
  if (t === "task") return null;
  return <span className={`type type-${t}`}>{t === "bug" ? "Bug" : t === "story" ? "Story" : t === "milestone" ? "Milestone" : "Epic"}</span>;
}

export function Due({ due, done }: { due: string | null; done?: boolean }) {
  if (!due) return null;
  const d = dueLabel(due);
  return (
    <span className={`due ${done ? "" : d.tone}`} title={due}>
      <Icon name="calendar" size={12} /> {d.text}
    </span>
  );
}

export function Assignee({ a }: { a: string }) {
  if (!a) return null;
  if (isMember(a))
    return (
      <span className="who-photo" title={`Assigned to ${personName(a)}`}>
        <Avatar username={a} size={20} />
      </span>
    );
  return (
    <span className={`who ${a === "amy" ? "amy" : ""}`} title={`Assigned to ${person(a)}`}>
      {person(a).slice(0, 1).toUpperCase()}
    </span>
  );
}

/** One task as a line: checkbox, key, title, and its details. */
export function TaskRow({
  task,
  done,
  onToggle,
  onOpen,
  statusName,
  extra,
  where,
  className = "",
  rowProps,
}: {
  task: Task;
  extra?: React.ReactNode;
  where?: string;
  className?: string;
  rowProps?: React.HTMLAttributes<HTMLLIElement> & Record<`data-${string}`, string | undefined>;
  done: boolean;
  onToggle: () => void;
  onOpen: () => void;
  statusName?: string;
}) {
  const checks = task.checklist.length;
  return (
    <li className={`task-row ${done ? "done" : ""} ${className}`} data-task-key={task.key} data-task-id={task.id} data-task-done={done ? "1" : "0"} {...rowProps}>
      <button className={`check ${done ? "on" : ""}`} aria-label={done ? `Reopen ${task.key}` : `Complete ${task.key}`} onClick={onToggle}>
        {done && <Icon name="check" size={12} />}
      </button>
      <button className="task-open" onClick={onOpen}>
        {task.project_kind !== "list" && <span className="task-key">{task.key}</span>}
        <PriorityMark p={task.priority} />
        <TypeMark t={task.type} />
        <span className="task-title">{task.title}</span>
        <span className="task-meta">
          {statusName && !done && <span className="chip">{statusName}</span>}
          <Marks task={task} done={done} />
          {task.labels.map((l) => (
            <span key={l} className="label">
              #{l}
            </span>
          ))}
          {checks > 0 && (
            <span className="muted small">
              <Icon name="listTask" size={12} /> {task.checklist.filter((c) => c.done).length}/{checks}
            </span>
          )}
          {task.comment_count > 0 && (
            <span className="muted small">
              <Icon name="comment" size={12} /> {task.comment_count}
            </span>
          )}
          <Due due={task.due} done={done} />
          <Assignee a={task.assignee} />
          {where && <span className="where small">{where}</span>}
        </span>
      </button>
      {extra}
    </li>
  );
}

const CHIP: Record<QuickToken["field"], (v: string) => string> = {
  priority: (v) => `!${v}`,
  label: (v) => `#${v}`,
  assignee: (v) => `@${v}`,
  project: (v) => `+${v}`,
  section: (v) => `In ${v}`,
  repeat: (v) => `Repeats ${v}`,
  remind: (v) => `Reminder ${v}`,
  start: (v) => `Starts ${shortDay(v)}`,
  due: (v) => `Due ${shortDay(v)}`,
  someday: () => "Someday",
};

function shortDay(iso: string) {
  const d = new Date(`${iso}T00:00`);
  return isNaN(+d) ? iso : d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

/** "Call the bank tomorrow !high #finance @amy +HOME /Bills" → a task. While typing, what's
 * understood shows as chips that can be clicked away (AMY-96); pasting several lines offers
 * one task per line. */
export function QuickAdd({ api, project, section, onAdded, onError, placeholder, autoFocus, preview = true }: {
  api: Api;
  project?: string;
  section?: string;
  onAdded: (t: Task) => void;
  onError: (e: unknown) => void;
  placeholder?: string;
  autoFocus?: boolean;
  preview?: boolean;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [seen, setSeen] = useState<QuickPreview | null>(null);
  const [lines, setLines] = useState<string[] | null>(null);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!preview || !text.trim()) {
      setSeen(null);
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      api
        .quickPreview(text, project, section)
        .then((p) => live && setSeen(p))
        .catch(() => live && setSeen(null));
    }, 200);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [api, text, project, section, preview]);

  async function add(lineList: string[]) {
    setBusy(true);
    try {
      for (const line of lineList) onAdded(await api.quickAdd(line, project, section));
      setText("");
      setLines(null);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
      input.current?.focus();
    }
  }

  function drop(tok: QuickToken) {
    const i = text.toLowerCase().indexOf(tok.text.toLowerCase());
    if (i < 0) return;
    setText((text.slice(0, i) + text.slice(i + tok.text.length)).replace(/\s{2,}/g, " ").trim() + " ");
    input.current?.focus();
  }

  const elsewhere = seen?.project && seen.project.key !== project;
  return (
    <form
      className="quick-add"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim()) void add([text.trim()]);
      }}
    >
      <Icon name="plus" />
      <input
        ref={input}
        value={text}
        readOnly={busy}
        autoFocus={autoFocus}
        onChange={(e) => setText(e.target.value)}
        onPaste={(e) => {
          const many = e.clipboardData.getData("text").split(/\r?\n/).map((l) => l.replace(/^\s*(?:[-*•]|\d+[.)]|\[[ x]\])\s*/i, "").trim()).filter(Boolean);
          if (many.length > 1) {
            e.preventDefault();
            setLines(many.slice(0, 100));
          }
        }}
        placeholder={placeholder ?? "Add a task: Pay rent friday !high #home @me"}
        aria-label="Add a task"
      />
      <span className="quick-hint muted small" title="!urgent !high !medium !low · #label · @me @amy · +LIST · /Section · today, tomorrow, friday, dec 5, in 3 days · every monday · remind 9am · someday">
        ?
      </span>
      {(seen?.tokens.length || elsewhere || seen?.error) && !lines ? (
        <div className="quick-chips" aria-live="polite">
          {seen!.error && <span className="chip error">{seen!.error}</span>}
          {elsewhere && !seen!.tokens.some((t) => t.field === "project") && (
            <span className="chip quiet" title="Where it goes">
              <Icon name="inbox" size={12} /> {seen!.project!.name}
            </span>
          )}
          {seen!.tokens.map((tok, n) => (
            <button key={`${tok.field}-${n}`} type="button" className={`chip chip-${tok.field}`} title={`From "${tok.text}" — click to take it out`} onClick={() => drop(tok)}>
              {tok.field === "project" && seen!.project ? `In ${seen!.project.name}` : tok.field === "section" && seen!.section ? `${seen!.section.new ? "New section " : "In "}${seen!.section.name}` : CHIP[tok.field](String(tok.value))}
              <Icon name="close" size={10} />
            </button>
          ))}
          {seen!.title && seen!.tokens.length > 0 && <span className="muted small quick-title">“{seen!.title}”</span>}
        </div>
      ) : null}
      {lines && (
        <div className="quick-lines" role="group" aria-label="Pasted lines">
          <span className="small">Pasted {lines.length} lines.</span>
          <button type="button" className="secondary small" disabled={busy} onClick={() => void add(lines)}>
            Add {lines.length} tasks
          </button>
          <button
            type="button"
            className="link small"
            onClick={() => {
              setText(lines.join(" "));
              setLines(null);
            }}
          >
            Make it one task
          </button>
          <button type="button" className="link small" onClick={() => setLines(null)}>
            Cancel
          </button>
        </div>
      )}
    </form>
  );
}

/** Loads attached images by id; images in Markdown need it to show `attachment:` pictures. */
export type AttachmentLoader = (id: string) => Promise<Blob>;

/** Open a fetched file in a new tab (images, PDFs, text) or download it (anything else). */
export async function openBlob(blob: Promise<Blob>, name: string, download = false) {
  const b = await blob;
  const url = URL.createObjectURL(b);
  const link = document.createElement("a");
  link.href = url;
  if (download || !/^(image\/(png|jpeg|gif|webp|avif)|application\/pdf|text\/plain)$/.test(b.type)) link.download = name;
  else link.target = "_blank";
  link.rel = "noopener";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

const titles = new Map<string, TaskTitle | null>();
let titleSource: ((keys: string[]) => Promise<TaskTitle[]>) | null = null;

/** Where task references (``GROC-3`` or ``[[GROC-3]]``) in Markdown get their titles from. */
export function setTaskTitleSource(source: ((keys: string[]) => Promise<TaskTitle[]>) | null) {
  titleSource = source;
  titles.clear();
}

async function lookUpTitles(keys: string[]) {
  const want = [...new Set(keys.map((k) => k.toUpperCase()))].filter((k) => !titles.has(k)).slice(0, 100);
  if (!want.length || !titleSource) return;
  want.forEach((k) => titles.set(k, null));
  try {
    for (const t of await titleSource(want)) titles.set(t.ref.toUpperCase(), t);
  } catch {
    want.forEach((k) => titles.delete(k));
  }
}

/** A reference shows the task's title where keys are hidden (lists) or when written as
 * ``[[KEY]]``; otherwise it keeps the key and shows the title on hover. */
function nameLink(a: HTMLAnchorElement) {
  const t = titles.get(a.dataset.task!.toUpperCase());
  if (!t) return;
  a.title = t.kind === "list" ? `${t.title} (${t.key})` : `${t.key} ${t.title}`;
  if (t.kind === "list" || a.hasAttribute("data-named")) a.textContent = t.kind === "list" ? t.title : `${t.key} ${t.title}`;
  a.classList.toggle("done", t.done);
}

export function taskLink(key: string): string {
  return `${location.origin}${location.pathname}?task=${encodeURIComponent(key)}`;
}

/** Copies text, also on plain-http addresses where the clipboard API isn't offered. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    return fallbackCopy(text);
  }
  return fallbackCopy(text);
}

function fallbackCopy(text: string): boolean {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  area.remove();
  return ok;
}

/** On phones, the share sheet when the browser offers one; otherwise copy the link. */
export async function shareLink(url: string, title: string): Promise<"shared" | "copied" | "failed"> {
  if (typeof navigator.share === "function" && matchMedia("(pointer: coarse)").matches) {
    try {
      await navigator.share({ url, title });
      return "shared";
    } catch (e) {
      if ((e as Error).name === "AbortError") return "shared";
    }
  }
  return (await copyText(url)) ? "copied" : "failed";
}

/** A button that copies text and says so for a moment. */
export function CopyButton({ text, label, title, icon = "copy", className = "link small", share }: {
  text: string;
  label?: string;
  title: string;
  icon?: "copy" | "link";
  className?: string;
  share?: string;
}) {
  const [said, setSaid] = useState("");
  useEffect(() => {
    if (!said) return;
    const t = setTimeout(() => setSaid(""), 1600);
    return () => clearTimeout(t);
  }, [said]);
  async function go() {
    const r = share !== undefined ? await shareLink(text, share) : (await copyText(text)) ? "copied" : "failed";
    setSaid(r === "copied" ? "Copied" : r === "failed" ? "Couldn't copy" : "");
  }
  return (
    <button className={className} title={title} aria-label={label ?? title} onClick={() => void go()}>
      <Icon name={icon} size={16} />
      {label && <span>{label}</span>}
      {said && (
        <span className="copied" role="status">
          {said}
        </span>
      )}
    </button>
  );
}

export function Markdown({
  text,
  onTask,
  className = "",
  attachments,
}: {
  text: string;
  onTask: (key: string) => void;
  className?: string;
  attachments?: AttachmentLoader;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const html = useMemo(() => render(text), [text]);

  useEffect(() => enhance(ref.current), [html]);

  useEffect(() => {
    const links = Array.from(ref.current?.querySelectorAll<HTMLAnchorElement>("a[data-task]") ?? []);
    if (!links.length) return;
    let live = true;
    void lookUpTitles(links.map((a) => a.dataset.task!)).then(() => {
      if (live) links.forEach(nameLink);
    });
    return () => {
      live = false;
    };
  }, [html]);

  useEffect(() => {
    const imgs = Array.from(ref.current?.querySelectorAll<HTMLImageElement>("img[data-attachment]") ?? []);
    if (!imgs.length) return;
    let live = true;
    const urls: string[] = [];
    for (const img of imgs) {
      const id = img.dataset.attachment!;
      if (!attachments) {
        img.replaceWith(document.createTextNode(`[${img.alt || "image"}]`));
        continue;
      }
      attachments(id)
        .then((b) => {
          if (!live) return;
          if (!b.type.startsWith("image/")) throw new Error("not an image");
          const url = URL.createObjectURL(b);
          urls.push(url);
          img.src = url;
        })
        .catch(() => {
          if (live) img.replaceWith(document.createTextNode(`[${img.alt || "image"}: can't be shown]`));
        });
    }
    return () => {
      live = false;
      urls.forEach((u) => URL.revokeObjectURL(u));
    };
  }, [html, attachments]);

  return (
    <div
      ref={ref}
      className={`md ${className}`}
      onClick={(e) => {
        const el = e.target as HTMLElement;
        const a = el.closest("a[data-task]");
        if (a) {
          e.preventDefault();
          onTask(a.getAttribute("data-task")!);
          return;
        }
        const file = el.closest<HTMLElement>("a[data-attachment-link]");
        if (file) {
          e.preventDefault();
          if (attachments) void openBlob(attachments(file.dataset.attachmentLink!), file.textContent || "file");
          return;
        }
        if (el instanceof HTMLImageElement && el.dataset.attachment && attachments) void openBlob(attachments(el.dataset.attachment), el.alt || "image");
      }}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

/** Small signs on a task: blocked, repeating, a reminder set, time logged. */
export function shortDate(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** How long a task has been blocked, in plain words ("3 days"), or "" when it isn't. */
export function blockedFor(task: Pick<Task, "blocked" | "blocked_since" | "done_at">, now = Date.now()): string {
  if (!task.blocked || task.done_at || task.blocked_since == null) return "";
  const days = Math.floor((now / 1000 - task.blocked_since) / 86400);
  if (days < 1) return "today";
  if (days < 14) return `${days} day${days === 1 ? "" : "s"}`;
  return `${Math.floor(days / 7)} weeks`;
}

/** "for 3 days" or "since today", or "" when it isn't blocked. */
export function blockedAge(task: Pick<Task, "blocked" | "blocked_since" | "done_at">): string {
  const long = blockedFor(task);
  return long === "today" ? "since today" : long ? `for ${long}` : "";
}

/** Blocked this long, a block needs a push: it's flagged on cards and in the daily digest. */
export const STALE_BLOCK_DAYS = 3;
export function staleBlock(task: Pick<Task, "blocked" | "blocked_since" | "done_at">, now = Date.now()): boolean {
  return !!task.blocked && !task.done_at && task.blocked_since != null && now / 1000 - task.blocked_since >= STALE_BLOCK_DAYS * 86400;
}

export function Marks({ task, done }: { task: Task; done: boolean }) {
  const long = blockedFor(task);
  return (
    <>
      {task.blocked && !done && (
        <span className="blocked-mark" title={task.blocked_reason ? `Blocked: ${task.blocked_reason}` : "Blocked by an unfinished task"}>
          <Icon name="block" size={12} /> Blocked{long && long !== "today" ? ` ${long}` : ""}
        </span>
      )}
      {task.start && !done && task.start > localToday() && (
        <span className="muted small start-mark" title={`Starts ${task.start}`}>
          <Icon name="play" size={12} /> {shortDate(task.start)}
        </span>
      )}
      {task.someday && !done && <span className="muted small">Someday</span>}
      {task.repeat && (
        <span className="muted small" title="Repeats">
          <Icon name="repeat" size={12} />
        </span>
      )}
      {task.remind_at && !task.reminded && !done && (
        <span className="muted small" title={`Reminder ${task.remind_at.replace("T", " ")}`}>
          <Icon name="bell" size={12} />
        </span>
      )}
      {task.links.length > 0 && (
        <span className="muted small" title={task.links.map((l) => l.title).join(", ")}>
          <Icon name="link" size={12} /> {task.links.length}
        </span>
      )}
    </>
  );
}

export const LINK_ICONS = { docs: "doc", sheets: "sheet", slides: "slides", link: "external" } as const;

export function statusOf(projects: Project[], t: Task) {
  const p = projects.find((x) => x.id === t.project_id);
  return p?.statuses.find((s) => s.id === t.status);
}

/** After a task's dates move later, the tasks it blocks may now start before it ends (AMY-167).
 * Offers to push them (and theirs) just far enough, keeping their length, then to undo. */
export function PushOffer({ api, taskKey, moves, onChanged, onError, onClose }: {
  api: Api;
  taskKey: string;
  moves: PushMove[];
  onChanged: () => void;
  onError: (e: unknown) => void;
  onClose: () => void;
}) {
  const [done, setDone] = useState<PushMove[] | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!done) return;
    const t = window.setTimeout(onClose, 15000);
    return () => window.clearTimeout(t);
  }, [done, onClose]);
  const list = (ms: PushMove[]) => ms.slice(0, 4).map((m) => `${m.key} +${m.days}d`).join(", ") + (ms.length > 4 ? ` and ${ms.length - 4} more` : "");
  async function push() {
    setBusy(true);
    try {
      const r = await api.pushDependents(taskKey);
      setDone(r.moves);
      if (r.locked.length) onError(new Error(`Couldn't move ${r.locked.join(", ")}: you can't edit ${r.locked.length === 1 ? "it" : "them"}.`));
      onChanged();
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }
  async function undo() {
    setBusy(true);
    try {
      for (const m of [...(done ?? [])].reverse()) await api.updateTask(m.key, { start: m.was_start, due: m.was_due });
      onChanged();
      onClose();
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="toast push-offer" role="status">
      {done ? (
        <>
          Pushed {done.length} task{done.length === 1 ? "" : "s"} later: {list(done)}.{" "}
          <button className="link" disabled={busy} onClick={() => void undo()}>
            Undo
          </button>
        </>
      ) : (
        <>
          {moves.length === 1 ? "A task" : `${moves.length} tasks`} {taskKey} blocks now start{moves.length === 1 ? "s" : ""} before it ends ({list(moves)}).{" "}
          <button className="link" disabled={busy} onClick={() => void push()}>
            Push {moves.length === 1 ? "it" : "them"} later
          </button>{" "}
          <button className="link" onClick={onClose}>
            Leave as is
          </button>
        </>
      )}
    </div>
  );
}
