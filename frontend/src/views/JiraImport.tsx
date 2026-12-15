import { useEffect, useRef, useState } from "react";
import type { Api, JiraJob, JiraPreview, JiraSite } from "../api";

type Pick = { on: boolean; key: string };

/** Settings → Import from Jira (AMY-57): from Jira Cloud with an API token, or a CSV export. */
export function JiraImport({ api }: { api: Api }) {
  const [mode, setMode] = useState<"cloud" | "csv">("cloud");
  const [site, setSite] = useState<JiraSite>({ site: "", email: "", token: "" });
  const [preview, setPreview] = useState<JiraPreview | null>(null);
  const [picks, setPicks] = useState<Record<string, Pick>>({});
  const [attachments, setAttachments] = useState(true);
  const [job, setJob] = useState<JiraJob | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const timer = useRef<number>(0);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  function show(p: JiraPreview) {
    setPreview(p);
    setPicks(Object.fromEntries(p.projects.map((x) => [x.key, { on: p.projects.length === 1, key: x.suggested }])));
  }

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function follow(id: string) {
    timer.current = window.setTimeout(async () => {
      try {
        const j = await api.jiraJob(id);
        setJob(j);
        if (j.state === "running") follow(id);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }, 1000);
  }

  const chosen = preview ? preview.projects.filter((p) => picks[p.key]?.on) : [];

  async function start() {
    await run(async () => {
      const projects = chosen.map((p) => ({ jira: p.key, key: picks[p.key].key.trim().toUpperCase() }));
      const j = await api.startJiraImport(
        mode === "cloud" ? { cloud: site, projects, attachments } : { file: preview?.file, projects, attachments: false },
      );
      setJob(j);
      follow(j.id);
    });
  }

  function reset() {
    setPreview(null);
    setJob(null);
    setError("");
  }

  const running = job?.state === "running";

  return (
    <section className="card setting jira-import">
      <h2>Import from Jira</h2>
      <p className="muted small">
        Brings Jira projects in as new projects here: epics, issues and sub-tasks with their statuses, comments, links, sprints and
        (from Jira Cloud) attachments. Issues keep their numbers, and their Jira keys keep working: searching or linking to PH-12, or
        opening <code>/browse/PH-12</code> on this site, finds the task even if the project gets a different key here. Running an
        import again picks up where it stopped.
      </p>

      {!preview && !job && (
        <>
          <div className="segmented" role="tablist">
            <button className={mode === "cloud" ? "active" : ""} onClick={() => setMode("cloud")}>
              Jira Cloud
            </button>
            <button className={mode === "csv" ? "active" : ""} onClick={() => setMode("csv")}>
              CSV export
            </button>
          </div>
          {mode === "cloud" ? (
            <form
              className="jira-form"
              onSubmit={(e) => {
                e.preventDefault();
                void run(async () => show(await api.jiraProjects(site)));
              }}
            >
              <label>
                Jira site
                <input value={site.site} onChange={(e) => setSite({ ...site, site: e.target.value })} placeholder="https://yourteam.atlassian.net" />
              </label>
              <label>
                Your Jira email
                <input type="email" value={site.email} onChange={(e) => setSite({ ...site, email: e.target.value })} autoComplete="off" />
              </label>
              <label>
                API token
                <input type="password" value={site.token} onChange={(e) => setSite({ ...site, token: e.target.value })} autoComplete="off" />
              </label>
              <p className="muted small">
                Make a token at id.atlassian.com → Security → Create and manage API tokens. It's used only while the import runs and is
                never saved. The import sees what your Jira account can see.
              </p>
              <button type="submit" disabled={busy || !site.site.trim() || !site.email.trim() || !site.token.trim()}>
                {busy ? "Looking…" : "Find projects"}
              </button>
            </form>
          ) : (
            <div className="jira-form">
              <p className="muted small">
                In Jira, search for the issues to bring over (for example <code>project = PH</code>), then Export → Export Excel CSV (all
                fields). Jira exports at most 1000 issues at a time; for more, export in parts (<code>project = PH AND key &lt;= PH-1000</code>,
                then the rest) and import each file. Attachments stay in Jira and are linked from each task.
              </p>
              <label className="button secondary">
                {busy ? "Reading…" : "Choose CSV file"}
                <input
                  type="file"
                  accept=".csv,text/csv"
                  hidden
                  disabled={busy}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = "";
                    if (f) void run(async () => show(await api.jiraCsv(f)));
                  }}
                />
              </label>
            </div>
          )}
        </>
      )}

      {preview && !job && (
        <>
          <p className="small">
            {preview.projects.length === 0
              ? "No projects found."
              : `Pick the projects to import${preview.source === "csv" ? " from the file" : ` from ${preview.source}`}, and the key each gets here.`}
          </p>
          <ul className="jira-projects">
            {preview.projects.map((p) => {
              const pick = picks[p.key];
              return (
                <li key={p.key}>
                  <label>
                    <input type="checkbox" checked={pick?.on ?? false} onChange={(e) => setPicks({ ...picks, [p.key]: { ...pick, on: e.target.checked } })} />
                    <span>
                      <strong>{p.key}</strong> {p.name}
                      {p.issues !== undefined && <span className="muted"> · {p.issues} issues</span>}
                    </span>
                  </label>
                  <span className="jira-key">
                    →{" "}
                    <input
                      value={pick?.key ?? ""}
                      disabled={p.resume}
                      maxLength={10}
                      aria-label={`Key for ${p.key} here`}
                      onChange={(e) => setPicks({ ...picks, [p.key]: { ...pick, key: e.target.value.toUpperCase() } })}
                    />
                    {p.resume && <span className="muted small"> imported before: picks up where it stopped</span>}
                  </span>
                </li>
              );
            })}
          </ul>
          {mode === "cloud" && (
            <label className="jira-check small">
              <input type="checkbox" checked={attachments} onChange={(e) => setAttachments(e.target.checked)} /> Bring attachments (pictures in
              descriptions show here)
            </label>
          )}
          <div className="jira-row">
            <button disabled={busy || chosen.length === 0} onClick={() => void start()}>
              Import {chosen.length || ""} project{chosen.length === 1 ? "" : "s"}
            </button>
            <button className="secondary" onClick={reset} disabled={busy}>
              Back
            </button>
          </div>
        </>
      )}

      {job && (
        <div className="jira-job">
          <p className="small">
            {job.state === "running" ? `${job.step}…` : job.state === "done" ? "Imported." : "The import stopped."}
          </p>
          {running && <progress max={job.total || 1} value={job.done} />}
          {running && (
            <p className="muted small">
              {job.done}
              {job.total ? ` of about ${job.total}` : ""} issues. You can leave this page; the import carries on.
            </p>
          )}
          {job.error && <p className="error small">{job.error}</p>}
          {job.projects.length > 0 && (
            <ul className="small">
              {job.projects.map((p) => (
                <li key={p.jira}>
                  {p.jira} → <a href={`/p/${p.key}`}>{p.key}</a> {p.name}: {p.imported} imported
                  {p.skipped ? `, ${p.skipped} already here` : ""}
                </li>
              ))}
            </ul>
          )}
          {job.kept_names.length > 0 && (
            <p className="muted small">
              No account here for {job.kept_names.join(", ")}, so their names were kept as written on assignees and comments.
            </p>
          )}
          {job.warnings.length > 0 && (
            <details className="small">
              <summary>
                {job.warnings.length} note{job.warnings.length === 1 ? "" : "s"}
              </summary>
              <ul>
                {job.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </details>
          )}
          {!running && (
            <button className="secondary" onClick={reset}>
              {job.state === "failed" ? "Try again" : "Import more"}
            </button>
          )}
        </div>
      )}
      {error && <p className="error small">{error}</p>}
    </section>
  );
}
