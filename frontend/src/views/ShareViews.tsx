import { useCallback, useEffect, useMemo, useState } from "react";
import { PersonPicker, suggestFrom } from "@amy-workspaice/suite/picker";
import { ago, isMe, person, type Api, type ShareInfo, type ShareRole, type ShareType, type SharedWithMe } from "../api";
import { Icon } from "@amy-workspaice/suite/icons";
import { AlsoShareLinked } from "@amy-workspaice/suite/links";

const ROLE_HELP: Record<ShareRole, string> = {
  viewer: "can see it",
  editor: "can change it",
};

const WHAT: Record<ShareType, string> = {
  project: "this project, its tasks, sprints and notes",
  task: "this task (not the rest of its project)",
  note: "this note",
};

const label = (u: string) => (u === "*" ? "Everyone signed in" : person(u));

/** "Share" in a project, task or note header: who has it, and (for owners) a dialog to change that. */
export function ShareButton({ api, type, target, shared, onError }: {
  api: Api;
  type: ShareType;
  target: string;
  shared?: boolean;
  onError: (e: unknown) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className={`secondary share ${shared ? "active" : ""}`} title={shared ? "Shared: see who has it" : "Share with someone"} onClick={() => setOpen(true)}>
        <Icon name="users" size={14} /> {shared ? "Shared" : "Share"}
      </button>
      {open && <ShareDialog api={api} type={type} target={target} onClose={() => setOpen(false)} onError={onError} />}
    </>
  );
}

function ShareDialog({ api, type, target, onClose, onError }: {
  api: Api;
  type: ShareType;
  target: string;
  onClose: () => void;
  onError: (e: unknown) => void;
}) {
  const [info, setInfo] = useState<ShareInfo | null>(null);
  const [who, setWho] = useState("");
  const [role, setRole] = useState<ShareRole>("viewer");
  const [busy, setBusy] = useState(false);
  const [added, setAdded] = useState<{ person: string; role: ShareRole } | null>(null);
  const search = useMemo(() => suggestFrom((path) => api.raw(path)), [api]);
  const linkIds = useMemo(() => [type === "project" ? `project:${target}` : type === "note" ? `note-${target}` : target], [type, target]);
  const checkLinked = useCallback((person: string) => api.shareCheck(linkIds, person), [api, linkIds]);
  const shareLinked = useCallback(
    (person: string, r: string, items: { app: string; id: string }[]) => api.shareLinked(linkIds, person, r, items),
    [api, linkIds],
  );

  const load = useCallback(async () => {
    try {
      setInfo(await api.shares(type, target));
    } catch (e) {
      onError(e);
      onClose();
    }
  }, [api, type, target, onError, onClose]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  async function change(username: string, r: ShareRole | null) {
    setBusy(true);
    try {
      const out = r ? await api.share(type, target, username, r) : await api.unshare(type, target, username);
      setInfo((i) => (i ? { ...i, shares: out.shares } : i));
      if (r && username !== "*") setAdded({ person: username, role: r });
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  const everyone = info?.shares.find((s) => s.username === "*");

  return (
    <>
      <div className="drawer-scrim" onClick={onClose} />
      <div className="dialog card share-dialog" role="dialog" aria-label="Share">
        <div className="share-head">
          <h2>Share</h2>
          <button className="link" aria-label="Close" onClick={onClose}>
            <Icon name="close" />
          </button>
        </div>
        <p className="muted small">People you add see {WHAT[type]} when they open Tasks from the hub with their own account.</p>
        {!info ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            <ul className="share-list">
              <li>
                <span className="avatar">{(info.owner ?? "?").slice(0, 1).toUpperCase()}</span>
                <span className="share-name">{info.owner ? label(info.owner) : "Nobody yet"}</span>
                <span className="muted small">owner</span>
              </li>
              {info.shares
                .filter((s) => s.username !== "*")
                .map((s) => (
                  <li key={s.username}>
                    <span className="avatar">{s.username.slice(0, 1).toUpperCase()}</span>
                    <span className="share-name">{label(s.username)}</span>
                    {info.can_share ? (
                      <>
                        <select value={s.role} disabled={busy} aria-label={`${s.username}'s access`} onChange={(e) => void change(s.username, e.target.value as ShareRole)}>
                          <option value="viewer">Viewer</option>
                          <option value="editor">Editor</option>
                        </select>
                        <button className="link small danger" disabled={busy} aria-label={`Stop sharing with ${s.username}`} title="Stop sharing" onClick={() => void change(s.username, null)}>
                          <Icon name="close" size={14} />
                        </button>
                      </>
                    ) : (
                      <span className="muted small">{s.role}</span>
                    )}
                  </li>
                ))}
            </ul>
            {info.can_share ? (
              <>
                <form
                  className="share-add"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const name = who.trim().replace(/^@/, "");
                    if (!name) return;
                    void change(name, role).then(() => setWho(""));
                  }}
                >
                  <PersonPicker
                    search={search}
                    value={who}
                    onChange={setWho}
                    onPick={(name) => void change(name, role).then(() => setWho(""))}
                    exclude={[info.owner, ...info.shares.map((s) => s.username)]}
                    label="Person to share with"
                  />
                  <select value={role} aria-label="Access" onChange={(e) => setRole(e.target.value as ShareRole)}>
                    <option value="viewer">Viewer</option>
                    <option value="editor">Editor</option>
                  </select>
                  <button className="primary" type="submit" disabled={busy || !who.trim()}>
                    Add
                  </button>
                </form>
                {added && <AlsoShareLinked key={added.person} person={added.person} role={added.role} check={checkLinked} share={shareLinked} />}
                <p className="muted small">
                  Viewers {ROLE_HELP.viewer}; editors {ROLE_HELP.editor}. Only you can share it or rename it.
                </p>
                <label className="share-everyone">
                  <input type="checkbox" checked={!!everyone} disabled={busy} onChange={() => void change("*", everyone ? null : "viewer")} />
                  <span>Everyone signed in to the hub</span>
                  {everyone && (
                    <select value={everyone.role} disabled={busy} aria-label="Everyone's access" onChange={(e) => void change("*", e.target.value as ShareRole)}>
                      <option value="viewer">Viewer</option>
                      <option value="editor">Editor</option>
                    </select>
                  )}
                </label>
              </>
            ) : (
              <p className="muted small">
                {everyone && `Everyone signed in can ${everyone.role === "editor" ? "edit" : "see"} it. `}
                You're {info.role === "editor" ? "an editor" : info.role === "guest" ? "a guest" : `a ${info.role}`} here; only {info.owner ? label(info.owner) : "the owner"} can share it.
              </p>
            )}
          </>
        )}
      </div>
    </>
  );
}

/** Everything other people shared with you. */
export function SharedView({ api, onError, openTask, goProject, goNote, version }: {
  api: Api;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  goProject: (key: string) => void;
  goNote: (id: string) => void;
  version: number;
}) {
  const [data, setData] = useState<SharedWithMe | null>(null);
  useEffect(() => {
    api.shared().then(setData).catch(onError);
  }, [api, onError, version]);
  if (!data) return <div className="page"><p className="muted">Loading…</p></div>;
  const by = (x: { shared_by: string; shared_at: number; role: ShareRole }) => (
    <span className="muted small">
      {x.role} · from {isMe(x.shared_by) ? "you" : person(x.shared_by)} · {ago(x.shared_at)}
    </span>
  );
  const none = !data.projects.length && !data.tasks.length && !data.notes.length;
  return (
    <div className="page shared-page">
      <h1>Shared with me</h1>
      {none && <p className="muted">Nothing yet. When someone shares a project, a task or a note with you, it shows up here.</p>}
      {data.projects.length > 0 && (
        <section>
          <h2 className="label">Projects</h2>
          <ul className="shared-list">
            {data.projects.map((p) => (
              <li key={p.id}>
                <button className="link" onClick={() => goProject(p.key)}>
                  <span className="project-key small">{p.key}</span> {p.name}
                </button>
                {by(p)}
              </li>
            ))}
          </ul>
        </section>
      )}
      {data.tasks.length > 0 && (
        <section>
          <h2 className="label">Tasks</h2>
          <ul className="shared-list">
            {data.tasks.map((t) => (
              <li key={t.id} className={t.done_at ? "is-done" : ""}>
                <button className="link" onClick={() => openTask(t.key)}>
                  <span className="task-key">{t.key}</span> {t.title}
                </button>
                {by(t)}
              </li>
            ))}
          </ul>
        </section>
      )}
      {data.notes.length > 0 && (
        <section>
          <h2 className="label">Notes</h2>
          <ul className="shared-list">
            {data.notes.map((n) => (
              <li key={n.id}>
                <button className="link" onClick={() => goNote(n.id)}>
                  <Icon name="note" size={14} /> {n.title}
                </button>
                {by(n)}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
