import { expect, test, type Page, type Request, type Route } from "@playwright/test";
import { anonymous, explained, json, mockApi, recs } from "./helpers";

const account = { authenticated: true, login: "octocat", preferences: null, avatar_url: null };
const saved = (route: Route) => route.fulfill({ status: 204 });
const events = (calls: Request[]) =>
  calls.filter((r) => r.url().endsWith("/api/events")).flatMap((r) => r.postDataJSON().events);
const noOverflow = async (page: Page) =>
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

for (const width of [375, 1280]) {
  test(`anonymous feedback and policy navigation at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 812 });
    let attempts = 0;
    const calls = await mockApi(page, {
      "/api/feedback": (route: Route) => (++attempts === 1 ? json(route, {}, 503) : saved(route)),
    });
    await page.goto("/");
    await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href", /^https?:\/\/[^/]+\/$/);
    await page.getByRole("link", { name: "Privacy Policy" }).click();
    await expect(page.getByRole("heading", { name: "Privacy Policy" })).toBeVisible();
    await noOverflow(page);
    await page.getByRole("link", { name: "Terms of Use" }).click();
    await expect(page.getByRole("heading", { name: "Terms of Use" })).toBeVisible();
    await noOverflow(page);
    await page.locator("footer").getByRole("link", { name: "Contact & feedback" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await dialog.getByRole("combobox").selectOption("bug");
    await dialog.getByLabel("Message", { exact: true }).fill("Search takes a long time.");
    const submit = dialog.getByRole("button", { name: "Send feedback" });
    await submit.click();
    await expect(dialog.getByRole("alert")).toContainText("temporarily unavailable");
    await expect(dialog.getByRole("textbox")).toHaveValue("Search takes a long time.");
    await noOverflow(page);
    await submit.click();
    await expect(dialog.getByRole("status")).toContainText("feedback has been sent");
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    const request = calls.find((r) => r.url().endsWith("/api/feedback"))!;
    expect(request.postDataJSON()).toEqual({ category: "bug", message: "Search takes a long time." });
    expect(request.headers()["x-requested-with"]).toBe("fetch");
  });

  test(`explicit preference actions, impressions, result clicks and suppression at ${width}px`, async ({
    page,
    context,
  }) => {
    await context.route("https://github.com/**", (route) => route.fulfill({ status: 200, body: "" }));
    await page.setViewportSize({ width, height: 812 });
    const calls = await mockApi(page, {
      "/api/me": account,
      "/api/recommendations/feedback": saved,
      "/api/recommendations": recs({ results: [explained(1), explained(2), explained(3)] }),
    });
    await page.goto("/#recommend");
    await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", "noindex,nofollow");
    const first = page.locator("article.card").first();
    await first.scrollIntoViewIfNeeded();
    await expect
      .poll(() => events(calls))
      .toContainEqual({ event: "recommendation_impression", repository_id: 1, position: 1 });
    await first.getByRole("link", { name: "org1/repo-1" }).click();
    await expect
      .poll(() => events(calls))
      .toContainEqual({ event: "recommendation_click", repository_id: 1, position: 1 });
    const ratings = () => calls.filter((r) => r.url().endsWith("/api/recommendations/feedback"));
    expect(ratings()).toHaveLength(0);
    await first.getByRole("button", { name: "Interested", exact: true }).click();
    await expect(first.getByRole("button", { name: "Interested", exact: true })).toHaveAttribute("aria-pressed", "true");
    await first.getByRole("button", { name: "Hide repository" }).click();
    await expect(page.getByText("org1/repo-1 removed from For You.")).toBeVisible();
    await first.getByRole("button", { name: "Not interested" }).click();
    await expect(page.getByText("1 recommendation for @octocat")).toBeVisible();
    expect(ratings().map((r) => r.postDataJSON())).toEqual([
      { action: "interested", repository_id: 1, position: 1, mode: "profile", strategy: "weighted_recency" },
      { action: "hide", repository_id: 1, position: 1, mode: "profile", strategy: "weighted_recency" },
      { action: "not_interested", repository_id: 2, position: 2, mode: "profile", strategy: "weighted_recency" },
    ]);
    await noOverflow(page);
    expect(events(calls).filter((e) => e.event === "recommendation_impression" && e.repository_id === 1)).toHaveLength(
      1,
    );
  });
}

test("deletion requires confirmation and drops personalised state", async ({ page }) => {
  let deleted = false;
  const calls = await mockApi(page, {
    "/api/me": (route: Route) => {
      if (route.request().method() === "DELETE") {
        deleted = true;
        return saved(route);
      }
      return json(route, deleted ? anonymous : account);
    },
  });
  await page.goto("/#recommend");
  await expect(page.getByText("2 recommendations for @octocat")).toBeVisible();
  const remove = page.getByRole("button", { name: "Delete my data", exact: true });
  await remove.click();
  await page.getByRole("button", { name: "Cancel" }).click();
  expect(deleted).toBe(false);
  await remove.click();
  await page.getByRole("button", { name: "Permanently delete my data" }).click();
  await expect(page.getByText("Your GitAffinity data has been deleted.")).toBeVisible();
  const request = calls.find((r) => r.method() === "DELETE")!;
  expect(request.headers()["x-requested-with"]).toBe("fetch");
  expect(request.headers()["x-confirm-login"]).toBe(account.login);
  await expect(page.locator("#panel-recommend article.card")).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Find projects that fit you" })).toBeVisible();
});

test("zero-result telemetry excludes user text and delivery failure cannot break search", async ({ page }) => {
  const calls = await mockApi(page, {
    "/api/events": (route: Route) => route.abort(),
    "/api/search": { query: "secret phrase", mode: "semantic", results: [], exact_match: null },
  });
  await page.goto("/#search?q=secret+phrase");
  await expect(page.getByText("No matching repositories", { exact: false })).toBeVisible();
  await expect.poll(() => events(calls)).toEqual([{ event: "visit" }, { event: "search" }, { event: "zero_results" }]);
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("crawlable public pages and sitemap exclude private routes", async ({ request }) => {
  expect(await (await request.get("/")).text()).toContain("Find open source worth contributing to");
  const sitemap = await (await request.get("/sitemap.xml")).text();
  expect(sitemap).toContain("/privacy.html");
  expect(sitemap).toContain("/terms.html");
  expect(sitemap).not.toMatch(/#recommend|\/api\/|\/auth\//);
  const robots = await (await request.get("/robots.txt")).text();
  expect(robots).toContain("Disallow: /auth/");
  expect(robots).toContain("Disallow: /api/");
});

test("a changed account cannot be deleted from a stale tab", async ({ page }) => {
  let current = account;
  const calls = await mockApi(page, { "/api/me": (route: Route) => json(route, current) });
  await page.goto("/");
  await page.getByRole("button", { name: "Delete my data" }).click();
  current = { ...account, login: "different-user" };
  await page.getByRole("button", { name: "Permanently delete my data" }).click();
  await expect(page.getByRole("button", { name: "Delete my data" })).toHaveCount(0);
  expect(calls.some((r) => r.method() === "DELETE")).toBe(false);
});

test("public contribution and similar events contain no search text or free-form URLs", async ({ page }) => {
  const calls = await mockApi(page, { "/api/repositories/1/contributing": { sections: [], readme_status: "missing" } });
  await page.goto("/#search?q=unknown");
  await page.getByRole("button", { name: "How to contribute to org1/repo-1" }).click();
  const dialog = page.getByRole("dialog");
  for (const name of ["Good first issues", "Help wanted"]) {
    // Suppress external navigation but keep actual click handlers.
    const link = dialog.getByRole("link", { name });
    await link.evaluate((el) => el.addEventListener("click", (e) => e.preventDefault()));
    await link.click();
  }
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Find repositories similar to org1/repo-1" }).click();
  await expect
    .poll(() => events(calls))
    .toEqual(
      expect.arrayContaining([
        { event: "similar" },
        { event: "contribution_open", repository_id: 1 },
        { event: "good_first_issue", repository_id: 1 },
        { event: "help_wanted", repository_id: 1 },
      ]),
    );
  expect(JSON.stringify(events(calls))).not.toMatch(/unknown|github.com|org1/);
});
