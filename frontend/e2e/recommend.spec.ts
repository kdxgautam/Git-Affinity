import { expect, test, type Page } from "@playwright/test";
import { explained, json, mockApi, recs } from "./helpers";

const signedIn = {
  authenticated: true,
  login: "octocat",
  avatar_url: null,
  preferences: { interests: "databases", languages: ["Rust"], topics: ["cli"] },
};

async function openForYou(page: Page) {
  await page.goto("/#recommend");
  await expect(page.getByText("2 recommendations for @octocat")).toBeVisible();
}

test("signed-out For You prompts for GitHub and leaves public discovery available", async ({ page }) => {
  const calls = await mockApi(page);
  await page.goto("/#recommend");
  await expect(page.getByRole("heading", { name: "Find projects that fit you" })).toBeVisible();
  await expect(page.locator("#panel-recommend").getByRole("link", { name: "Sign in with GitHub" })).toHaveAttribute(
    "href",
    "/auth/github/login",
  );
  await expect(page.getByLabel("GitHub username")).toHaveCount(0);
  await page.getByRole("tab", { name: "Home" }).click();
  await expect(page.locator("section.popular article.card")).toHaveCount(2);
  await page.locator("section.popular article.card").first().getByRole("button", { name: /Find repositories similar/ }).click();
  await page.getByLabel("Repository", { exact: true }).fill("livekit/agents");
  await page.getByRole("button", { name: "Find similar" }).click();
  await expect(page.getByText("Similar to org1/repo-1")).toBeVisible();
  expect(calls.some((r) => new URL(r.url()).pathname.startsWith("/api/recommendations"))).toBe(false);
});

test("signed-in For You loads automatically and refreshes the same cached profile", async ({ page }) => {
  const calls = await mockApi(page, { "/api/me": signedIn });
  await openForYou(page);
  const card = page.locator("#panel-recommend main article.card").first();
  await expect(card.getByText("because you starred tokio-rs/tokio")).toBeVisible();
  await expect(card.getByText("because you own me/my-db")).toBeVisible();
  await expect(card.locator(".topic.shared")).toHaveText(/databases/);
  await expect(card.locator(".lang.match")).toContainText("matches your languages");
  const requests = () => calls.filter((r) => new URL(r.url()).pathname === "/api/recommendations");
  expect(requests()).toHaveLength(1);
  expect(new URL(requests()[0].url()).searchParams.has("user")).toBe(false);
  await page.getByRole("button", { name: "Refresh recommendations" }).click();
  await expect.poll(() => requests().length).toBe(2);
  expect(requests()[1].url()).toBe(requests()[0].url());
});

test("cold start describes explicit interests without implying activity matches", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": recs({
      mode: "cold_start",
      profile: { ...recs().profile, starred: 0, owned: 0, catalog_matched: 0 },
      results: [
        {
          ...explained(1),
          explanation: {
            text: "Matches your chosen topics cli.",
            similar_to: [],
            shared_topics: ["cli"],
            language_match: true,
          },
        },
      ],
    }),
  });
  await page.goto("/#recommend");
  await expect(page.locator("#panel-recommend").getByText("These matches use your interests.")).toBeVisible();
  await expect(page.locator("#panel-recommend .explain")).toHaveText("Matches your chosen topics cli.");
  await expect(page.locator("#panel-recommend .chips")).toHaveCount(0);
  await expect(page.locator("#panel-recommend .summary")).not.toContainText("based on 0");
});

test("rate-limit error has a retry", async ({ page }) => {
  let status = 429;
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": (route: Parameters<typeof json>[0]) =>
      status === 429 ? json(route, {}, 429) : json(route, recs()),
  });
  await page.goto("/#recommend");
  await expect(page.getByRole("alert")).toContainText("please wait a minute");
  status = 200;
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByText("2 recommendations for @octocat")).toBeVisible();
});

test("empty state and partial profile notice", async ({ page }) => {
  let body = recs({ results: [], mode: "empty" });
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": (route: Parameters<typeof json>[0]) => json(route, body),
  });
  await page.goto("/#recommend");
  await expect(page.getByText("No recommendations found. Try describing your interests")).toBeVisible();
  body = recs({ profile: { ...recs().profile, complete: false, notes: ["Only the first 100 stars were used."] } });
  await page.getByRole("button", { name: "Refresh recommendations" }).click();
  await expect(page.locator("#panel-recommend").getByText("Partial profile")).toBeVisible();
  await expect(page.locator("#panel-recommend").getByText("Only the first 100 stars were used.")).toBeVisible();
});

test("enrichment polls only the signed-in user's job and refreshes when done", async ({ page }) => {
  await page.clock.install();
  let recCalls = 0;
  let statusCalls = 0;
  const calls = await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": (route: Parameters<typeof json>[0]) =>
      json(
        route,
        ++recCalls === 1
          ? recs({ mode: "metadata", status: { state: "enriching", total: 4, done: 1 }, results: [explained(1)] })
          : recs({ results: [explained(1), explained(2), explained(3)] }),
      ),
    "/api/recommendations/status": (route: Parameters<typeof json>[0]) =>
      json(
        route,
        ++statusCalls === 1
          ? { login: "octocat", state: "running", total: 4, done: 2, failed: 0 }
          : { login: "octocat", state: "done", total: 4, done: 4, failed: 0 },
      ),
  });
  await page.goto("/#recommend");
  await expect(page.getByText("Analysing your repositories: 1/4")).toBeVisible();
  await page.clock.runFor(2000);
  await expect(page.getByText("Analysing your repositories: 2/4")).toBeVisible();
  await page.clock.runFor(2000);
  await expect(page.locator("#panel-recommend").getByText("Updated with your latest matches")).toBeVisible();
  expect(recCalls).toBe(2);
  expect(calls.some((r) => r.url().includes("enrich=false"))).toBe(true);
  expect(statusCalls).toBe(2);
  expect(
    calls
      .filter((r) => new URL(r.url()).pathname === "/api/recommendations/status")
      .every((r) => !new URL(r.url()).searchParams.has("user")),
  ).toBe(true);
});

test("expired recommendation session returns to the sign-in prompt", async ({ page }) => {
  let calls = 0;
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": (route: Parameters<typeof json>[0]) =>
      ++calls === 1 ? json(route, recs()) : json(route, { detail: "Sign in with GitHub first." }, 401),
  });
  await page.goto("/#recommend");
  await expect(page.getByText("2 recommendations for @octocat")).toBeVisible();
  await page.getByRole("button", { name: "Refresh recommendations" }).click();
  await expect(page.locator("#panel-recommend").getByText("Your session has expired. Please sign in again.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Find projects that fit you" })).toBeVisible();
  await expect(page.locator("#panel-recommend main article.card")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Sign out" })).toHaveCount(0);
  expect(calls).toBe(2);
});

test("For You language changes request new recommendations", async ({ page }) => {
  const calls = await mockApi(page, { "/api/me": signedIn });
  await openForYou(page);
  await page.locator("#panel-recommend").getByLabel("Language filter").selectOption("Rust");
  await expect.poll(() => calls.some((r) => r.url().includes("/api/recommendations?language=Rust"))).toBe(true);
});

for (const expired of [true, false]) {
  test(
    expired ? "background refresh handles expiry" : "partial enrichment reports missing repositories",
    async ({ page }) => {
      await page.clock.install();
      let n = 0;
      await mockApi(page, {
        "/api/me": signedIn,
        "/api/recommendations": (route: Parameters<typeof json>[0]) =>
          ++n === 1
            ? json(route, recs({ status: { state: "enriching", total: 2, done: 0 } }))
            : json(route, recs(), expired ? 401 : 200),
        "/api/recommendations/status": { state: "done", done: 1, failed: 1, total: 2, login: "octocat" },
      });
      await openForYou(page);
      await expect(page.getByText("Analysing your repositories")).toBeVisible();
      await page.clock.runFor(2000);
      await expect(
        page
          .locator("#panel-recommend")
          .getByText(expired ? "Your session has expired" : "Some repositories could not be analysed"),
      ).toBeVisible();
      await expect(page.locator("#panel-recommend article.card")).toHaveCount(expired ? 0 : 2);
    },
  );
}
