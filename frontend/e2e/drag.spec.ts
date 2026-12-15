// Drag and drop with pointer events (AMY-84): a mouse drag, and a finger that holds then moves.
import { expect, test, type Page } from "@playwright/test";

const KEY = process.env.AMY_KEY ?? "test-key";
const URL = process.env.AMY_URL ?? "http://127.0.0.1:8530";

test.beforeEach(async ({}, info) => {
  test.skip(info.project.name !== "390", "once is enough");
  // Put the cards back where the seed left them.
  for (const [key, status] of [["WEB-7", "todo"], ["WEB-4", "doing"]])
    await fetch(`${URL}/api/tasks/${key}/move`, {
      method: "POST",
      headers: { Authorization: `Bearer ${KEY}`, "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    });
});

async function statusOf(key: string): Promise<string> {
  const r = await fetch(`${URL}/api/tasks/${key}`, { headers: { Authorization: `Bearer ${KEY}` } });
  return ((await r.json()) as { status: string }).status;
}

// Where to put the pointer over a column: the middle of its visible part, away from the edges.
async function spotIn(page: Page, status: string) {
  const b = (await page.locator(`[data-drop$="|${status}"]`).first().boundingBox())!;
  const w = page.viewportSize()!.width;
  const left = Math.max(b.x, 60);
  const right = Math.min(b.x + b.width, w - 60);
  return { x: (left + right) / 2, y: b.y + 30, visible: right - left > 40 };
}

async function openBoard(page: Page) {
  await page.goto(`/#amy-key=${KEY}`);
  await page.goto("/p/WEB");
  await page.locator(".card-task").first().waitFor();
}

test("a finger holds a card, then drags it to the next column", async ({ page }) => {
  await openBoard(page);
  const card = page.locator(".card-task", { hasText: "Tidy the backlog" });
  const box = (await card.boundingBox())!;
  const x = box.x + 40;
  const y = box.y + 20;
  const cdp = await page.context().newCDPSession(page);
  const touch = (type: string, px: number, py: number) =>
    cdp.send("Input.dispatchTouchEvent", { type, touchPoints: type === "touchEnd" ? [] : [{ x: px, y: py }] });
  await touch("touchStart", x, y);
  await page.waitForTimeout(500); // long press picks it up
  await expect(page.locator(".drag-ghost")).toHaveCount(1);
  // Toward the right edge: the board scrolls to the next column.
  const w = page.viewportSize()!.width;
  for (let i = 1; i <= 8; i++) await touch("touchMove", x + ((w - 10 - x) * i) / 8, y + 40);
  await page.waitForTimeout(250); // near the edge: the board scrolls
  await touch("touchMove", w / 2, y + 40);
  const spot = await spotIn(page, "doing");
  expect(spot.visible).toBe(true);
  await touch("touchMove", spot.x, spot.y);
  await page.waitForTimeout(100);
  await touch("touchEnd", 0, 0);
  await expect.poll(() => statusOf("WEB-7")).toBe("doing");
  await expect(page.locator(".drag-ghost")).toHaveCount(0);
});

test("moving a finger straight away scrolls instead of dragging", async ({ page }) => {
  await openBoard(page);
  const card = page.locator(".card-task", { hasText: "Write release notes" });
  const box = (await card.boundingBox())!;
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: box.x + 30, y: box.y + 20 }] });
  await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: box.x + 30, y: box.y - 60 }] });
  await page.waitForTimeout(500);
  await expect(page.locator(".drag-ghost")).toHaveCount(0);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
});

test("a mouse drags a card back, and the click after doesn't open it", async ({ page }) => {
  await openBoard(page);
  const card = page.locator(".card-task", { hasText: "Plan the next sprint" });
  await card.scrollIntoViewIfNeeded();
  await page.waitForTimeout(400); // let the column snap into place
  const box = (await card.boundingBox())!;
  await page.mouse.move(box.x + 30, box.y + 20);
  await page.mouse.down();
  await page.mouse.move(box.x + 40, box.y + 30, { steps: 3 });
  await page.mouse.move(5, box.y + 30, { steps: 8 });
  await page.waitForTimeout(1200); // left edge: scrolls back to To do
  await page.mouse.move(page.viewportSize()!.width / 2, box.y + 30, { steps: 3 });
  const spot = await spotIn(page, "todo");
  expect(spot.visible).toBe(true);
  await page.mouse.move(spot.x, spot.y, { steps: 3 });
  await page.mouse.up();
  await expect.poll(() => statusOf("WEB-4")).toBe("todo");
  await expect(page.locator(".drawer")).toHaveCount(0);
});
