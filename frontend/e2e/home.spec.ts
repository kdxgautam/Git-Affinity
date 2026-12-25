import { expect, test } from "@playwright/test";
import { explained, json, mockApi, recs } from "./helpers";

const signedIn = {
  authenticated: true,
  login: "octocat",
  avatar_url: null,
  preferences: { interests: "voice agents", languages: ["Python"], topics: ["ai"] },
};

const policyOpen = {
  policy_version: "m22-contribution-policy-v2.1",
  status: "open",
  has_contributing_heading: true,
  external_merged_prs_90d: 8,
  distinct_external_authors_90d: 5,
  maintainer_last_active_at: new Date().toISOString(),
  verified_at: new Date().toISOString(),
};

const sectionedRecs = recs({
  variant: "m23:elig:stars30:pol:v2.1:prof:deterministic:sec:profile_aware:fb:on:pop:off",
  feature_snapshot: "gemini-embedding-2:768:f1+v2.1",
  eligibility_policy: "stars30",
  contrib_policy_version: "v2.1",
  feedback_rerank_active: true,
  sections: [
    {
      id: "recommended",
      title: "Recommended for you",
      subtitle: "Matched to your cached public repositories.",
      results: [
        { ...explained(1), contribution_policy: policyOpen },
        { ...explained(2), contribution_policy: policyOpen },
      ],
    },
    {
      id: "interests",
      title: "Based on your interests",
      subtitle: "Using your declared interests.",
      results: [{ ...explained(3), contribution_policy: policyOpen }],
    },
    {
      id: "learning",
      title: "Learn something new",
      subtitle: "Aligned with your learning goals.",
      results: [{ ...explained(4), contribution_policy: policyOpen }],
    },
    {
      id: "contributing",
      title: "Contribution opportunities",
      subtitle: "Filtered to policy v2.1 status 'open'.",
      results: [{ ...explained(5), contribution_policy: policyOpen }],
    },
    {
      id: "emerging",
      title: "Emerging projects",
      subtitle: "Active smaller repositories (30–99 stars).",
      results: [{ ...explained(6), stars: 64, contribution_policy: policyOpen }],
    },
  ],
});

const profilePayload = {
  login: "octocat",
  mode_flag: "deterministic",
  enabled: true,
  profile: {
    schema_version: "developer-profile-v2",
    corrections_version: 1,
    source_mode: "deterministic",
    as_of: new Date().toISOString(),
    history_complete: true,
    demonstrated_technologies: [],
    project_technologies: [],
    technical_domains: [],
    current_interests: [],
    emerging_interests: [],
    contribution_experience: [],
    learning_goals: [],
    declared_skills: [],
    dismissed_topics: [],
    unknown_fields: [],
    notes: [],
  },
};

test("signed-in Home preview transitions to For You without duplicate fetch", async ({ page }) => {
  const calls = await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": sectionedRecs,
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();
  await expect(page.locator("#panel-home article.card")).toHaveCount(2);
  await expect(page.getByRole("navigation", { name: "Jump to For You section" }).getByRole("button")).toHaveCount(5);

  const recCalls = () => calls.filter((r) => new URL(r.url()).pathname === "/api/recommendations");
  expect(recCalls()).toHaveLength(1);

  await page.getByRole("button", { name: "Open full For You →" }).click();
  await expect(page).toHaveURL(/#recommend$/);
  await expect(page.locator("#panel-recommend").getByRole("heading", { name: "Contribution opportunities" })).toBeVisible();
  expect(recCalls()).toHaveLength(1);
});

test("section jump chip opens For You at the target section", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": sectionedRecs,
  });

  await page.goto("/");
  await page.getByRole("navigation", { name: "Jump to For You section" }).getByRole("button", {
    name: "Contribution opportunities",
  }).click();
  await expect(page).toHaveURL(/#recommend$/);
  await expect(page.locator("#rec-sec-contributing")).toBeInViewport();
});

test("signed-out Home shows GitHub sign-in CTA and language-filterable Popular", async ({ page }) => {
  const calls = await mockApi(page);
  await page.goto("/");

  await expect(page.getByRole("heading", { name: /Find open source/ })).toBeVisible();
  await expect(page.locator("#panel-home").getByRole("link", { name: "Sign in with GitHub" })).toHaveAttribute(
    "href",
    "/auth/github/login",
  );
  await expect(page.getByRole("heading", { name: "Popular in the catalogue" })).toBeVisible();
  await expect(page.getByText("Not personalised")).toBeVisible();
  await expect(page.locator("section.popular article.card")).toHaveCount(2);
  // Only one Language filter (Popular) is visible on Home preview.
  await expect(page.locator("#panel-home").getByLabel("Language filter")).toHaveCount(1);

  await page.locator("section.popular").getByLabel("Language filter").selectOption("Rust");
  await expect.poll(() => calls.some((r) => r.url().includes("/api/popular?limit=12&language=Rust"))).toBe(true);
});

test("signing out on Home clears personalized preview and shows signed-out CTA", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": sectionedRecs,
    "/auth/logout": (route: Parameters<typeof json>[0]) => json(route, { ok: true }),
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();

  await expect(page.locator("#panel-home").getByRole("link", { name: "Sign in with GitHub" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Popular in the catalogue" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toHaveCount(0);
});

test("defaults to light mode, toggles to dark mode, and persists across reload", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", "dark");

  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.setViewportSize({ width: 375, height: 812 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(2);

  await page.getByRole("button", { name: "Switch to light mode" }).click();
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", "dark");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(2);
});

test("inline Similar on Home and Back to Home work from both Home and For You", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": sectionedRecs,
  });

  await page.goto("/");
  await page.locator("#panel-home").getByRole("button", { name: "Find repositories similar to org1/repo-1" }).click();
  await expect(page).toHaveURL(/#similar\?repo=org1%2Frepo-1$/);
  await expect(page.getByText("Similar to org1/repo-1")).toBeVisible();

  await page.getByRole("button", { name: "← Back to Home" }).click();
  await expect(page).toHaveURL(/#home$/);
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();

  await page.getByRole("button", { name: "Open full For You →" }).click();
  await page.locator("#panel-recommend").getByRole("button", { name: "Find repositories similar to org2/repo-2" }).click();
  await expect(page).toHaveURL(/#similar\?repo=org2%2Frepo-2$/);
  await expect(page.getByText("Similar to org1/repo-1")).toBeVisible();
});

test("browser back and forward restore Home, search, similar, and For You", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": sectionedRecs,
  });

  await page.goto("/#home");
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();

  await page.getByLabel("Search repositories").fill("rust");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#search\?q=rust$/);
  await expect(page.getByText("3 results", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Find repositories similar to org1/repo-1" }).click();
  await expect(page).toHaveURL(/#similar\?repo=org1%2Frepo-1$/);
  await expect(page.getByText("Similar to org1/repo-1")).toBeVisible();

  await page.getByRole("tab", { name: "For You" }).click();
  await expect(page).toHaveURL(/#recommend$/);
  await expect(page.locator("#panel-recommend").getByRole("heading", { name: "Recommended for you" })).toBeVisible();

  await page.goBack();
  await expect(page).toHaveURL(/#similar\?repo=org1%2Frepo-1$/);
  await expect(page.getByText("Similar to org1/repo-1")).toBeVisible();

  await page.goBack();
  await expect(page).toHaveURL(/#search\?q=rust$/);
  await expect(page.getByText("3 results", { exact: true })).toBeVisible();

  await page.goBack();
  await expect(page).toHaveURL(/#home$/);
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();

  await page.goForward();
  await expect(page).toHaveURL(/#search\?q=rust$/);
  await expect(page.getByText("3 results", { exact: true })).toBeVisible();
});

test("legacy #explore and #search hashes route cleanly to Home", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await mockApi(page);

  await page.goto("/#explore");
  await expect(page.getByRole("heading", { name: "Popular in the catalogue" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Home" })).toHaveAttribute("aria-selected", "true");

  await page.goto("/#search");
  await expect(page.getByRole("heading", { name: "Popular in the catalogue" })).toBeVisible();
  await expect(page.getByLabel("Search repositories")).toBeFocused();
  expect(errors).toEqual([]);
});

test("hiding a repo in For You hides it in Home preview until undone", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": sectionedRecs,
    "/api/recommendations/feedback": (route: Parameters<typeof json>[0]) => json(route, { status: "ok" }),
    "/api/recommendations/feedback/1": (route: Parameters<typeof json>[0]) => route.fulfill({ status: 204 }),
  });

  await page.goto("/");
  await expect(page.locator("#panel-home article.card")).toHaveCount(2);

  await page.getByRole("button", { name: "Open full For You →" }).click();
  await page.locator("#rec-sec-recommended article").first().getByRole("button", { name: /^Hide/ }).click();

  await page.getByRole("tab", { name: "Home" }).click();
  await expect(page.locator("#panel-home article.card")).toHaveCount(1);
  await expect(page.locator("#panel-home").getByRole("link", { name: "org1/repo-1" })).toHaveCount(0);

  await page.getByRole("tab", { name: "For You" }).click();
  await page.locator('.feedback-status[role="status"]').getByRole("button", { name: "Undo" }).click();

  await page.getByRole("tab", { name: "Home" }).click();
  await expect(page.locator("#panel-home article.card")).toHaveCount(2);
});

test("all M23 flags off preserves legacy Home preview without section chips", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/profile": { login: "octocat", mode_flag: "off", enabled: false, profile: null, enrichment: null },
    "/api/recommendations": recs({
      variant: null,
      feature_snapshot: null,
      eligibility_policy: "off",
      contrib_policy_version: "m20",
      feedback_rerank_active: false,
      sections: null,
      results: [explained(1), explained(2)],
    }),
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Open full For You →" })).toBeVisible();
  await expect(page.locator("#panel-home article.card")).toHaveCount(2);
  await expect(page.getByRole("navigation", { name: "Jump to For You section" })).toHaveCount(0);
});

test("mobile 375x812 Home preview, search, and similar have no horizontal overflow", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": sectionedRecs,
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(2);

  await page.getByLabel("Search repositories").fill("rust");
  await page.keyboard.press("Enter");
  await expect(page.getByText("3 results", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(2);

  await page.getByRole("button", { name: "Find repositories similar to org1/repo-1" }).click();
  await expect(page.getByText("Similar to org1/repo-1")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(2);
});

test("in-page section nav in For You stays on For You and scrolls to section", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": sectionedRecs,
  });

  await page.goto("/#recommend");
  const nav = page.getByRole("navigation", { name: "Recommendation sections" });
  await nav.getByText("Contribution opportunities").click();
  await expect(page).toHaveURL(/#recommend$/);
  await expect(page.getByRole("tab", { name: "For You" })).toHaveAttribute("aria-selected", "true");
  await expect(page.locator("#rec-sec-contributing")).toBeInViewport();
});

test("signed-in Home and direct For You load skip /api/popular", async ({ page }) => {
  const calls = await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": sectionedRecs,
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();
  expect(calls.filter((r) => new URL(r.url()).pathname === "/api/popular")).toHaveLength(0);

  await page.goto("/#recommend");
  await expect(page.locator("#panel-recommend").getByRole("heading", { name: "Recommended for you" })).toBeVisible();
  expect(calls.filter((r) => new URL(r.url()).pathname === "/api/popular")).toHaveLength(0);
});

test("returning to Home resets filters from previous filtered search", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": sectionedRecs,
  });

  await page.goto("/#search?q=rust&language=Rust&stars_min=100");
  await expect(page.getByRole("button", { name: "Filters (2)" })).toBeVisible();
  await page.getByRole("button", { name: "← Back to Home" }).click();
  await expect(page).toHaveURL(/#home$/);
  await expect(page.locator("#panel-home").getByRole("button", { name: /^Filters/ })).toHaveCount(0);
});

test("browser Back from For You to search keeps loaded pagination without refetching", async ({ page }) => {
  let searchCalls = 0;
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": sectionedRecs,
    "/api/search": (route: Parameters<typeof json>[0]) => {
      searchCalls++;
      const next = new URL(route.request().url()).searchParams.has("cursor");
      return json(route, {
        query: "tools",
        mode: "semantic",
        exact_match: null,
        results: next ? [explained(2)] : [explained(1)],
        next_cursor: next ? null : "page2",
      });
    },
  });

  await page.goto("/#search?q=tools");
  await page.getByRole("button", { name: "Load more" }).click();
  await expect(page.locator("#panel-home article.card")).toHaveCount(2);
  expect(searchCalls).toBe(2);

  await page.getByRole("tab", { name: "For You" }).click();
  await expect(page).toHaveURL(/#recommend$/);
  await page.goBack();
  await expect(page).toHaveURL(/#search\?q=tools$/);
  await expect(page.locator("#panel-home article.card")).toHaveCount(2);
  expect(searchCalls).toBe(2);
});

test("signing out and back in resets recommendation language filter", async ({ page }) => {
  let authed = true;
  const calls = await mockApi(page, {
    "/api/me": (route: Parameters<typeof json>[0]) =>
      json(route, authed ? signedIn : { authenticated: false, login: null, avatar_url: null, preferences: null }),
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": sectionedRecs,
    "/auth/logout": (route: Parameters<typeof json>[0]) => {
      authed = false;
      return json(route, { ok: true });
    },
  });

  await page.goto("/#recommend");
  await page.locator("#panel-recommend").getByLabel("Language filter").selectOption("Rust");
  await expect.poll(() => calls.some((r) => r.url().includes("/api/recommendations?language=Rust"))).toBe(true);

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Find projects that fit you" })).toBeVisible();

  const beforeReLogin = calls.filter((r) => new URL(r.url()).pathname === "/api/recommendations").length;
  authed = true;
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await expect.poll(() => calls.filter((r) => new URL(r.url()).pathname === "/api/recommendations").length).toBeGreaterThan(beforeReLogin);
  const lastRecUrl = new URL(calls.filter((r) => new URL(r.url()).pathname === "/api/recommendations").at(-1)!.url());
  expect(lastRecUrl.searchParams.has("language")).toBe(false);
});

test("For You sections preview 3 cards and expand with Show all", async ({ page }) => {
  const many = recs({
    ...sectionedRecs,
    sections: [
      {
        id: "recommended",
        title: "Recommended for you",
        subtitle: "server copy",
        results: [1, 2, 3, 4, 5].map((n) => explained(n)),
      },
    ],
  });
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": many,
  });

  await page.goto("/#recommend");
  const section = page.locator("#rec-sec-recommended");
  await expect(section.locator("article.card")).toHaveCount(3);
  await expect(section.getByText("Matched to your GitHub activity and saved interests.")).toBeVisible();
  await section.getByRole("button", { name: "Show all 5" }).click();
  await expect(section.locator("article.card")).toHaveCount(5);
  await section.getByRole("button", { name: "Show fewer" }).click();
  await expect(section.locator("article.card")).toHaveCount(3);
});

test("expired session on Home shows expiry notice", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/recommendations": (route: Parameters<typeof json>[0]) =>
      json(route, { detail: "Sign in with GitHub first." }, 401),
  });

  await page.goto("/");
  await expect(page.locator("#panel-home").getByText("Your session has expired. Please sign in again.")).toBeVisible();
  await expect(page.locator("#panel-home").getByRole("link", { name: "Sign in with GitHub" })).toBeVisible();
});
