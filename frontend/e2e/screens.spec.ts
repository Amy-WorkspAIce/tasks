import { expect, test } from "@playwright/test";
import { screenTests, type Screen } from "@amy-workspaice/suite/testing";

const SCREENS: Screen[] = [
  { name: "today", path: "/" },
  { name: "upcoming", path: "/upcoming" },
  { name: "anytime", path: "/anytime" },
  { name: "logbook", path: "/logbook" },
  { name: "overview", path: "/p/WEB/overview" },
  { name: "board", path: "/p/WEB" },
  { name: "list", path: "/p/WEB/list" },
  { name: "backlog", path: "/p/WEB/backlog" },
  { name: "calendar", path: "/p/WEB/calendar" },
  { name: "timeline", path: "/p/WEB/timeline" },
  { name: "insights", path: "/p/WEB/insights" },
  { name: "project-notes", path: "/p/WEB/notes" },
  { name: "project-settings", path: "/p/WEB/settings" },
  { name: "notes", path: "/notes" },
  { name: "search", path: "/search?q=the" },
  { name: "activity", path: "/activity" },
  { name: "progress", path: "/progress" },
  { name: "review", path: "/review" },
  { name: "forms", path: "/forms" },
  { name: "portfolio", path: "/portfolio" },
  { name: "capture", path: "/capture" },
  { name: "trash", path: "/trash" },
  { name: "settings", path: "/settings" },
  { name: "task", path: "/browse/WEB-3" },
  {
    name: "menu",
    path: "/",
    phoneOnly: true,
    open: async (p) => {
      await (p as unknown as import("@playwright/test").Page).getByRole("button", { name: "Menu" }).click();
    },
  },
  {
    name: "board-menu",
    path: "/p/WEB",
    open: async (p) => {
      await (p as unknown as import("@playwright/test").Page).getByLabel("Board settings").click();
    },
  },
];

screenTests(test, expect, SCREENS, { root: ".main" });
