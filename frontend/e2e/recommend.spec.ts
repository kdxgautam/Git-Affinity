import { expect, test, type Page } from "@playwright/test";
import { explained, json, mockApi, recs } from "./helpers";

async function lookup(page: Page, user = "octocat") {
  await page.goto("/#recommend");
  await page.getByLabel("GitHub username").fill(user);
  await page.getByRole("button", { name: "Recommend", exact: true }).click();
}

test("anonymous lookup renders explanation chips", async ({ page }) => {
  const calls = await mockApi(page);
  await lookup(page);
  await expect(page.getByText("2 recommendations for @octocat")).toBeVisible();
  const card = page.locator("article.card").first();
  await expect(card.getByText("because you starred tokio-rs/tokio")).toBeVisible();
  await expect(card.getByText("because you own me/my-db")).toBeVisible();
  await expect(card.locator(".topic.shared")).toHaveText(/databases/);
  await expect(card.locator(".lang.match")).toContainText("matches your languages");
  await expect(card.getByText("Recommended because it is similar")).toBeVisible();
  const req = calls.find((r) => r.url().includes("/api/recommendations"))!;
  expect(new URL(req.url()).searchParams.get("user")).toBe("octocat");
});

test("404 and 429 errors", async ({ page }) => {
  let status = 404;
  await mockApi(page, { "/api/recommendations": (route: Parameters<typeof json>[0]) => json(route, {}, status) });
  await lookup(page, "nobody");
  await expect(page.getByRole("alert")).toHaveText(/GitHub user \(or repository\) not found\./);
  status = 429;
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByRole("alert")).toContainText("please wait a minute");
});

test("empty state and partial notice", async ({ page }) => {
  let body = recs({ results: [], mode: "empty" });
  await mockApi(page, { "/api/recommendations": (route: Parameters<typeof json>[0]) => json(route, body) });
  await lookup(page);
  await expect(page.getByText("No recommendations found. Try describing your interests")).toBeVisible();

  body = recs({ profile: { ...recs().profile, complete: false, notes: ["Only the first 100 stars were used."] } });
  await page.getByRole("button", { name: "Recommend", exact: true }).click();
  await expect(page.getByText("Partial profile")).toBeVisible();
  await expect(page.getByText("Only the first 100 stars were used.")).toBeVisible();
});

test("enriching: polls status, re-fetches when done and shows notice", async ({ page }) => {
  await page.clock.install();
  let recCalls = 0;
  let statusCalls = 0;
  await mockApi(page, {
    "/api/recommendations": (route: Parameters<typeof json>[0]) =>
      json(
        route,
        ++recCalls === 1
          ? recs({ mode: "metadata", status: { state: "enriching", total: 4, done: 1 }, results: [explained(1)] })
          : recs({ results: [explained(1), explained(2), explained(3)] }),
      ),
    "/api/recommendations/status": (route: Parameters<typeof json>[0]) =>
      json(route, ++statusCalls === 1
        ? { login: "octocat", state: "running", total: 4, done: 2, failed: 0 }
        : { login: "octocat", state: "done", total: 4, done: 4, failed: 0 }),
  });
  await lookup(page);
  await expect(page.getByText("Analysing your repositories: 1/4")).toBeVisible();
  await expect(page.getByText("Initial recommendations from your languages")).toBeVisible();
  await page.clock.runFor(2000);
  await expect(page.getByText("Analysing your repositories: 2/4")).toBeVisible();
  await page.clock.runFor(2000);
  await expect(page.getByText("Updated with your full profile")).toBeVisible();
  await expect(page.locator("main article.card").filter({ hasText: "because you" })).toHaveCount(3);
  await expect(page.getByText("Analysing your repositories")).toHaveCount(0);
  expect(recCalls).toBe(2);
  await page.clock.runFor(10_000);
  expect(statusCalls).toBe(2);
});

test("enriching failure keeps results with a notice", async ({ page }) => {
  await page.clock.install();
  await mockApi(page, {
    "/api/recommendations": recs({ status: { state: "enriching", total: 3, done: 0 } }),
    "/api/recommendations/status": { login: "octocat", state: "failed", total: 3, done: 1, failed: 2 },
  });
  await lookup(page);
  await page.clock.runFor(2000);
  await expect(page.getByText("couldn't finish analysing")).toBeVisible();
  await expect(page.getByText("2 recommendations for @octocat")).toBeVisible();
});

test("popular section renders, labelled as not personalised", async ({ page }) => {
  await mockApi(page);
  await page.goto("/#recommend");
  const popular = page.locator("details.popular");
  await expect(popular.getByRole("heading", { name: "Popular in the catalogue" })).toBeVisible();
  await expect(popular.getByText("Not personalised")).toBeVisible();
  await expect(popular.locator("article.card")).toHaveCount(2);
});
