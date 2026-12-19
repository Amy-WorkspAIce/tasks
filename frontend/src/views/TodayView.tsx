import { useCallback, useEffect, useState } from "react";
import { type Api, type Project, type Task, type TodayGroup } from "../api";
import { Markdown, QuickAdd, statusOf, TaskRow } from "../components";
import { Icon } from "../icons";
import { useFeature } from "../suite/theme";

type Props = {
  api: Api;
  projects: Project[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  version: number;
};

/** Today (AMY-94): overdue, today and this evening, across every list and project. */
export function TodayView({ api, projects, onError, openTask, version }: Props) {
  const aiOn = useFeature("ai");
  const [who, setWho] = useState<"me" | "amy">("me");
  const [doneNow, setDoneNow] = useState<Set<string>>(new Set());
  const [plan, setPlan] = useState("");
  const [planning, setPlanning] = useState(false);
  const [groups, setGroups] = useState<TodayGroup[] | null>(null);

  const load = useCallback(async () => {
    try {
      const v = await api.view("today", who);
      if (v.view === "today") setGroups(v.groups);
    } catch (e) {
      onError(e);
    }
  }, [api, who, onError]);

  useEffect(() => {
    void load();
  }, [load, version]);

  async function toggle(t: Task) {
    const done = !doneNow.has(t.id);
    setDoneNow((s) => {
      const n = new Set(s);
      if (done) n.add(t.id);
      else n.delete(t.id);
      return n;
    });
    try {
      await api.completeTask(t.key, done);
    } catch (e) {
      onError(e);
      void load();
    }
  }

  async function evening(t: Task, on: boolean) {
    try {
      await api.planTask(t.key, "today", on);
    } catch (e) {
      onError(e);
    }
    void load();
  }

  const tasks = groups?.flatMap((g) => g.tasks) ?? null;
  const count = (groups ?? []).filter((g) => g.id !== "evening").reduce((n, g) => n + g.tasks.filter((t) => !doneNow.has(t.id)).length, 0);
  const where = (t: Task) => projects.find((p) => p.id === t.project_id)?.name;
  const dateText = new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });

  return (
    <div className="page">
      <div className="section-head">
        <div>
          <h1>Today</h1>
          <p className="muted small">
            {dateText}
            {groups && ` · ${count ? `${count} to do` : "nothing due"}`}
          </p>
        </div>
        <div className="head-actions">
        {who === "me" && aiOn && (
            <button
              className="secondary"
              disabled={planning}
              title="Suggest an order for today (AI)"
              onClick={async () => {
                setPlanning(true);
                try {
                  setPlan((await api.aiPlanDay()).plan);
                } catch (e) {
                  onError(e);
                } finally {
                  setPlanning(false);
                }
              }}
            >
              <Icon name="sparkle" /> {planning ? "Planning…" : "Plan my day"}
            </button>
        )}
        <div className="segmented" role="group" aria-label="Whose tasks">
          <button className={who === "me" ? "active" : ""} onClick={() => setWho("me")}>
            Mine
          </button>
          <button className={who === "amy" ? "active" : ""} onClick={() => setWho("amy")}>
            Amy's
          </button>
        </div>
        </div>
      </div>
      {plan && (
        <div className="card ai-plan">
          <div className="section-head">
            <h2 className="label">
              <Icon name="sparkle" size={14} /> Suggested plan
            </h2>
            <button className="link small" aria-label="Close the plan" onClick={() => setPlan("")}>
              <Icon name="close" size={14} />
            </button>
          </div>
          <Markdown text={plan} onTask={openTask} />
        </div>
      )}
      <QuickAdd
        api={api}
        onError={onError}
        onAdded={() => void load()}
        placeholder={who === "amy" ? "Give Amy a task: Summarize the Q3 notes friday @amy" : undefined}
      />
      {tasks === null ? (
        <p className="muted">Loading…</p>
      ) : tasks.length === 0 ? (
        <div className="empty">
          <Icon name="sun" size={28} />
          <h2>All clear</h2>
          <p className="muted">
            Nothing open {who === "me" ? "for you" : "for Amy"}. Add a task above, or ask Amy in chat: "what should I work on today?"
          </p>
        </div>
      ) : (
        (groups ?? [])
          .filter((g) => g.tasks.length)
          .map((g) => (
            <section key={g.id} className="task-group">
              <h2 className={`label ${g.id === "overdue" ? "late" : ""}`}>
                {g.id === "evening" && <Icon name="moon" size={12} />} {g.name} <span className="muted">{g.tasks.length}</span>
              </h2>
              <ul className="task-list">
                {g.tasks.map((t) => (
                  <TaskRow
                    key={t.id}
                    task={t}
                    done={doneNow.has(t.id)}
                    onToggle={() => void toggle(t)}
                    onOpen={() => openTask(t.key)}
                    statusName={statusOf(projects, t)?.category === "doing" ? statusOf(projects, t)?.name : undefined}
                    where={where(t)}
                    extra={
                      who === "me" && (
                        <button
                          className="link row-act"
                          title={g.id === "evening" ? "Back to the day" : "Move to This evening"}
                          aria-label={g.id === "evening" ? `Move ${t.title} back to the day` : `Move ${t.title} to this evening`}
                          onClick={() => void evening(t, g.id !== "evening")}
                        >
                          <Icon name={g.id === "evening" ? "sun" : "moon"} size={14} />
                        </button>
                      )
                    }
                  />
                ))}
              </ul>
            </section>
          ))
      )}
    </div>
  );
}
