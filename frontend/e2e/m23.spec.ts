import { expect, test } from "@playwright/test";
import { explained, json, mockApi, recs } from "./helpers";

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
    project_technologies: [
      {
        value: "Python",
        basis: "owned_project_metadata",
        basis_label: "Public repo metadata (not proficiency)",
        source_count: 2,
        evidence_ids: ["owned:1"],
        evidence_urls: ["https://github.com/octocat/voxraft"],
      },
    ],
    technical_domains: [
      {
        value: "voice-ai",
        basis: "owned_project_metadata",
        basis_label: "Public repo metadata (not proficiency)",
        source_count: 2,
        evidence_ids: ["owned:1"],
        evidence_urls: ["https://github.com/octocat/voxraft"],
      },
    ],
    current_interests: [
      {
        value: "langgraph",
        basis: "user_declared_interest",
        basis_label: "You declared",
        source_count: 1,
        evidence_ids: ["preference:user"],
        evidence_urls: [],
      },
    ],
    emerging_interests: [],
    contribution_experience: [],
    learning_goals: [
      {
        value: "GraphRAG",
        basis: "user_declared_goal",
        basis_label: "Learning goal (you declared)",
        source_count: 1,
        evidence_ids: ["preference:learning_goals"],
        evidence_urls: [],
      },
    ],
    declared_skills: [],
    dismissed_topics: ["career"],
    unknown_fields: ["demonstrated_technologies", "contribution_experience"],
    notes: [
      "Demonstrated languages remain unverified until public merged pull requests changing source files are recorded. Owned repos and stars never prove proficiency.",
    ],
  },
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

const policyUnknown = {
  policy_version: "m22-contribution-policy-v2.1",
  status: "unknown",
  has_contributing_heading: false,
  external_merged_prs_90d: null,
  distinct_external_authors_90d: null,
  maintainer_last_active_at: null,
  verified_at: null,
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
      subtitle: "Matched to your cached public repositories and declared preferences.",
      results: [{ ...explained(1), contribution_policy: policyOpen }],
    },
    {
      id: "interests",
      title: "Based on your interests",
      subtitle: "Using your declared interests and topics.",
      results: [{ ...explained(2), contribution_policy: policyUnknown }],
    },
    {
      id: "learning",
      title: "Learn something new",
      subtitle: "Aligned with your declared goals: GraphRAG.",
      results: [{ ...explained(3), contribution_policy: policyOpen }],
    },
    {
      id: "contributing",
      title: "Contribution opportunities",
      subtitle: "Filtered to repositories with policy v2.1 status 'open'.",
      results: [{ ...explained(4), contribution_policy: policyOpen }],
    },
    {
      id: "emerging",
      title: "Emerging projects",
      subtitle: "Active smaller repositories (30–99 stars) matching your profile.",
      results: [{ ...explained(5), stars: 64, contribution_policy: policyUnknown }],
    },
  ],
});

test("developer profile UI renders grounded sections, edits goals, and undoes feedback", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  let savedPrefs: Record<string, unknown> = {
    interests: "voice agents",
    languages: ["Python"],
    topics: ["ai"],
    added_interests: [],
    learning_goals: ["GraphRAG"],
    declared_skills: [],
    dismissed_topics: ["career"],
  };
  let fbItems = [
    {
      repository_id: 99,
      full_name: "org/saved-lib",
      language: "Python",
      stars: 420,
      action: "interested",
      updated_at: new Date().toISOString(),
    },
  ];
  await mockApi(page, {
    "/api/me": { authenticated: true, login: "octocat", avatar_url: null, preferences: savedPrefs },
    "/api/me/profile": profilePayload,
    "/api/me/preferences": async (route: Parameters<typeof json>[0], req: Parameters<typeof json>[0]["request"]) => {
      savedPrefs = JSON.parse(req.postData() ?? "{}");
      return json(route, { ...savedPrefs, corrections_version: 2 });
    },
    "/api/me/feedback": (route: Parameters<typeof json>[0]) => json(route, { items: fbItems }),
    "/api/recommendations": sectionedRecs,
    "/api/recommendations/feedback/99": (route: Parameters<typeof json>[0]) => {
      fbItems = [];
      return route.fulfill({ status: 204 });
    },
  });

  await page.goto("/#recommend");
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Based on your interests" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Learn something new" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Contribution opportunities" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Emerging projects" })).toBeVisible();
  await expect(page.getByText("Policy: unstated")).toHaveCount(0);
  await expect(page.getByText("Welcomes contributors · 8 outside PRs (90d)").first()).toBeVisible();

  await page.getByRole("button", { name: "View & edit profile" }).click();
  await expect(page.getByText("Demonstrated technologies")).toBeVisible();
  await expect(page.getByText("Unverified — requires public merged pull requests")).toBeVisible();
  await expect(page.getByText("Your saved feedback")).toBeVisible();
  await page.getByLabel("Add learning goal").fill("MCP");
  await page.getByRole("button", { name: "Add goal" }).click();
  await expect.poll(() => (savedPrefs.learning_goals as string[] | undefined)?.includes("MCP")).toBe(true);
  await page.getByRole("button", { name: "Undo Interested for org/saved-lib" }).click();
  await expect(page.getByText("Undid feedback for org/saved-lib.")).toBeVisible();
  expect(errors).toEqual([]);
});

test("M23 For You layout stays responsive without horizontal overflow on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await mockApi(page, {
    "/api/me": { authenticated: true, login: "octocat", avatar_url: null, preferences: null },
    "/api/me/profile": profilePayload,
    "/api/recommendations": sectionedRecs,
  });
  await page.goto("/#recommend");
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();
  await page.getByRole("button", { name: "View & edit profile" }).click();
  await expect(page.getByRole("heading", { name: "Learning goals" })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(2);
});

test("all M23 flags off preserves legacy For You UI", async ({ page }) => {
  const calls = await mockApi(page, {
    "/api/me": {
      authenticated: true,
      login: "octocat",
      avatar_url: null,
      preferences: { interests: "databases", languages: ["Rust"], topics: ["cli"] },
    },
    "/api/me/profile": {
      login: "octocat",
      mode_flag: "off",
      enabled: false,
      profile: null,
      enrichment: null,
    },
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

  await page.goto("/#recommend");
  await expect(page.getByText("2 recommendations for @octocat")).toBeVisible();
  await expect(page.getByRole("button", { name: "View & edit profile" })).toHaveCount(0);
  await expect(page.getByText(/Welcomes contributors/)).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Recommended for you" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Contribution opportunities" })).toHaveCount(0);
  await page.getByText("Edit interests", { exact: true }).click();
  await expect(page.getByLabel("Your interests", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Your languages (comma-separated)")).toBeVisible();
  await expect(page.getByLabel("Your topics (comma-separated)")).toBeVisible();
  await expect(page.getByLabel("Learning goals (comma-separated)")).toHaveCount(0);
  await expect(page.getByLabel("Dismissed topics (comma-separated)")).toHaveCount(0);
  expect(calls.some((r) => new URL(r.url()).pathname === "/api/me/feedback")).toBe(false);
});

test("inline Undo restores a hidden recommendation from the status banner", async ({ page }) => {
  const deletedUrls: string[] = [];
  await mockApi(page, {
    "/api/me": { authenticated: true, login: "octocat", avatar_url: null, preferences: null },
    "/api/me/profile": profilePayload,
    "/api/me/feedback": { items: [] },
    "/api/recommendations": sectionedRecs,
    "/api/recommendations/feedback": (route: Parameters<typeof json>[0]) =>
      json(route, { status: "ok" }),
    "/api/recommendations/feedback/1": (
      route: Parameters<typeof json>[0],
      req: Parameters<typeof json>[0]["request"],
    ) => {
      if (req.method() === "DELETE") deletedUrls.push(req.url());
      return route.fulfill({ status: 204 });
    },
  });

  await page.goto("/#recommend");
  const firstCard = page.locator("#rec-sec-recommended article").first();
  const repoName = (await firstCard.locator("h3, h4, a").first().innerText()).trim();
  await firstCard.getByRole("button", { name: /^Hide/ }).click();

  const statusBanner = page.locator('.feedback-status[role="status"]');
  await expect(statusBanner).toContainText(`${repoName} removed from For You.`);
  const undoBtn = statusBanner.getByRole("button", { name: "Undo" });
  await expect(undoBtn).toBeVisible();
  await expect(page.locator("#rec-sec-recommended article")).toHaveCount(0);

  await undoBtn.click();
  await expect.poll(() => deletedUrls.length).toBe(1);
  await expect(page.locator("#rec-sec-recommended article")).toHaveCount(1);
  await expect(statusBanner).toContainText(`Undid feedback for ${repoName}.`);
  await expect(statusBanner.getByRole("button", { name: "Undo" })).toHaveCount(0);
});
