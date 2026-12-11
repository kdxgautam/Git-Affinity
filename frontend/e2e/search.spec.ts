import { expect, test } from "@playwright/test";
import { json, mockApi } from "./helpers";

test("search loads with semantic default and renders valid cards", async ({ page, context }) => {
  const calls = await mockApi(page);
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Semantic" })).toHaveAttribute("aria-pressed", "true");
  await page.getByLabel("Search repositories").fill("rust database");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.locator("article.card")).toHaveCount(3);
  await expect(page.getByText("3 results · semantic")).toBeVisible();
  const search = calls.find((r) => r.url().includes("/api/search"))!;
  expect(new URL(search.url()).searchParams.get("mode")).toBe("semantic");
  expect(await page.locator("a button").count()).toBe(0);
  await expect(page.locator("article.card").first().getByRole("link", { name: "org1/repo-1" })).toHaveAttribute(
    "href",
    "https://github.com/org1/repo-1",
  );

  // Clicking "Similar" switches tab and does not open GitHub.
  let popups = 0;
  context.on("page", () => popups++);
  await page.getByRole("button", { name: "Find repositories similar to org1/repo-1" }).click();
  await expect(page).toHaveURL(/#recommend$/);
  await expect(page.getByText("Similar to org1/repo-1")).toBeVisible();
  expect(popups).toBe(0);
});

test("search error shows retry; 503 message", async ({ page }) => {
  let n = 0;
  await mockApi(page, {
    "/api/search": (route: Parameters<typeof json>[0]) =>
      ++n === 1
        ? json(route, {}, 503)
        : json(route, { query: "x", mode: "semantic", status: "ok", exact_match: null, results: [], latency_ms: 1 }),
  });
  await page.goto("/");
  await page.getByLabel("Search repositories").fill("anything");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("alert")).toContainText("temporarily unavailable");
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByText("No matching repositories")).toBeVisible();
});

test("tabs switch via click and keyboard and update the hash", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  const tablist = page.getByRole("tablist");
  await expect(tablist.getByRole("tab")).toHaveCount(2);
  const search = page.getByRole("tab", { name: "Search" });
  const recommend = page.getByRole("tab", { name: "Recommendations" });
  await expect(search).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tabpanel")).toHaveCount(1);
  await expect(search).toHaveAttribute("aria-controls", "panel-search");

  await recommend.click();
  await expect(page).toHaveURL(/#recommend$/);
  await expect(recommend).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tabpanel", { name: "Recommendations" })).toBeVisible();

  await recommend.focus();
  await page.keyboard.press("ArrowLeft");
  await expect(page).toHaveURL(/#search$/);
  await expect(search).toBeFocused();
  await expect(search).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("End");
  await expect(recommend).toBeFocused();
  await expect(page).toHaveURL(/#recommend$/);
  await page.keyboard.press("ArrowRight"); // wraps around
  await expect(page).toHaveURL(/#search$/);
});
