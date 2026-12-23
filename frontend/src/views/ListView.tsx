import { useEffect, useMemo, useRef, useState } from "react";
import { isMe, person, type Api, type Project, type Section, type Task } from "../api";
import { announce } from "../announce";
import { Assignee, Due, Marks, PriorityMark, QuickAdd, TypeMark, shareLink, taskLink } from "../components";
import { useDrag, type DropTarget } from "@amy-workspaice/suite/drag";
import { Icon } from "@amy-workspaice/suite/icons";

type Props = {
  api: Api;
  project: Project;
  tasks: Task[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  reload: () => Promise<void>;
};

type Over = { key: string; at: "before" | "after" | "into" };
type Spot = { parent?: string | null; after?: string | null; before?: string | null; last?: boolean };

const foldKey = (project: string) => `amy.tasks.listFolded.${project}`;
const shutKey = (project: string) => `amy.tasks.sectionsShut.${project}`;

/** A to-do list of a project (AMY-91): checkboxes, add as you type, edit titles in place, drag to
 * reorder, subtasks under their parent, and finished tasks folded at the bottom. */
export function ListView({ api, project, tasks, onError, openTask, reload }: Props) {
  const [local, setLocal] = useState(tasks);
  const [folded, setFolded] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(localStorage.getItem(foldKey(project.key)) ?? "[]"));
    } catch {
      return new Set();
    }
  });
  const [showDone, setShowDone] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [over, setOver] = useState<Over | null>(null);
  const addBox = useRef<HTMLDivElement>(null);
  const [unchecking, setUnchecking] = useState(false);
  const [naming, setNaming] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [menu, setMenu] = useState<string | null>(null);
  const isList = project.kind === "list";
  const [sections, setSections] = useState<Section[]>([]);
  const [shutSecs, setShutSecs] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(localStorage.getItem(shutKey(project.key)) ?? "[]"));
    } catch {
      return new Set();
    }
  });
  const [renaming, setRenaming] = useState<string | null>(null);
  const [newSection, setNewSection] = useState<string | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [secMenu, setSecMenu] = useState<string | null>(null);
  useEffect(() => {
    api.sections(project.key).then(setSections).catch(() => setSections([]));
  }, [api, project.key, tasks]);
  const byOther = (who: string | undefined | null) => !!who && who !== "you" && !isMe(who);
  useEffect(() => setLocal(tasks), [tasks]);
  useEffect(() => {
    if (!menu) return;
    const close = (e: Event) => {
      if (!(e.target as HTMLElement).closest?.(".list-menu-wrap")) setMenu(null);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setMenu(null);
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", esc);
    };
  }, [menu]);

  const doneIds = useMemo(() => new Set(project.statuses.filter((s) => s.category === "done").map((s) => s.id)), [project.statuses]);
  const statusOf = (t: Task) => project.statuses.find((s) => s.id === t.status);
  const isDone = (t: Task) => doneIds.has(t.status);

  const { top, children } = useMemo(() => {
    const ids = new Set(local.map((t) => t.id));
    const sorted = [...local].sort((a, b) => a.rank - b.rank || a.created_at - b.created_at);
    const children = new Map<string, Task[]>();
    const top: Task[] = [];
    for (const t of sorted) {
      if (t.parent_id && ids.has(t.parent_id)) {
        const list = children.get(t.parent_id) ?? [];
        list.push(t);
        children.set(t.parent_id, list);
      } else top.push(t);
    }
    return { top, children };
  }, [local]);
  const parentOf = (t: Task) => (t.parent_id && local.some((x) => x.id === t.parent_id) ? t.parent_id : null);
  const live = sections.filter((x) => !x.archived_at);
  const archivedIds = new Set(sections.filter((x) => x.archived_at).map((x) => x.id));
  const secOf = (t: Task) => (t.section_id && sections.some((x) => x.id === t.section_id) ? t.section_id : null);
  const open = top.filter((t) => !isDone(t) && !archivedIds.has(secOf(t) ?? ""));
  const done = top.filter(isDone);

  function siblings(t: Task): Task[] {
    const p = parentOf(t);
    const list = p ? (children.get(p) ?? []) : top;
    return list.filter((x) => !isDone(x));
  }

  function within(t: Task, ancestor: Task): boolean {
    let p = parentOf(t);
    for (let i = 0; p && i < 50; i++) {
      if (p === ancestor.id) return true;
      p = parentOf(local.find((x) => x.id === p)!);
    }
    return false;
  }

  /** Move ``t`` to a new place, maybe under a new parent, in one change (AMY-171). */
  function move(t: Task, to: Spot) {
    const parentId = to.parent === undefined ? t.parent_id : to.parent === null ? null : (local.find((x) => x.key === to.parent)?.id ?? t.parent_id);
    const anchor = local.find((x) => x.key === (to.after ?? to.before));
    const peers = local.filter((x) => x.parent_id === parentId && x.id !== t.id);
    const rank = anchor ? anchor.rank + (to.after ? 0.5 : -0.5) : to.last ? Math.max(0, ...peers.map((x) => x.rank)) + 1 : Math.min(0, ...peers.map((x) => x.rank)) - 1;
    if (to.parent && parentId && folded.has(parentId)) fold(parentId);
    setLocal((ts) => ts.map((x) => (x.id === t.id ? { ...x, parent_id: parentId, rank } : x)));
    void act(() => api.reorderTask(t.key, to.after ?? null, !!to.last, { ...(to.parent !== undefined ? { parent: to.parent } : {}), before: to.before ?? null }));
  }

  function aboveOf(t: Task): Task | null {
    const sib = siblings(t);
    const i = sib.findIndex((x) => x.id === t.id);
    return i > 0 ? sib[i - 1] : null;
  }

  function indent(t: Task) {
    const above = aboveOf(t);
    if (above) move(t, { parent: above.key, last: true });
  }

  function outdent(t: Task) {
    const p = parentOf(t);
    const parent = p ? local.find((x) => x.id === p) : null;
    if (!parent) return;
    const grand = parentOf(parent);
    move(t, { parent: grand ? local.find((x) => x.id === grand)!.key : null, after: parent.key });
  }

  async function copyLink(t: Task) {
    const r = await shareLink(taskLink(t.key), t.title);
    if (r !== "shared") setNote(r === "copied" ? `Copied a link to "${t.title}".` : "Couldn't copy the link.");
  }

  function fold(id: string) {
    setFolded((f) => {
      const next = new Set(f);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      localStorage.setItem(foldKey(project.key), JSON.stringify([...next]));
      return next;
    });
  }

  async function act(f: () => Promise<unknown>) {
    try {
      await f();
    } catch (e) {
      onError(e);
    }
    await reload();
  }

  function toggle(t: Task) {
    const was = isDone(t);
    const target = was
      ? (project.statuses.find((s) => s.category === "todo") ?? project.statuses[0])
      : project.statuses.find((s) => s.category === "done");
    if (target) setLocal((ts) => ts.map((x) => (x.id === t.id ? { ...x, status: target.id } : x)));
    void act(async () => {
      await api.completeTask(t.key, !was);
      announce(`${was ? "Reopened" : "Completed"} "${t.title}"`, () => api.completeTask(t.key, was));
    });
  }

  function shutSection(id: string) {
    setShutSecs((f) => {
      const next = new Set(f);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      localStorage.setItem(shutKey(project.key), JSON.stringify([...next]));
      return next;
    });
  }

  async function sectionAct(f: () => Promise<unknown>) {
    try {
      await f();
      setSections(await api.sections(project.key));
    } catch (e) {
      onError(e);
    }
    await reload();
  }

  /** Into a section (last there), or out of one with null (AMY-92). */
  function intoSection(t: Task, section: string | null) {
    setLocal((ts) => ts.map((x) => (x.id === t.id ? { ...x, section_id: section, parent_id: null, rank: Math.max(0, ...ts.map((y) => y.rank)) + 1 } : x)));
    void act(() => api.reorderTask(t.key, null, true, { section, parent: null }));
  }

  function rename(t: Task, title: string) {
    setEditing(null);
    const clean = title.trim();
    if (!clean || clean === t.title) return;
    setLocal((ts) => ts.map((x) => (x.id === t.id ? { ...x, title: clean } : x)));
    void act(() => api.updateTask(t.key, { title: clean }));
  }

  /** Put ``t`` right after ``after`` among its siblings (first if null). */
  function place(t: Task, after: Task | null) {
    if (after?.id === t.id) return;
    const sib = siblings(t);
    const rest = sib.filter((x) => x.id !== t.id);
    const at = after ? rest.findIndex((x) => x.id === after.id) + 1 : 0;
    const before = rest[at];
    const lo = after ? after.rank : before ? before.rank - 1 : 0;
    const hi = before ? before.rank : lo + 2;
    setLocal((ts) => ts.map((x) => (x.id === t.id ? { ...x, rank: (lo + hi) / 2 } : x)));
    void act(() => api.reorderTask(t.key, after?.key ?? null));
  }

  function shift(t: Task, by: -1 | 1) {
    const sib = siblings(t);
    const i = sib.findIndex((x) => x.id === t.id);
    const j = i + by;
    if (i < 0 || j < 0 || j >= sib.length) return;
    place(t, by < 0 ? (sib[j - 1] ?? null) : sib[j]);
  }

  function spot(key: string, target: DropTarget | null): Over | null {
    if (target?.id.startsWith("section:")) return { key: target.id, at: "into" };
    const moving = local.find((t) => t.key === key);
    const there = target && local.find((t) => t.key === target.id);
    if (!moving || !there || there.id === moving.id || within(there, moving)) return null;
    const r = target.el.getBoundingClientRect();
    const y = (target.y - r.top) / r.height;
    return { key: there.key, at: y < 0.3 ? "before" : y > 0.7 ? "after" : "into" };
  }

  const drag = useDrag<string>({
    onMove: (key, target) => {
      const s = spot(key, target);
      setOver((o) => (o?.key === s?.key && o?.at === s?.at ? o : s));
    },
    onDrop: (key, target) => {
      setOver(null);
      const s = spot(key, target);
      const moving = local.find((t) => t.key === key);
      if (moving && s?.key.startsWith("section:")) return intoSection(moving, s.key.slice(8) || null);
      const there = s && local.find((t) => t.key === s.key);
      if (!moving || !there || !s) return;
      if (s.at === "into") return move(moving, { parent: there.key, last: true });
      if (secOf(there) !== secOf(moving)) {
        const p = parentOf(there);
        const parentKey = p ? local.find((x) => x.id === p)!.key : null;
        setLocal((ts) => ts.map((x) => (x.id === moving.id ? { ...x, section_id: secOf(there), parent_id: p, rank: there.rank + (s.at === "after" ? 0.001 : -0.001) } : x)));
        void act(() => api.reorderTask(moving.key, s.at === "after" ? there.key : null, false, { before: s.at === "before" ? there.key : null, section: secOf(there), parent: parentKey }));
        return;
      }
      if (parentOf(there) !== parentOf(moving)) {
        const p = parentOf(there);
        return move(moving, { parent: p ? local.find((x) => x.id === p)!.key : null, ...(s.at === "after" ? { after: there.key } : { before: there.key }) });
      }
      const sib = siblings(moving).filter((x) => x.id !== moving.id);
      const i = sib.findIndex((x) => x.id === there.id);
      place(moving, s.at === "after" ? there : (sib[i - 1] ?? null));
    },
    onCancel: () => setOver(null),
  });

  function row(t: Task, depth: number, last: boolean) {
    const kids = children.get(t.id) ?? [];
    const kidsDone = kids.filter(isDone).length;
    const shut = folded.has(t.id);
    const finished = isDone(t);
    const status = statusOf(t);
    const mark = over?.key === t.key ? `drop-${over.at}` : "";
    const above = finished ? null : aboveOf(t);
    return (
      <li key={t.id} className="list-item">
        <div
          data-task-key={t.key}
          data-task-id={t.id}
          data-task-done={finished ? "1" : "0"}
          className={`list-row ${finished ? "done" : ""} ${mark} ${drag.dragging === t.key ? "dragging" : ""}`}
          style={{ paddingLeft: `calc(var(--space-2) + ${depth * 28}px)` }}
          data-drop={finished ? undefined : t.key}
          {...(finished || editing === t.id ? {} : drag.source(t.key))}
          tabIndex={-1}
          onKeyDown={(e) => {
            if (!e.altKey || finished) return;
            if (e.key === "ArrowUp" || e.key === "ArrowDown") shift(t, e.key === "ArrowUp" ? -1 : 1);
            else if (e.key === "ArrowRight") indent(t);
            else if (e.key === "ArrowLeft") outdent(t);
            else return;
            e.preventDefault();
          }}
        >
          {kids.length > 0 ? (
            <button className="list-fold" data-no-drag aria-label={shut ? `Show ${t.title}'s subtasks` : `Hide ${t.title}'s subtasks`} aria-expanded={!shut} onClick={() => fold(t.id)}>
              <Icon name={shut ? "chevronRight" : "chevronDown"} size={14} />
            </button>
          ) : (
            <span className="list-fold" />
          )}
          <button className={`check ${finished ? "on" : ""}`} aria-label={finished ? `Reopen ${t.title}` : `Complete ${t.title}`} onClick={() => toggle(t)}>
            {finished && <Icon name="check" size={12} />}
          </button>
          {editing === t.id ? (
            <input
              className="list-edit"
              defaultValue={t.title}
              autoFocus
              aria-label="Title"
              onBlur={(e) => rename(t, e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setEditing(null);
                if (e.key === "Tab" && !finished && (e.shiftKey ? parentOf(t) : above)) {
                  e.preventDefault();
                  e.stopPropagation();
                  rename(t, e.currentTarget.value);
                  if (e.shiftKey) outdent(t);
                  else indent(t);
                  setEditing(t.id);
                }
                if (e.key === "Enter") {
                  e.preventDefault();
                  rename(t, e.currentTarget.value);
                  if (last) addBox.current?.querySelector("input")?.focus();
                }
              }}
            />
          ) : (
            <button className="list-title" title="Click to rename" onClick={() => setEditing(t.id)}>
              <PriorityMark p={t.priority} />
              <TypeMark t={t.type} />
              <span className="task-title">{t.title}</span>
            </button>
          )}
          <span className="task-meta">
            {status && status.category === "doing" && !finished && <span className="chip">{status.name}</span>}
            <Marks task={t} done={finished} />
            {isList && !finished && byOther(t.created_by) && <span className="muted small by">added by {person(t.created_by)}</span>}
            {isList && finished && byOther(t.updated_by) && (
              <span className="muted small by">
                <Icon name="check" size={11} /> {person(t.updated_by)}
              </span>
            )}
            {t.labels.map((l) => (
              <span key={l} className="label">
                #{l}
              </span>
            ))}
            {kids.length > 0 && (
              <span className="muted small" title="Subtasks done">
                <Icon name="listTask" size={12} /> {kidsDone}/{kids.length}
              </span>
            )}
            <Due due={t.due} done={finished} />
            <Assignee a={t.assignee} />
          </span>
          <span className="list-menu-wrap" data-no-drag>
            <button className="list-more" aria-label={`More for ${t.title}`} aria-haspopup="menu" aria-expanded={menu === t.id} onClick={() => setMenu((m) => (m === t.id ? null : t.id))}>
              <Icon name="more" size={14} />
            </button>
            {menu === t.id && (
              <div
                className="list-menu"
                role="menu"
                onClick={() => setMenu(null)}
              >
                {!finished && (
                  <>
                    <button role="menuitem" disabled={!above} onClick={() => shift(t, -1)}>
                      <Icon name="up" size={14} /> Move up
                    </button>
                    <button role="menuitem" disabled={siblings(t).at(-1)?.id === t.id} onClick={() => shift(t, 1)}>
                      <Icon name="down" size={14} /> Move down
                    </button>
                    <button role="menuitem" disabled={!above} onClick={() => indent(t)}>
                      <Icon name="chevronRight" size={14} /> Make subtask of the one above
                    </button>
                    <button role="menuitem" disabled={!parentOf(t)} onClick={() => outdent(t)}>
                      <Icon name="chevronLeft" size={14} /> Move out
                    </button>
                  </>
                )}
                <button role="menuitem" onClick={() => void copyLink(t)}>
                  <Icon name="link" size={14} /> Copy link
                </button>
              </div>
            )}
          </span>
          <button className="list-open" data-no-drag title={`Open ${t.key}`} aria-label={`Open ${t.title}`} onClick={() => openTask(t.key)}>
            {project.kind !== "list" && <span className="task-key">{t.key}</span>}
            <Icon name="chevronRight" size={14} />
          </button>
        </div>
        {kids.length > 0 && !shut && <ul className="list-items">{kids.map((k, i) => row(k, depth + 1, i === kids.length - 1 && last))}</ul>}
      </li>
    );
  }

  async function uncheck() {
    setUnchecking(false);
    try {
      const r = await api.uncheckAll(project.key);
      setNote(`Unchecked ${r.reopened} task${r.reopened === 1 ? "" : "s"}.`);
    } catch (e) {
      onError(e);
    }
    await reload();
  }

  async function saveTemplate() {
    const name = (naming ?? "").trim();
    setNaming(null);
    try {
      const t = await api.saveListTemplate(project.key, name || project.name);
      setNote(`Saved "${t.name}" as a template. Pick it when you make a new list.`);
    } catch (e) {
      onError(e);
    }
  }

  const doneCount = local.filter(isDone).length;
  return (
    <div className="list-view">
      {isList && (local.length > 0 || note) && (
        <div className="list-tools">
          {doneCount > 0 &&
            (unchecking ? (
              <>
                <button className="secondary small" onClick={() => void uncheck()}>
                  Uncheck {doneCount} done
                </button>
                <button className="link small" onClick={() => setUnchecking(false)}>
                  Cancel
                </button>
              </>
            ) : (
              <button className="link small" title="Reopen everything to use the list again" onClick={() => setUnchecking(true)}>
                <Icon name="restart" size={14} /> Uncheck all
              </button>
            ))}
          {naming === null ? (
            local.length > 0 && (
              <button className="link small" title="Keep this list to start new ones from it" onClick={() => setNaming(project.name)}>
                <Icon name="doc" size={14} /> Save as template
              </button>
            )
          ) : (
            <form
              className="inline-form"
              onSubmit={(e) => {
                e.preventDefault();
                void saveTemplate();
              }}
            >
              <input value={naming} onChange={(e) => setNaming(e.target.value)} aria-label="Template name" autoFocus maxLength={120} />
              <button className="secondary small" type="submit">
                Save template
              </button>
              <button className="link small" type="button" onClick={() => setNaming(null)}>
                Cancel
              </button>
            </form>
          )}
          {note && (
            <span className="muted small" role="status">
              {note}
            </span>
          )}
        </div>
      )}
      {open.length === 0 && done.length === 0 && <p className="muted">Nothing here yet. Add the first task below.</p>}
      {open.length === 0 && done.length > 0 && <p className="muted">All done.</p>}
      <ul className="list-items">{open.filter((t) => !secOf(t)).map((t, i, all) => row(t, 0, i === all.length - 1 && !live.length))}</ul>
      {live.map((sec, n) => {
        const items = open.filter((t) => secOf(t) === sec.id);
        const shut = shutSecs.has(sec.id);
        return (
          <section key={sec.id} className="list-section">
            <div className={`section-row ${over?.key === `section:${sec.id}` ? "drop-into" : ""}`} data-drop={`section:${sec.id}`}>
              <button className="list-fold" aria-expanded={!shut} aria-label={shut ? `Show ${sec.name}` : `Hide ${sec.name}`} onClick={() => shutSection(sec.id)}>
                <Icon name={shut ? "chevronRight" : "chevronDown"} size={14} />
              </button>
              {renaming === sec.id ? (
                <input
                  className="list-edit"
                  defaultValue={sec.name}
                  autoFocus
                  aria-label="Section name"
                  onBlur={(e) => {
                    setRenaming(null);
                    const name = e.target.value.trim();
                    if (name && name !== sec.name) void sectionAct(() => api.updateSection(sec.id, { name }));
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") e.currentTarget.blur();
                    if (e.key === "Escape") setRenaming(null);
                  }}
                />
              ) : (
                <button className="section-name" title="Click to rename" onClick={() => setRenaming(sec.id)}>
                  {sec.name}
                </button>
              )}
              <span className="muted small">{items.length || ""}</span>
              <span className="list-menu-wrap">
                <button className="list-more" aria-label={`More for ${sec.name}`} aria-expanded={secMenu === sec.id} onClick={() => setSecMenu((m) => (m === sec.id ? null : sec.id))}>
                  <Icon name="more" size={14} />
                </button>
                {secMenu === sec.id && (
                  <div className="list-menu" role="menu" onClick={() => setSecMenu(null)}>
                    <button role="menuitem" onClick={() => setRenaming(sec.id)}>
                      <Icon name="edit" size={14} /> Rename
                    </button>
                    <button role="menuitem" disabled={n === 0} onClick={() => void sectionAct(() => api.updateSection(sec.id, n > 1 ? { after: live[n - 2].id } : { position: "first" }))}>
                      <Icon name="up" size={14} /> Move up
                    </button>
                    <button role="menuitem" disabled={n === live.length - 1} onClick={() => void sectionAct(() => api.updateSection(sec.id, { after: live[n + 1].id }))}>
                      <Icon name="down" size={14} /> Move down
                    </button>
                    <button role="menuitem" onClick={() => void sectionAct(() => api.updateSection(sec.id, { archived: true }))}>
                      <Icon name="archive" size={14} /> Archive (hide it and its tasks)
                    </button>
                    <button
                      role="menuitem"
                      onClick={() =>
                        void sectionAct(async () => {
                          await api.deleteSection(sec.id);
                          announce(`Removed the section "${sec.name}"; its tasks stay in the list.`);
                        })
                      }
                    >
                      <Icon name="trash" size={14} /> Remove the heading (keeps its tasks)
                    </button>
                  </div>
                )}
              </span>
            </div>
            {!shut && (
              <>
                <ul className="list-items">{items.map((t) => row(t, 0, false))}</ul>
                <div className="list-add section-add">
                  <QuickAdd
                    api={api}
                    project={project.key}
                    section={sec.id}
                    placeholder={`Add to ${sec.name}`}
                    onError={onError}
                    onAdded={(t) => {
                      setLocal((ts) => [...ts, { ...t, rank: Math.max(0, ...ts.map((x) => x.rank)) + 1 }]);
                      void act(() => (t.project_key === project.key ? api.reorderTask(t.key, null, true) : Promise.resolve()));
                    }}
                  />
                </div>
              </>
            )}
          </section>
        );
      })}
      {live.length > 0 && drag.dragging && (
        <p className={`muted small section-row drop-zone ${over?.key === "section:" ? "drop-into" : ""}`} data-drop="section:">
          Drop here for no section
        </p>
      )}
      {newSection === null ? (
        <button className="link small add-section" onClick={() => setNewSection("")}>
          <Icon name="plus" size={14} /> Add a section
        </button>
      ) : (
        <form
          className="inline-form add-section"
          onSubmit={(e) => {
            e.preventDefault();
            const name = (newSection ?? "").trim();
            setNewSection(null);
            if (name) void sectionAct(() => api.createSection(project.key, name));
          }}
        >
          <input value={newSection} onChange={(e) => setNewSection(e.target.value)} placeholder="Dairy, This week, Ideas…" aria-label="Section name" autoFocus maxLength={80} />
          <button className="secondary small" type="submit">
            Add section
          </button>
          <button className="link small" type="button" onClick={() => setNewSection(null)}>
            Cancel
          </button>
        </form>
      )}
      {sections.some((x) => x.archived_at) && (
        <section className="list-done">
          <button className="link small" aria-expanded={showArchived} onClick={() => setShowArchived((v) => !v)}>
            <Icon name={showArchived ? "chevronDown" : "chevronRight"} size={14} /> {sections.filter((x) => x.archived_at).length} archived section(s)
          </button>
          {showArchived &&
            sections
              .filter((x) => x.archived_at)
              .map((x) => (
                <p key={x.id} className="small">
                  {x.name} <span className="muted">({x.open} open)</span>{" "}
                  <button className="link small" onClick={() => void sectionAct(() => api.updateSection(x.id, { archived: false }))}>
                    Bring back
                  </button>
                </p>
              ))}
        </section>
      )}
      <div ref={addBox} className="list-add">
        <QuickAdd
          api={api}
          project={project.key}
          placeholder={live.length ? "Add a task without a section (or end it with /Section)" : "Add a task, then Enter to add the next one"}
          onError={onError}
          onAdded={(t) => {
            setLocal((ts) => [...ts, { ...t, rank: Math.max(0, ...ts.map((x) => x.rank)) + 1 }]);
            void act(() => (t.project_key === project.key ? api.reorderTask(t.key, null, true) : Promise.resolve()));
          }}
        />
      </div>
      {done.length > 0 && (
        <section className="list-done">
          <button className="link small" aria-expanded={showDone} onClick={() => setShowDone((s) => !s)}>
            <Icon name={showDone ? "chevronDown" : "chevronRight"} size={14} /> {done.length} done
          </button>
          {showDone && <ul className="list-items">{done.map((t) => row(t, 0, false))}</ul>}
        </section>
      )}
      <p className="muted small list-hint">
        Drag a task to move it (hold it first on a phone); drop it on the middle of another to make it a subtask, or on a section's heading to put it there. While typing a title, Tab and Shift+Tab nest it; on a task, Alt+arrows move and nest it. The <Icon name="more" size={12} /> menu does the same.
      </p>
    </div>
  );
}
