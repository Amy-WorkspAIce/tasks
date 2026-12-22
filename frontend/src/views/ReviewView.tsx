import { useCallback, useEffect, useState } from "react";
import type { Api, ReviewItem, ReviewStep, WeeklyReview } from "../api";
import { blockedAge, Markdown } from "../components";
import { Icon } from "@amy-workspaice/suite/icons";
import { useFeature } from "@amy-workspaice/suite/theme";

type Props = {
  api: Api;
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  openProject: (key: string) => void;
  openProgress: () => void;
  version: number;
};

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function tomorrow(): string {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** The weekly review (AMY-106) and report (AMY-164): five steps, each a short list of things to
 * decide about, marked done as you go so the review can be picked up again; then what you got
 * done this week, with numbers and trends once progress stats are on. */
export function ReviewView({ api, onError, openTask, openProject, openProgress, version }: Props) {
  const aiOn = useFeature("ai");
  const [r, setR] = useState<WeeklyReview | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [summary, setSummary] = useState("");
  const [writing, setWriting] = useState(false);

  const load = useCallback(async () => {
    try {
      const got = await api.review();
      setR(got);
      setOpen((o) => o ?? got.steps.find((s) => !s.done)?.id ?? null);
    } catch (e) {
      onError(e);
    }
  }, [api, onError]);

  useEffect(() => {
    void load();
  }, [load, version]);

  async function act(fn: () => Promise<unknown>) {
    try {
      await fn();
    } catch (e) {
      onError(e);
    }
    void load();
  }

  async function mark(s: ReviewStep, done: boolean) {
    try {
      const got = await api.reviewStep(s.id, done);
      setR(got);
      if (done) setOpen(got.steps.find((x) => !x.done)?.id ?? null);
    } catch (e) {
      onError(e);
    }
  }

  if (!r)
    return (
      <div className="page">
        <p className="muted">Loading…</p>
      </div>
    );

  const pct = Math.round((r.progress.done / r.progress.total) * 100);

  function taskActions(s: ReviewStep, it: ReviewItem) {
    return (
      <span className="review-acts">
        {s.id !== "next_week" && s.id !== "blocked" && (
          <button className="secondary small" onClick={() => void act(() => api.planTask(it.key, "today"))} title="Put it in Today">
            <Icon name="sun" size={12} /> Today
          </button>
        )}
        {(s.id === "overdue" || s.id === "inbox") && (
          <button className="secondary small" onClick={() => void act(() => api.updateTask(it.key, { due: tomorrow() }))}>
            Tomorrow
          </button>
        )}
        {s.id === "someday" ? (
          <button className="secondary small" onClick={() => void act(() => api.updateTask(it.key, { someday: false }))}>
            Bring back
          </button>
        ) : (
          <button className="secondary small" onClick={() => void act(() => api.updateTask(it.key, { someday: true }))} title="Park it in Someday">
            <Icon name="orbit" size={12} /> Someday
          </button>
        )}
        <button className="secondary small" onClick={() => void act(() => api.completeTask(it.key))} aria-label={`Mark ${it.title} done`}>
          <Icon name="check" size={12} /> Done
        </button>
      </span>
    );
  }

  return (
    <div className="page review-page">
      <div className="section-head">
        <div>
          <h1>Weekly review</h1>
          <p className="muted small">
            Week {r.week.split("-W")[1]} · {r.finished ? "done for this week" : `${r.progress.done} of ${r.progress.total} steps`}
          </p>
        </div>
        <div className="head-actions">
          {r.finished ? (
            <button className="secondary" onClick={() => void act(() => api.finishReview(false))}>
              Review again
            </button>
          ) : (
            <button onClick={() => void act(() => api.finishReview(true))}>
              <Icon name="check" /> Finish the review
            </button>
          )}
        </div>
      </div>
      <div className="review-bar" role="progressbar" aria-valuemin={0} aria-valuemax={r.progress.total} aria-valuenow={r.progress.done} aria-label="Review progress">
        <span style={{ width: `${r.finished ? 100 : pct}%` }} />
      </div>

      {r.steps.map((s, i) => (
        <section key={s.id} className={`card review-step ${s.done ? "done" : ""}`}>
          <button className="review-step-head" aria-expanded={open === s.id} onClick={() => setOpen(open === s.id ? null : s.id)}>
            <span className={`review-num ${s.done ? "done" : ""}`}>{s.done ? <Icon name="check" size={12} /> : i + 1}</span>
            <span className="grow">
              <strong>{s.name}</strong>
              <span className="muted small"> · {s.items.length ? `${s.items.length} to look at` : "nothing here"}</span>
            </span>
            <Icon name={open === s.id ? "chevronDown" : "chevronRight"} size={14} />
          </button>
          {open === s.id && (
            <div className="review-step-body">
              <p className="muted small">{s.hint}</p>
              {s.items.length === 0 ? (
                <p className="muted">All clear.</p>
              ) : (
                <ul className="review-items">
                  {s.items.map((it) =>
                    s.id === "idle" ? (
                      <li key={it.key}>
                        <button className="link" onClick={() => openProject(it.key)}>
                          {it.name}
                        </button>
                        <span className="muted small">
                          {it.open} open · quiet for {it.quiet_days} days
                        </span>
                      </li>
                    ) : (
                      <li key={it.key}>
                        <button className="link" onClick={() => openTask(it.key)}>
                          {it.title}
                        </button>
                        <span className="muted small">
                          {[
                            it.project,
                            s.id === "blocked" && it.blocked_reason,
                            s.id === "blocked" && `blocked ${blockedAge({ blocked: true, blocked_since: it.blocked_since ?? null, done_at: null })}`,
                            it.due && `due ${it.due}`,
                            it.start && !it.due && `starts ${it.start}`,
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </span>
                        {taskActions(s, it)}
                      </li>
                    ),
                  )}
                </ul>
              )}
              <button className={s.done ? "secondary small" : "small"} onClick={() => void mark(s, !s.done)}>
                {s.done ? "Not done yet" : "Step done"}
              </button>
            </div>
          )}
        </section>
      ))}

      <section className="card review-report">
        <div className="section-head">
          <h2>Your week</h2>
          {aiOn && (
            <button
              className="secondary small"
              disabled={writing}
              onClick={async () => {
                setWriting(true);
                try {
                  setSummary((await api.aiWeekSummary()).summary);
                } catch (e) {
                  onError(e);
                } finally {
                  setWriting(false);
                }
              }}
            >
              <Icon name="sparkle" size={14} /> {writing ? "Writing…" : "Summarize my week"}
            </button>
          )}
        </div>
        {summary && <Markdown text={summary} onTask={openTask} />}
        {r.report.stats ? (
          <p>
            <strong>{r.report.stats.finished}</strong> finished in the last 7 days
            {r.report.stats.week_before !== r.report.stats.finished && (
              <span className="muted">
                {" "}
                ({r.report.stats.finished > r.report.stats.week_before ? "+" : ""}
                {r.report.stats.finished - r.report.stats.week_before} on the week before)
              </span>
            )}
            {r.report.stats.streak > 1 && <span className="muted"> · {r.report.stats.streak}-day streak</span>}
          </p>
        ) : (
          <p className="muted small">
            Numbers and trends come from your private progress stats.{" "}
            <button className="link small" onClick={openProgress}>
              Turn them on
            </button>
          </p>
        )}
        {r.report.finished.length ? (
          <ul className="review-done">
            {r.report.finished.map((t) => (
              <li key={t.key}>
                <Icon name="check" size={12} />{" "}
                <button className="link" onClick={() => openTask(t.key)}>
                  {t.title}
                </button>
                {t.project && <span className="muted small"> · {t.project}</span>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">Nothing finished since {r.report.since} yet.</p>
        )}
      </section>

      <section className="card review-remind">
        <h2>Reminder</h2>
        <label className="toggle">
          <input type="checkbox" checked={r.prefs.remind} onChange={(e) => void act(() => api.setReviewPrefs({ remind: e.target.checked }))} /> Remind me to review
        </label>
        <div className="row">
          <select aria-label="Review day" value={r.prefs.day} onChange={(e) => void act(() => api.setReviewPrefs({ day: Number(e.target.value) }))}>
            {DAYS.map((d, i) => (
              <option key={d} value={i}>
                {d}
              </option>
            ))}
          </select>
          <input type="time" aria-label="Review time" value={r.prefs.time} onChange={(e) => e.target.value && void act(() => api.setReviewPrefs({ time: e.target.value }))} />
        </div>
        <p className="muted small">The reminder goes to your phone through ntfy (Settings → Reminders), and the review shows as due in the sidebar.</p>
      </section>
    </div>
  );
}
