// Every Tasks screen at phone widths (AMY-118): nothing scrolls sideways, and a screenshot of
// each for people to look at (CI keeps them as an artifact).
import { expect, test, type Page } from "@playwright/test";

const KEY = process.env.AMY_KEY ?? "test-key";

const SCREENS: { name: string; path: string; open?: (p: Page) => Promise<void> }[] = [
  { name: "today", path: "/" },
  { name: "board", path: "/p/WEB" },
  { name: "backlog", path: "/p/WEB/backlog" },
  { name: "calendar", path: "/p/WEB/calendar" },
  { name: "project-notes", path: "/p/WEB/notes" },
  { name: "project-settings", path: "/p/WEB/settings" },
  { name: "notes", path: "/notes" },
  { name: "search", path: "/search?q=the" },
  { name: "activity", path: "/activity" },
  { name: "trash", path: "/trash" },
  { name: "settings", path: "/settings" },
  { name: "task", path: "/browse/WEB-3" },
  {
    name: "menu",
    path: "/",
    open: async (p) => {
      await p.getByRole("button", { name: "Menu" }).click();
    },
  },
  {
    name: "board-menu",
    path: "/p/WEB",
    open: async (p) => {
      await p.getByLabel("Board settings").click();
    },
  },
];

// Tasks keeps a live stream open, so the network never goes idle: wait for the page instead.
async function settle(page: Page) {
  await page.locator(".main").first().waitFor({ timeout: 10_000 });
  await page.waitForFunction(() => !document.body.innerText.includes("Loading…"), null, { timeout: 10_000 }).catch(() => {});
  await page.waitForTimeout(300);
}

async function signIn(page: Page) {
  await page.goto(`/#amy-key=${KEY}`);
  await settle(page);
}

for (const s of SCREENS) {
  test(`${s.name} fits a phone`, async ({ page }, info) => {
    await signIn(page);
    await page.goto(s.path);
    await settle(page);
    if (s.open) await s.open(page);
    await page.waitForTimeout(250);
    await page.screenshot({ path: `e2e/screens/${info.project.name}/${s.name}.png`, fullPage: true });
    const wide = await page.evaluate(() => {
      const w = document.documentElement.clientWidth;
      // The page itself mustn't scroll sideways (the board's own columns may).
      return { page: document.documentElement.scrollWidth - w, body: document.body.scrollWidth - w };
    });
    expect(wide.page, "the page scrolls sideways").toBeLessThanOrEqual(1);
    expect(wide.body, "the page scrolls sideways").toBeLessThanOrEqual(1);
  });
}
