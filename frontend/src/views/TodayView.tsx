import { useCallback, useEffect, useRef, useState } from "react";
<<<<<<< HEAD
import { announce } from "../announce";
import { type Api, type Project, type Task, type TodayGroup } from "../api";
=======
import { type Api, type Habit, type Project, type Task, type TodayGroup } from "../api";
>>>>>>> e418e5d (Habits: streaks for repeating tasks, skip keeps it, miss ends it, a Habits part of Today, 12-week history (AMY-103); MCP test knows the new tools)
import { Markdown, QuickAdd, statusOf, TaskRow } from "../components";
import { useDrag, type DropTarget } from "@amy-workspaice/suite/drag";
import { Icon } from "@amy-workspaice/suite/icons";
import { useFeature } from "@amy-workspaice/suite/theme";
import { DayPlanner, type PlannerHandle } from "./DayPlanner";

const PLANNER_KEY = "amy.tasks.planner";

function plannerShown(): boolean {
  try {
    return localStorage.getItem(PLANNER_KEY) !== "off";
  } catch {
    return true;
  }
}

type Props = {
  api: Api;
  projects: Project[];
  onError: (e: unknown) => void;
  openTask: (key: string) => void;
  version: number;
};

type Spot = { group: "today" | "evening"; key: string | null; after: boolean };

/** Today (AMY-94): overdue, today and this evening, across every list and project. Drag tasks
 * (or Alt+Up/Down) to put Today and This evening in your own order (AMY-176). */
export function TodayView({ api, projects, onError, openTask, version }: Props) {
  const aiOn = useFeature("ai");
  const [who, setWho] = useState<"me" | "amy">("me");
  const [doneNow, setDoneNow] = useState<Set<string>>(new Set());
  const [plan, setPlan] = useState("");
  const [planning, setPlanning] = useState(false);
  const [groups, setGroups] = useState<TodayGroup[] | null>(null);
  const [habits, setHabits] = useState<Record<string, Habit>>({});
  const [showPlanner, setShowPlanner] = useState(plannerShown);
  const [planVersion, setPlanVersion] = useState(0);
  const planner = useRef<PlannerHandle | null>(null);

  function togglePlanner() {
    setShowPlanner((on) => {
      try {
        localStorage.setItem(PLANNER_KEY, on ? "off" : "on");
      } catch {
        return !on;
      }
      return !on;
    });
  }

  const load = useCallback(async () => {
    try {
      const v = await api.view("today", who);
      if (v.view === "today") {
        setGroups(v.groups);
        if (v.groups.some((g) => g.id === "habits" && g.tasks.length)) {
          const hs = await api.habits().catch(() => [] as Habit[]);
          setHabits(Object.fromEntries(hs.map((h) => [h.key, h])));
        }
      }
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
      setPlanVersion((v) => v + 1);
      announce(`${done ? "Completed" : "Reopened"} "${t.title}"`, async () => {
        await api.completeTask(t.key, !done);
        setDoneNow((s) => {
          const n = new Set(s);
          if (done) n.delete(t.id);
          else n.add(t.id);
          return n;
        });
      });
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

  async function place(t: Task, group: "today" | "evening", after: Task | null) {
    setGroups((gs) => {
      if (!gs) return gs;
      const rest = gs.map((g) => ({ ...g, tasks: g.tasks.filter((x) => x.id !== t.id) }));
      return rest.map((g) => {
        if (g.id !== group) return g;
        const i = after ? g.tasks.findIndex((x) => x.id === after.id) + 1 : 0;
        return { ...g, tasks: [...g.tasks.slice(0, i), t, ...g.tasks.slice(i)] };
      });
    });
    try {
      await api.planTask(t.key, "today", group === "evening", after?.key ?? "");
    } catch (e) {
      onError(e);
    }
    void load();
  }

  const movable = (id: string): id is "today" | "evening" => who === "me" && (id === "today" || id === "evening");
  const groupOf = (key: string) => groups?.find((g) => g.tasks.some((t) => t.key === key));

  function shift(t: Task, by: -1 | 1) {
    const g = groupOf(t.key);
    if (!g || !movable(g.id)) return;
    const i = g.tasks.findIndex((x) => x.id === t.id);
    const j = i + by;
    if (j < 0 || j >= g.tasks.length) return;
    void place(t, g.id, by < 0 ? (g.tasks[j - 1] ?? null) : g.tasks[j]);
  }

  const [over, setOver] = useState<Spot | null>(null);
  function spot(key: string, target: DropTarget | null): Spot | null {
    if (!target) return null;
    if (target.id.startsWith("group:")) {
      const id = target.id.slice(6);
      return movable(id) ? { group: id, key: null, after: false } : null;
    }
    const g = groupOf(target.id);
    if (!g || !movable(g.id) || target.id === key) return null;
    const r = target.el.getBoundingClientRect();
    return { group: g.id, key: target.id, after: target.y > r.top + r.height / 2 };
  }
  const drag = useDrag<string>({
    onMove: (key, target) => {
      const s = spot(key, target);
      setOver((o) => (o?.key === s?.key && o?.after === s?.after && o?.group === s?.group ? o : s));
    },
    onDrop: (key, target) => {
      setOver(null);
      if (target?.id === "planner") {
        planner.current?.drop(key, target.y);
        return;
      }
      const s = spot(key, target);
      const t = groups?.flatMap((g) => g.tasks).find((x) => x.key === key);
      const g = s && groups?.find((x) => x.id === s.group);
      if (!s || !t || !g) return;
      const rest = g.tasks.filter((x) => x.id !== t.id);
      const i = s.key ? rest.findIndex((x) => x.key === s.key) : -1;
      void place(t, s.group, s.key && i >= 0 ? (s.after ? rest[i] : (rest[i - 1] ?? null)) : null);
    },
    onCancel: () => setOver(null),
  });

  const tasks = groups?.flatMap((g) => g.tasks) ?? null;
  const count = (groups ?? []).filter((g) => g.id !== "evening" && g.id !== "blocked").reduce((n, g) => n + g.tasks.filter((t) => !doneNow.has(t.id)).length, 0);
  const where = (t: Task) => t.project_name ?? projects.find((p) => p.id === t.project_id)?.name;
  const dateText = new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });

  return (
    <div className={`today-split ${showPlanner && who === "me" ? "with-planner" : ""}`}>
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
        {who === "me" && (
          <button className={`secondary ${showPlanner ? "active" : ""}`} aria-pressed={showPlanner} onClick={togglePlanner} title="Plan the day in time blocks">
            <Icon name="timer" /> Day plan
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
        onAdded={() => {
          void load();
          setPlanVersion((v) => v + 1);
        }}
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
          .filter((g) => g.tasks.length || (drag.dragging && movable(g.id)))
          .map((g) => (
            <section key={g.id} className="task-group">
              <h2 className={`label ${g.id === "overdue" ? "late" : ""}`} data-drop={movable(g.id) ? `group:${g.id}` : undefined}>
                {g.id === "evening" && <Icon name="moon" size={12} />}
                {g.id === "blocked" && <Icon name="block" size={12} />} {g.name} <span className="muted">{g.tasks.length}</span>
                {g.id === "blocked" && <span className="muted small group-hint"> · longest first; open one to chase what it's waiting on</span>}
              </h2>
              {!g.tasks.length && (
                <p className="drop-here muted small" data-drop={`group:${g.id}`}>
                  Drop here
                </p>
              )}
              <ul className="task-list">
                {g.tasks.map((t) => (
                  <TaskRow
                    key={t.id}
                    task={t}
                    className={`${drag.dragging === t.key ? "dragging" : ""} ${over?.key === t.key ? (over.after ? "drop-after" : "drop-before") : ""}`}
                    rowProps={
                      movable(g.id) && !doneNow.has(t.id)
                        ? {
                            ...drag.source(t.key),
                            "data-drop": t.key,
                            title: "Drag to reorder, or onto the day plan (Alt+Up/Down reorders)",
                            onKeyDown: (e) => {
                              if (!e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
                              e.preventDefault();
                              shift(t, e.key === "ArrowUp" ? -1 : 1);
                            },
                          }
                        : undefined
                    }
                    done={doneNow.has(t.id)}
                    onToggle={() => void toggle(t)}
                    onOpen={() => openTask(t.key)}
                    statusName={statusOf(projects, t)?.category === "doing" ? statusOf(projects, t)?.name : undefined}
                    where={where(t)}
                    extra={
                      g.id === "habits" ? (
                        <span className="habit-acts">
                          {habits[t.key] && (
                            <span className={`habit-streak small ${habits[t.key].late ? "late" : ""}`} title={`Best ${habits[t.key].best} · done ${habits[t.key].done}, skipped ${habits[t.key].skipped}, missed ${habits[t.key].missed}`}>
                              <Icon name="repeat" size={12} /> {habits[t.key].streak}
                            </span>
                          )}
                          <button
                            className="link small row-act"
                            title="Skip today: the streak keeps going"
                            aria-label={`Skip ${t.title} today`}
                            onClick={async () => {
                              try {
                                await api.skipHabit(t.key);
                                void load();
                              } catch (e) {
                                onError(e);
                              }
                            }}
                          >
                            Skip
                          </button>
                        </span>
                      ) : who === "me" && g.id !== "blocked" && (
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
    {showPlanner && who === "me" && (
      <DayPlanner api={api} onError={onError} openTask={openTask} onChanged={() => void load()} version={version + planVersion} handle={planner} />
    )}
    </div>
  );
}
