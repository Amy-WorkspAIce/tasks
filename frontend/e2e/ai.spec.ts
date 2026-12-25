import { expect, test } from "@playwright/test";
import { signIn } from "@amy-workspaice/suite/testing";

const fakeAi = process.env.AMY_FAKE_AI_URL ?? "";

async function asked(path: string): Promise<{ path: string; body: { messages?: { content: string }[] } }[]> {
  const r = await fetch(`${fakeAi}/fake/requests`);
  return ((await r.json()) as { path: string; body: { messages?: { content: string }[] } }[]).filter((x) => x.path === path);
}

test.beforeEach(async ({}, info) => {
  test.skip(info.project.name !== "desktop", "once is enough");
  test.skip(!fakeAi, "needs the fake AI (e2e.yml fake-ai: true)");
});

test("Draft with Amy fills in a status update from the project's facts", async ({ page }) => {
  await signIn(page, undefined, ".main");
  await page.goto("/p/WEB/overview");
  await page.getByRole("button", { name: /Draft with Amy/ }).click();
  await expect(page.locator(".overview-status textarea")).toHaveValue(/two tasks are overdue/, { timeout: 15_000 });
  await expect(page.locator(".overview-status .segmented button.active")).toHaveText(/risk/i);
  const prompts = await asked("/v1/chat/completions");
  expect(prompts.some((p) => (p.body.messages ?? []).some((m) => m.content.includes("Website relaunch")))).toBe(true);
});

test("Break down suggests subtasks to pick from", async ({ page }) => {
  await signIn(page, undefined, ".main");
  await page.goto("/p/WEB/list?task=WEB-2");
  const drawer = page.getByRole("dialog", { name: "Task" });
  await drawer.getByRole("button", { name: /Break down/ }).click();
  await expect(drawer.locator(".suggest li")).toHaveCount(3, { timeout: 15_000 });
  await expect(drawer.locator(".suggest")).toContainText("Wire up the payment provider");
});
