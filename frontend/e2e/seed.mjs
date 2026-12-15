// Fills a fresh Tasks with enough to look at every screen (used by the phone check).
// Usage: AMY_URL=http://127.0.0.1:8530 AMY_KEY=test-key node e2e/seed.mjs
const url = process.env.AMY_URL ?? "http://127.0.0.1:8530";
const key = process.env.AMY_KEY ?? "test-key";

async function call(method, path, body) {
  const r = await fetch(url + path, {
    method,
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) throw new Error(`${method} ${path}: ${r.status} ${await r.text()}`);
  return r.status === 204 ? null : r.json();
}

for (let i = 0; i < 60; i++) {
  try {
    if ((await fetch(url + "/health")).ok) break;
  } catch {}
  await new Promise((r) => setTimeout(r, 500));
}

const day = (n) => new Date(Date.now() + n * 86400000).toISOString().slice(0, 10);
await call("POST", "/api/projects", { key: "WEB", name: "Website relaunch with a rather long project name" });
const epic = await call("POST", "/api/tasks", { project: "WEB", title: "Checkout", type: "epic" });
const tasks = [
  { title: "Fix the login page on Safari when the password manager fills the form", due: day(-1), priority: "high", labels: ["bug", "frontend"] },
  { title: "Write release notes", due: day(0), labels: ["docs"], estimate: 3 },
  { title: "Plan the next sprint", due: day(3), status: "doing" },
  { title: "Pay the hosting invoice", due: day(10), status: "done" },
  { title: "Supercalifragilisticexpialidociousandthensomemorewithoutspaces", parent_id: epic.id },
  { title: "Tidy the backlog" },
];
for (const t of tasks) {
  const made = await call("POST", "/api/tasks", { project: "WEB", assignee: "me", ...t, status: undefined });
  if (t.status) await call("POST", `/api/tasks/${made.key}/move`, { status: t.status });
}
await call("PATCH", "/api/tasks/WEB-3", { checklist: [{ text: "Draft", done: true }, { text: "Review", done: false }] });
await call("POST", "/api/tasks/WEB-3/comments", { body: "Looks good. Can you check the wording before Friday?" });
await call("POST", "/api/notes", { title: "Launch checklist", project: "WEB", body: "# Launch\n\n- [ ] DNS\n- [ ] Analytics\n\n| Step | Who |\n| --- | --- |\n| Deploy | Sam |" });
await call("POST", "/api/notes", { title: "Personal note", body: "Plain text that goes on for a while to see how it wraps on a narrow screen." });
console.log("seeded");
