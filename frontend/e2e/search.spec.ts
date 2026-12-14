import { expect, test } from "@playwright/test";
import { json, mockApi, repo } from "./helpers";

test("search uses the default retrieval and renders valid cards", async ({ page, context }) => {
  const calls = await mockApi(page);
  await page.goto("/");
  await expect(page.getByRole("group", { name: "Search mode" })).toHaveCount(0);
  await page.getByLabel("Search repositories").fill("rust database");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.locator("article.card")).toHaveCount(3);
  await expect(page.getByText("3 results", { exact: true })).toBeVisible();
  const search = calls.find((r) => r.url().includes("/api/search"))!;
  expect(new URL(search.url()).searchParams.has("mode")).toBe(false);
  expect(await page.locator("a button").count()).toBe(0);
  await expect(page.locator("article.card").first().getByRole("link", { name: "org1/repo-1" })).toHaveAttribute(
    "href",
    "https://github.com/org1/repo-1",
  );

  // Clicking "Similar" switches tab and does not open GitHub.
  let popups = 0;
  context.on("page", () => popups++);
  await page.getByRole("button", { name: "Find repositories similar to org1/repo-1" }).click();
  await expect(page).toHaveURL(/#explore$/);
  await expect(page.getByText("Similar to org1/repo-1")).toBeVisible();
  expect(popups).toBe(0);
});

test("verified exact hit appears once before other results; language filter remains", async ({ page }) => {
  const calls = await mockApi(page, {
    "/api/search": {
      query: "https://github.com/org2/repo-2",
      mode: "lexical",
      status: "ok",
      exact_match: repo(2),
      results: [repo(2), repo(3)],
      latency_ms: 5,
    },
  });
  await page.goto("/");
  await page.getByLabel("Search repositories").fill("https://github.com/org2/repo-2");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByText("2 results", { exact: true })).toBeVisible();
  await expect(page.locator("article.card")).toHaveCount(2);
  await expect(page.locator("article.card").first()).toContainText("org2/repo-2");
  await expect(page.locator(".summary").first()).not.toContainText(/semantic|hybrid|keyword|lexical/i);
  await page.locator("#panel-search").getByLabel("Language filter").selectOption("Rust");
  const searches = calls.filter((r) => r.url().includes("/api/search"));
  expect(new URL(searches.at(-1)!.url()).searchParams.get("language")).toBe("Rust");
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
  await expect(tablist.getByRole("tab")).toHaveCount(3);
  const search = page.getByRole("tab", { name: "Search" });
  const recommend = page.getByRole("tab", { name: "For You" });
  await expect(search).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tabpanel")).toHaveCount(1);
  await expect(search).toHaveAttribute("aria-controls", "panel-search");

  await recommend.click();
  await expect(page).toHaveURL(/#recommend$/);
  await expect(recommend).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tabpanel", { name: "For You" })).toBeVisible();

  await recommend.focus();
  await page.keyboard.press("ArrowLeft");
  await expect(page.getByRole("tab", { name: "Explore" })).toBeFocused();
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

test("shareable filters and fallback pagination preserve results", async ({ page }) => {
  const calls = await mockApi(page, {
    "/api/search": (route: Parameters<typeof json>[0]) => {
      const next = new URL(route.request().url()).searchParams.has("cursor");
      return json(route, {
        query: "tools",
        mode: "lexical",
        exact_match: null,
        results: next ? [repo(1), repo(2)] : [repo(1)],
        next_cursor: next ? null : "abc",
      });
    },
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Filters" }).click();
  await page.getByLabel("Minimum stars").selectOption("100");
  await page.getByLabel("License", { exact: true }).selectOption("MIT");
  await page.getByLabel("Recent activity").selectOption("30");
  await page.getByLabel("Search repositories").fill("tools");
  await page.keyboard.press("Enter");
  await expect(page.getByText("1 result", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Minimum stars")).toHaveValue("100");
  await page.getByRole("button", { name: "Load more" }).click();
  await expect(page.locator("article.card")).toHaveCount(2);
  const searches = calls.filter((r) => r.url().includes("/api/search")).map((r) => new URL(r.url()).searchParams);
  expect(Object.fromEntries(searches.at(-1)!)).toMatchObject({
    q: "tools",
    license_id: "MIT",
    stars_min: "100",
    cursor: "abc",
    mode: "keyword",
    pushed_from: searches.at(-2)!.get("pushed_from"),
  });
  await expect(page.getByRole("button", { name: "Load more" })).toHaveCount(0);
});

test("filters keep drafts separate and clearing a search stops automatic requests", async ({ page }) => {
  const calls = await mockApi(page);
  await page.goto("/");
  const input = page.getByLabel("Search repositories");
  await page.keyboard.press("/");
  await expect(input).toBeFocused();
  await input.fill("tools");
  await input.press("Enter");
  await expect(page.locator("article.card")).toHaveCount(3);
  await input.fill("draft");
  await page.locator("#panel-search").getByLabel("Language filter").selectOption("Rust");
  await expect(page).toHaveURL(/q=tools&language=Rust/);
  await expect(input).toHaveValue("draft");
  await page.getByRole("button", { name: "Clear all", exact: true }).click();
  await expect(page).toHaveURL(/q=tools$/);
  await input.press("Escape");
  await expect(input).toHaveValue("");
  await input.fill("draft");
  await page.locator("#panel-search").getByLabel("Language filter").selectOption("Rust");
  await expect(page).toHaveURL(/#search$/);
  expect(calls.filter(r => r.url().includes("/api/search") && r.url().includes("draft"))).toHaveLength(0);
});

test("empty results can rerun the same query without filters", async ({ page }) => {
  await mockApi(page, {
    "/api/search": (route: Parameters<typeof json>[0]) =>
      json(route, {
        query: "database",
        mode: "semantic",
        results: new URL(route.request().url()).searchParams.has("stars_min") ? [] : [repo(1)],
      }),
  });
  await page.goto("/#search?q=database&stars_min=10000");
  await expect(page.getByRole("button", { name: "Filters (1)" })).toBeVisible();
  await page.getByRole("button", { name: "Search without filters" }).click();
  await expect(page).toHaveURL(/#search\?q=database$/);
  await expect(page.locator("article.card")).toHaveCount(1);
});
