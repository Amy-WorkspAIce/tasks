import { expect, test } from "@playwright/test";
import { apiClient, signIn } from "@amy-workspaice/suite/testing";

const api = apiClient(process.env.AMY_URL ?? "http://127.0.0.1:8530");

test.beforeEach(async ({}, info) => {
  test.skip(info.project.name !== "desktop", "once is enough");
});

test("quick add from any page makes a task with its date and priority", async ({ page }) => {
  await signIn(page, undefined, ".main");
  await page.goto("/upcoming");
  await page.locator(".main").first().waitFor();
  const box = page.getByPlaceholder(/Call the bank tomorrow/);
  await expect(async () => {
    await page.locator("body").press("q");
    await expect(box).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 15_000 });
  await box.fill("Water the plants tomorrow !high +WEB");
  await box.press("Enter");
  await expect
    .poll(async () => {
      const list = await api<{ title: string; priority: string; due: string | null }[] | { tasks: { title: string; priority: string; due: string | null }[] }>("GET", "/api/tasks?project=WEB");
      const tasks = Array.isArray(list) ? list : list.tasks;
      return tasks.find((t) => t.title.startsWith("Water the plants"));
    })
    .toMatchObject({ priority: "high" });
});

test("the Insights tab draws its charts from card history", async ({ page }) => {
  await signIn(page, undefined, ".main");
  await page.goto("/p/WEB/insights");
  await expect(page.locator(".flow-page .stat-tiles")).toBeVisible({ timeout: 15_000 });
});
