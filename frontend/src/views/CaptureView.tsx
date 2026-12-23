import { useEffect, useRef, useState } from "react";
import { type Api, type Project } from "../api";
import { Icon } from "@amy-workspaice/suite/icons";
import { useFeature } from "@amy-workspaice/suite/theme";

type Suggestion = { title: string; due?: string; priority?: string; project?: string; on: boolean };

/** Hold to talk: records with the browser and turns speech into text through the AI Platform. */
export function MicButton({ api, onText, onError }: { api: Api; onText: (text: string) => void; onError: (e: unknown) => void }) {
  const [state, setState] = useState<"idle" | "recording" | "working">("idle");
  const rec = useRef<MediaRecorder | null>(null);
  if (typeof MediaRecorder === "undefined" || !navigator.mediaDevices?.getUserMedia) return null;

  async function start() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const chunks: Blob[] = [];
      const r = new MediaRecorder(stream);
      r.ondataavailable = (e) => chunks.push(e.data);
      r.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setState("working");
        try {
          const { text } = await api.transcribe(new Blob(chunks, { type: r.mimeType || "audio/webm" }));
          if (text) onText(text);
        } catch (e) {
          onError(e);
        } finally {
          setState("idle");
        }
      };
      rec.current = r;
      r.start();
      setState("recording");
    } catch (e) {
      onError(e);
    }
  }

  return (
    <button
      type="button"
      className={`secondary mic ${state}`}
      disabled={state === "working"}
      aria-label={state === "recording" ? "Stop and transcribe" : "Dictate"}
      title={state === "recording" ? "Stop and transcribe" : "Dictate (through the AI Platform)"}
      onClick={() => (state === "recording" ? rec.current?.stop() : void start())}
    >
      <Icon name={state === "recording" ? "stop" : "mic"} size={14} /> {state === "recording" ? "Stop" : state === "working" ? "Listening…" : "Dictate"}
    </button>
  );
}

/** /share (the phone's share sheet and the bookmarklet land here) and /capture (brain dump). */
export function CaptureView({ api, projects, openTask, onError }: { api: Api; projects: Project[]; openTask: (key: string) => void; onError: (e: unknown) => void }) {
  const aiOn = useFeature("ai");
  const params = new URLSearchParams(location.search);
  const shared = location.pathname.startsWith("/share");
  const [title, setTitle] = useState(params.get("title") ?? "");
  const [text, setText] = useState(params.get("text") ?? "");
  const [url, setUrl] = useState(params.get("url") ?? "");
  const [added, setAdded] = useState<{ key: string; title: string }[]>([]);
  const [dump, setDump] = useState("");
  const [busy, setBusy] = useState(false);
  const [ideas, setIdeas] = useState<Suggestion[] | null>(null);
  const bookmarklet = useRef<HTMLAnchorElement | null>(null);

  useEffect(() => {
    const code = `javascript:void(open('${location.origin}/share?title='+encodeURIComponent(document.title)+'&url='+encodeURIComponent(location.href)+'&text='+encodeURIComponent(String(getSelection())),'_blank'))`;
    bookmarklet.current?.setAttribute("href", code);
  }, []);

  async function addShared() {
    try {
      const t = await api.capture({ title, text, url });
      setAdded((a) => [...a, { key: t.key, title: t.title }]);
      setTitle("");
      setText("");
      setUrl("");
      history.replaceState(null, "", "/capture");
    } catch (e) {
      onError(e);
    }
  }

  async function suggest() {
    setBusy(true);
    try {
      const r = await api.brainDump(dump);
      setIdeas(r.tasks.map((t) => ({ ...t, on: true })));
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  async function addIdeas() {
    const inbox = projects.find((p) => p.personal)?.key ?? projects[0]?.key ?? "ME";
    for (const i of ideas ?? []) {
      if (!i.on || !i.title.trim()) continue;
      try {
        const t = await api.createTask({ project: i.project ?? inbox, title: i.title.trim(), due: i.due ?? null, priority: (i.priority ?? "none") as never });
        setAdded((a) => [...a, { key: t.key, title: t.title }]);
      } catch (e) {
        onError(e);
      }
    }
    setIdeas(null);
    setDump("");
  }

  return (
    <div className="page capture-page">
      <h1>Capture</h1>
      {(shared || title || text || url) && (
        <section className="card">
          <h2>Add to your Inbox</h2>
          <label className="field">
            <span className="field-label">Title</span>
            <input value={title} placeholder={text.split("\n")[0] || url} onChange={(e) => setTitle(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">Notes</span>
            <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">Link</span>
            <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…" />
          </label>
          <div className="head-actions">
            <button className="primary" disabled={!(title.trim() || text.trim() || url.trim())} onClick={() => void addShared()}>
              Add to Inbox
            </button>
          </div>
        </section>
      )}

      {added.length > 0 && (
        <section className="card">
          <h2>Added</h2>
          <ul className="request-list">
            {added.map((a) => (
              <li key={a.key}>
                <button className="link" onClick={() => openTask(a.key)}>
                  <Icon name="check" size={12} /> {a.title}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="card">
        <h2>Brain dump</h2>
        <p className="muted small">Type or say everything on your mind. Amy suggests the tasks, with dates and lists, and you pick which to add.</p>
        <textarea rows={6} value={dump} onChange={(e) => setDump(e.target.value)} placeholder="Need to call the vet before friday, the bike's back tire is flat, and I should finally book the dentist…" />
        <div className="head-actions">
          <MicButton api={api} onText={(t) => setDump((d) => (d ? `${d} ${t}` : t))} onError={onError} />
          {aiOn && (
            <button className="primary" disabled={busy || !dump.trim()} onClick={() => void suggest()}>
              <Icon name="sparkle" size={14} /> {busy ? "Thinking…" : "Suggest tasks"}
            </button>
          )}
        </div>
        {!aiOn && <p className="muted small">Suggestions need the AI Platform.</p>}
        {ideas && (
          <>
            {ideas.length === 0 && <p className="muted">No tasks found in that.</p>}
            <ul className="dump-ideas">
              {ideas.map((i, n) => (
                <li key={n}>
                  <input type="checkbox" checked={i.on} aria-label={`Add ${i.title}`} onChange={(e) => setIdeas((xs) => xs!.map((x, j) => (j === n ? { ...x, on: e.target.checked } : x)))} />
                  <input value={i.title} aria-label="Title" onChange={(e) => setIdeas((xs) => xs!.map((x, j) => (j === n ? { ...x, title: e.target.value } : x)))} />
                  <input type="date" value={i.due ?? ""} aria-label="Due" onChange={(e) => setIdeas((xs) => xs!.map((x, j) => (j === n ? { ...x, due: e.target.value || undefined } : x)))} />
                  <select value={i.project ?? ""} aria-label="List or project" onChange={(e) => setIdeas((xs) => xs!.map((x, j) => (j === n ? { ...x, project: e.target.value || undefined } : x)))}>
                    <option value="">Inbox</option>
                    {projects.map((p) => (
                      <option key={p.key} value={p.key}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </li>
              ))}
            </ul>
            {ideas.length > 0 && (
              <div className="head-actions">
                <button className="primary" onClick={() => void addIdeas()}>
                  Add {ideas.filter((i) => i.on).length} task{ideas.filter((i) => i.on).length === 1 ? "" : "s"}
                </button>
                <button className="secondary" onClick={() => setIdeas(null)}>
                  Discard
                </button>
              </div>
            )}
          </>
        )}
      </section>

      <section className="card">
        <h2>From anywhere</h2>
        <p className="muted small">
          <strong>On a phone:</strong> install Tasks (Add to Home screen; it needs the address on HTTPS), then share a link or text to Tasks from any app.
        </p>
        <p className="muted small">
          <strong>In a browser:</strong> drag this to your bookmarks bar, then click it on any page to add that page (and any selected text):{" "}
          <a ref={bookmarklet} className="bookmarklet" onClick={(e) => e.preventDefault()}>
            + Tasks
          </a>
        </p>
      </section>
    </div>
  );
}
