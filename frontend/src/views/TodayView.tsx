import { useCallback, useEffect, useState } from "react";
import { localToday, type Api, type Project, type Task } from "../api";
import { Markdown, QuickAdd, statusOf, TaskRow } from "../components";
import { Icon } from "../icons";
import { useFeature } from "../suite/theme";

type Props = {
  api: Api;
  projects: Project[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  version: number; // bumps when something changed elsewhere
};

/** The to-do list side: what's due for you (or Amy), grouped by when, with quick add. */
export function TodayView({ api, projects, onError, openTask, version }: Props) {
  const aiOn = useFeature("ai"); // the admin can turn AI help off (AMY-87)
  const [who, setWho] = useState<"me" | "amy">("me");
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [doneNow, setDoneNow] = useState<Set<string>>(new Set());
  const [plan, setPlan] = useState("");
  const [planning, setPlanning] = useState(false);

  const load = useCallback(async () => {
    try {
      const [mine, dueNobody] = await Promise.all([
        api.tasks({ assignee: who, include_done: false }),
        who === "me" ? api.tasks({ due: "today", assignee: "none", include_done: false }) : Promise.resolve([]),
      ]);
      setTasks([...mine, ...dueNobody.filter((t) => !mine.some((m) => m.id === t.id))]);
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

  const today = localToday();
  const week = new Date(Date.parse(today) + 7 * 86400000).toISOString().slice(0, 10);
  const groups: [string, Task[]][] = tasks
    ? [
        ["Overdue", tasks.filter((t) => t.due && t.due < today)],
        ["Today", tasks.filter((t) => t.due === today)],
        ["In progress", tasks.filter((t) => (!t.due || t.due > today) && statusOf(projects, t)?.category === "doing")],
        ["Next 7 days", tasks.filter((t) => t.due && t.due > today && t.due <= week && statusOf(projects, t)?.category !== "doing")],
        ["Later", tasks.filter((t) => t.due && t.due > week && statusOf(projects, t)?.category !== "doing")],
        ["No date", tasks.filter((t) => !t.due && statusOf(projects, t)?.category !== "doing")],
      ]
    : [];
  const count = (tasks ?? []).filter((t) => !doneNow.has(t.id) && t.due && t.due <= today).length;
  const dateText = new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });

  return (
    <div className="page">
      <div className="section-head">
        <div>
          <h1>My day</h1>
          <p className="muted small">
            {dateText}
            {tasks && ` · ${count ? `${count} due` : "nothing due"}`}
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
        groups
          .filter(([, items]) => items.length)
          .map(([title, items]) => (
            <section key={title} className="task-group">
              <h2 className={`label ${title === "Overdue" ? "late" : ""}`}>
                {title} <span className="muted">{items.length}</span>
              </h2>
              <ul className="task-list">
                {items.map((t) => (
                  <TaskRow
                    key={t.id}
                    task={t}
                    done={doneNow.has(t.id)}
                    onToggle={() => void toggle(t)}
                    onOpen={() => openTask(t.key)}
                    showProject
                    statusName={statusOf(projects, t)?.name}
                  />
                ))}
              </ul>
            </section>
          ))
      )}
    </div>
  );
}
