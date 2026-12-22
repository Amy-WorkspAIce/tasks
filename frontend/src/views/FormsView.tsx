import { useEffect, useState } from "react";
import { ago, type Api, type FormRequests, type FormSummary } from "../api";
import { CopyButton } from "../components";
import { Icon } from "@amy-workspaice/suite/icons";

const WHO: Record<FormSummary["mode"], string> = { off: "Off", members: "Hub members", public: "Anyone with the link" };

/** Every intake form you can find, and what each one received (AMY-179). */
export function FormsView({ api, openTask, onError }: { api: Api; openTask: (key: string) => void; onError: (e: unknown) => void }) {
  const [forms, setForms] = useState<FormSummary[] | null>(null);
  const [open, setOpen] = useState<string | null>(() => new URLSearchParams(location.search).get("form"));
  const [got, setGot] = useState<FormRequests | null>(null);

  useEffect(() => {
    api.forms().then(setForms).catch(onError);
  }, [api, onError]);

  useEffect(() => {
    setGot(null);
    const url = open ? `/forms?form=${encodeURIComponent(open)}` : "/forms";
    if (location.pathname + location.search !== url) history.replaceState(null, "", url);
    if (open) api.formRequests(open).then(setGot).catch(onError);
  }, [api, open, onError]);

  if (!forms) return <div className="page forms-page"><h1>Forms</h1><p className="muted">Loading…</p></div>;
  const usable = forms.filter((f) => f.link);
  const yours = forms.filter((f) => f.can_edit);

  return (
    <div className="page forms-page">
      <h1>Forms</h1>
      <p className="muted small">
        Intake forms turn answers into tasks. Make or change one in a project's <strong>Settings → Templates and forms</strong>.
      </p>
      {forms.length === 0 && <p className="muted">No forms yet.</p>}
      {usable.length > 0 && (
        <section className="card">
          <h2>Ask for something</h2>
          <ul className="form-list">
            {usable.map((f) => (
              <li key={f.id}>
                <a href={f.link!} target="_blank" rel="noreferrer">
                  <Icon name="inbox" size={14} /> {f.name}
                </a>
                <span className="muted small"> · {f.project_name}</span>
                {f.intro && <div className="muted small">{f.intro}</div>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {forms.some((f) => f.requests !== null) && (
        <section className="card">
          <h2>{yours.length ? "Forms in your projects" : "Forms"}</h2>
          <table className="table forms-table">
            <thead>
              <tr>
                <th>Form</th>
                <th>Project</th>
                <th>Who can use it</th>
                <th>Requests</th>
                <th>Last one</th>
                <th>Link</th>
              </tr>
            </thead>
            <tbody>
              {forms
                .filter((f) => f.requests !== null)
                .map((f) => (
                  <tr key={f.id} className={open === f.id ? "selected" : ""}>
                    <td>
                      <button className="link" onClick={() => setOpen(open === f.id ? null : f.id)}>
                        {f.name}
                      </button>
                      {f.files_under && <span className="muted small"> → under {f.files_under}</span>}
                    </td>
                    <td>
                      {f.can_edit ? (
                        <a href={`/p/${f.project}/settings`} title="Edit it in the project's settings">
                          {f.project}
                        </a>
                      ) : (
                        f.project
                      )}
                    </td>
                    <td>{WHO[f.mode]}</td>
                    <td>{f.requests}</td>
                    <td>{f.last_request_at ? ago(f.last_request_at) : "never"}</td>
                    <td>{f.link ? <CopyButton text={`${location.origin}${f.link}`} icon="link" title="Copy the form's link" /> : <span className="muted small">off</span>}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </section>
      )}
      {open && (
        <section className="card form-requests">
          <h2>
            {got ? `What “${got.form.name}” received` : "Loading…"}
            {got && got.requests.length > 0 && (
              <a className="link small" href={`/filters?q=${encodeURIComponent(`from:form:${got.form.name}`)}`}>
                {" "}
                · see them as a filter
              </a>
            )}
          </h2>
          {got && got.requests.length === 0 && <p className="muted">Nothing yet.</p>}
          {got && got.requests.length > 0 && (
            <ul className="request-list">
              {got.requests.map((r, i) => (
                <li key={i}>
                  {r.gone ? (
                    <span className="muted">Task deleted</span>
                  ) : (
                    <button className="link" onClick={() => openTask(r.key!)}>
                      <span className="task-key">{r.key}</span> {r.title}
                    </button>
                  )}
                  {r.status && <span className={`chip small ${r.done ? "done" : ""}`}>{r.status}</span>}
                  <span className="muted small">
                    {" "}
                    from {r.by}, {ago(r.at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
