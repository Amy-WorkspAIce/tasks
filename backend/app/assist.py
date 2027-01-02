"""AI help inside the app, through the AI Platform: break a task down, draft its description,
summarize a sprint, plan the day, and pull action items out of a note.

Suggestions come back for the user to review; nothing is created here. The model is the one
picked in Settings (``ai_model``) while it's installed, else the suite's writing model
(``auto:writing``, chosen once in the AI Platform, AMY-269).
"""

import datetime as dt
import json
import re

from amy_common.ai import AIClient, AIError

from app.service import Tracker


class AssistError(Exception):
    """Shown to the user as is."""


SYSTEM = (
    "You help someone manage their work in a task tracker. Be concrete and brief. When asked "
    "for JSON, answer with only the JSON, no prose and no code fences."
)


def _json(text: str, kind: type):
    """The first JSON array or object in a reply (models wrap it in prose or fences)."""
    text = re.sub(r"```(?:json)?", "", text)
    opener = "[" if kind is list else "{"
    start = text.find(opener)
    while start >= 0:
        depth = 0
        for i in range(start, len(text)):
            if text[i] in "[{":
                depth += 1
            elif text[i] in "]}":
                depth -= 1
                if depth == 0:
                    try:
                        value = json.loads(text[start : i + 1])
                    except ValueError:
                        break
                    if isinstance(value, kind):
                        return value
                    break
        start = text.find(opener, start + 1)
    raise AssistError(
        "The model didn't answer in the expected format. Try again, or pick another model "
        "in Settings."
    )


def _task_text(t: dict) -> str:
    bits = [f"{t['key']}: {t['title']}"]
    if t.get("description"):
        bits.append(f"Description:\n{t['description'][:4000]}")
    if t.get("checklist"):
        bits.append("Checklist: " + "; ".join(c["text"] for c in t["checklist"]))
    return "\n".join(bits)


class Assistant:
    def __init__(self, tracker: Tracker, ai: AIClient):
        self.tracker = tracker
        self.ai = ai

    async def model(self) -> str:
        """The model picked in Settings while it's installed, else the suite's writing model,
        chosen once in the AI Platform (AMY-269)."""
        try:
            return await self.ai.model_for("writing", self.tracker.settings().get("ai_model"))
        except AIError as exc:
            raise AssistError(str(exc)) from exc

    async def ask(self, prompt: str, max_tokens: int = 1200) -> str:
        try:
            return await self.ai.complete(
                await self.model(),
                [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                max_tokens=max_tokens, temperature=0.4,
            )  # fmt: skip
        except AIError as exc:
            raise AssistError(str(exc)) from exc

    async def breakdown(self, t: dict) -> list[dict]:
        reply = await self.ask(
            "Break this task into 3-8 concrete subtasks, in the order to do them. Each is a "
            "short imperative title (and optionally one sentence of detail).\n\n"
            f"{_task_text(t)}\n\n"
            'Answer as JSON: [{"title": "...", "description": "..."}]'
        )
        items = _json(reply, list)
        out = []
        for x in items[:12]:
            title = str((x or {}).get("title") if isinstance(x, dict) else x).strip()[:300]
            if title:
                detail = str(x.get("description") or "")[:2000] if isinstance(x, dict) else ""
                out.append({"title": title, "description": detail})
        if not out:
            raise AssistError("The model suggested no subtasks. Try again.")
        return out

    async def describe(self, t: dict) -> str:
        reply = await self.ask(
            "Write a description for this task in Markdown: a short paragraph on what and why, "
            "then a list of acceptance criteria as '- [ ]' items. Keep what's already there "
            "and improve it. No heading with the title.\n\n" + _task_text(t),
            max_tokens=900,
        )
        return reply.strip()

    async def sprint_summary(self, report: dict) -> str:
        s = report["sprint"]
        lines = [
            f"Sprint: {s['name']} ({s['state']}, {s['start'] or '?'} to {s['end'] or '?'})",
            f"Goal: {s['goal'] or 'none'}",
            f"Committed: {report['committed']} {report['unit']}",
            "Done: " + "; ".join(f"{t['key']} {t['title']}" for t in report["done"])
            or "Done: none",
            "Not done: " + "; ".join(f"{t['key']} {t['title']}" for t in report["not_done"]),
            "Added after the start: "
            + "; ".join(f"{t['key']} {t['title']}" for t in report["added"]),
            "Remaining per day: "
            + ", ".join(
                f"{d['date'][5:]}={d['remaining']}"
                for d in report["days"]
                if d["remaining"] is not None
            ),  # fmt: skip
        ]
        reply = await self.ask(
            "Summarize this sprint for a status update in Markdown: how it went against the "
            "goal, what got done, what slipped and why it might have, scope changes, and one "
            "or two suggestions. Under 200 words.\n\n" + "\n".join(lines),
            max_tokens=700,
        )
        return reply.strip()

    async def plan_day(self, today: dt.date) -> str:
        open_ = self.tracker.list_tasks(assignee="me", include_done=False, limit=300)
        if not open_:
            return "Nothing is open for you. Enjoy the day, or add a task."
        lines = []
        for t in open_[:80]:
            meta = [t["priority"]] if t["priority"] != "none" else []
            if t["due"]:
                meta.append(f"due {t['due']}")
            if t["estimate"]:
                meta.append(f"{t['estimate']:g} pts")
            if t["blocked"]:
                meta.append("blocked")
            lines.append(f"- {t['key']} {t['title']}" + (f" ({', '.join(meta)})" if meta else ""))
        reply = await self.ask(
            f"Today is {today.isoformat()} ({today.strftime('%A')}). Here are my open tasks:\n"
            + "\n".join(lines)
            + "\n\nSuggest a realistic plan for today in Markdown: what to do first and why "
            "(overdue and urgent first, blocked ones last), at most 6 tasks by key and title, "
            "and what can wait. Under 150 words.",
            max_tokens=700,
        )
        return reply.strip()

    async def week_summary(self, review: dict) -> str:
        r = review["report"]
        lines = [f"Week {review['week']}, finished in the last 7 days:"]
        lines += [f"- {t['title']}" + (f" ({t['project']})" if t["project"] else "")
                  for t in r["finished"][:60]]  # fmt: skip
        if r["stats"]:
            s = r["stats"]
            lines.append(f"Count {s['finished']} (week before {s['week_before']}), "
                         f"streak {s['streak']} days.")  # fmt: skip
        for step in review["steps"]:
            if step["items"]:
                lines.append(f"{step['name']}: {len(step['items'])} open.")
        reply = await self.ask(
            "Write a short, warm weekly report in Markdown for the person whose week this is: "
            "what got done (group related work, name the main themes), what's waiting for a "
            "decision, and one suggestion for next week. No made-up facts. Under 150 words."
            "\n\n" + "\n".join(lines),
            max_tokens=600,
        )
        return reply.strip()

    async def status_update(self, o: dict) -> dict:
        """A draft status update for a project from its overview (AMY-110)."""
        c = o["counts"]
        epics = "; ".join(f"{e['key']} {e['title']} {e['done']}/{e['total']}"
                          + (" LATE" if e["late"] else "") for e in o["epics"][:15])  # fmt: skip
        miles = "; ".join(f"{m['title']} due {m['due']}" + (" LATE" if m["late"] else "")
                          for m in o["milestones"] if not m["done"])[:1500]  # fmt: skip
        recent = "; ".join(f"{r['key']} {r['field']} → {r['new']}" for r in o["recent"][:10])
        reply = await self.ask(
            f"Write a short status update for the project {o['project']['name']}. Facts: "
            f"{c['done']} of {c['total']} tasks done, {c['open']} open, {c['overdue']} overdue, "
            f"{c['blocked']} blocked. Epics: {epics or 'none'}. Open milestones: "
            f"{miles or 'none'}. Recent changes: {recent or 'none'}.\n"
            "Pick on_track, at_risk or off_track from the facts (late milestones or many "
            "overdue/blocked tasks mean at risk or off track). Write 3-6 plain sentences in "
            "Markdown: what moved, what's at risk, what's next. Don't invent facts.\n"
            'Answer as JSON: {"status": "on_track", "body": "..."}',
            max_tokens=800,
        )
        got = _json(reply, dict)
        status = (
            got.get("status")
            if got.get("status") in ("on_track", "at_risk", "off_track")
            else "on_track"
        )
        return {"status": status, "body": str(got.get("body") or "").strip()[:5000]}

    async def brain_dump(self, text: str, today: dt.date, places: list[str]) -> list[dict]:
        """A ramble (typed or said) as suggested tasks for review (AMY-107)."""
        where = ", ".join(places[:40]) or "none"
        reply = await self.ask(
            f"Today is {today.isoformat()} ({today:%A}). Someone dumped what's on their mind. "
            "Turn every distinct thing they need or want to do into a task. For each: a short "
            "imperative title, a due date (YYYY-MM-DD) only if they say when, priority "
            "(urgent/high/medium/low/none) only if it's clear, and the list or project it "
            f"belongs in, picked only from these keys if one clearly fits: {where}. Leave out "
            "feelings, facts and things already done.\n\n"
            f"{text[:12000]}\n\n"
            'Answer as JSON: [{"title": "...", "due": null, "priority": "none", "project": null}]',
            max_tokens=1500,
        )
        keys = {p.upper() for p in places}
        out = []
        for x in _json(reply, list)[:40]:
            if not isinstance(x, dict) or not str(x.get("title") or "").strip():
                continue
            item = {"title": str(x["title"]).strip()[:300]}
            due = str(x.get("due") or "")
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
                item["due"] = due
            if x.get("priority") in ("urgent", "high", "medium", "low"):
                item["priority"] = x["priority"]
            proj = str(x.get("project") or "").upper()
            if proj in keys:
                item["project"] = proj
            out.append(item)
        return out

    async def note_tasks(self, note: dict, today: dt.date) -> list[dict]:
        reply = await self.ask(
            f"Today is {today.isoformat()}. Pull the action items out of this note as tasks. "
            "Use only what the note asks for; skip things already done ([x]). For each: a "
            "short imperative title, a due date (YYYY-MM-DD) only if the note gives one, "
            "priority (urgent/high/medium/low/none) only if it's clear, and assignee "
            "('me', 'amy' or a name) only if the note names one.\n\n"
            f"# {note['title']}\n{note['body'][:12000]}\n\n"
            'Answer as JSON: [{"title": "...", "due": null, "priority": "none", "assignee": ""}]',
            max_tokens=1500,
        )
        items = _json(reply, list)
        out = []
        for x in items[:30]:
            if not isinstance(x, dict) or not str(x.get("title") or "").strip():
                continue
            item = {"title": str(x["title"]).strip()[:300]}
            due = str(x.get("due") or "")
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
                item["due"] = due
            if x.get("priority") in ("urgent", "high", "medium", "low"):
                item["priority"] = x["priority"]
            if x.get("assignee"):
                item["assignee"] = str(x["assignee"])[:60]
            out.append(item)
        return out

    async def triage(self, tasks: list[dict], places: list[dict]) -> list[dict]:
        """Where each Inbox task belongs (AMY-93), picked only from the person's own lists,
        projects and sections. Suggestions only: nothing moves until the person agrees."""
        menu = "\n".join(
            f"- {p['key']}: {p['name']}"
            + (f" (sections: {', '.join(p['sections'])})" if p.get("sections") else "")
            for p in places[:80]
        )
        items = "\n".join(f"- {t['key']}: {t['title']}" for t in tasks[:40])
        reply = await self.ask(
            "Someone is emptying their inbox. For each task, pick the list or project it most "
            "likely belongs in, from theirs only, and a section of it if one fits. If nothing "
            "fits, use null.\n\n"
            f"Their lists and projects:\n{menu}\n\nInbox:\n{items}\n\n"
            'Answer as JSON: [{"key": "ME-3", "project": "GRO", "section": "Dairy", '
            '"reason": "a few words"}]',
            max_tokens=1500,
        )
        known = {p["key"].upper(): p for p in places}
        out = []
        for x in _json(reply, list):
            if not isinstance(x, dict) or str(x.get("project") or "").upper() not in known:
                continue
            p = known[str(x["project"]).upper()]
            section = x.get("section") if x.get("section") in p.get("sections", []) else None
            out.append({"key": str(x.get("key") or ""), "project": p["key"],
                        "project_name": p["name"], "section": section,
                        "reason": str(x.get("reason") or "")[:200]})  # fmt: skip
        return out
