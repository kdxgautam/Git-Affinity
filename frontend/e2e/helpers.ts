import type { Page, Request, Route } from "@playwright/test";

export const repo = (id: number, extra: Record<string, unknown> = {}) => ({
  id,
  full_name: `org${id}/repo-${id}`,
  url: `https://github.com/org${id}/repo-${id}`,
  description: `Description of repository ${id}`,
  language: "Rust",
  license: "MIT",
  stars: 1200 + id,
  forks: 40,
  open_issues: 7,
  topics: ["cli", "databases", "rust"],
  pushed_at: new Date().toISOString(),
  score: 0.8,
  ...extra,
});

export const explained = (id: number) =>
  repo(id, {
    explanation: {
      text: `Recommended because it is similar to repositories you starred.`,
      similar_to: [
        { full_name: "tokio-rs/tokio", relation: "starred", similarity: 0.82 },
        { full_name: "me/my-db", relation: "owned", similarity: 0.77 },
      ],
      shared_topics: ["databases"],
      language_match: true,
    },
  });

export const recs = (extra: Record<string, unknown> = {}) => ({
  user: "octocat",
  mode: "profile",
  strategy: "weighted_recency",
  profile: { starred: 10, owned: 3, catalog_matched: 5, external_embedded: 2, external_reused: 0, external_skipped: 0, complete: true, cached: false, notes: [] },
  status: { state: "ready", total: 0, done: 0 },
  results: [explained(1), explained(2)],
  latency_ms: 42,
  ...extra,
});

export const anonymous = { authenticated: false, login: null, avatar_url: null, preferences: null };

type Handler = (route: Route, req: Request) => unknown;
const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

/** Mock every /api/* and /auth/* call. `overrides` maps a pathname to a JSON body or a handler. */
export async function mockApi(page: Page, overrides: Record<string, unknown> = {}) {
  const calls: Request[] = [];
  const defaults: Record<string, unknown> = {
    "/api/me": anonymous,
    "/api/me/bookmarks": { items: [], count: 0, limit: 20 },
    "/api/me/profile": { login: "octocat", mode_flag: "off", enabled: false, profile: null, enrichment: null },
    "/api/me/feedback": { items: [] },
    "/api/events": (route: Route) => route.fulfill({ status: 204 }),
    "/api/stats": { repositories: 1000, organizations: 50, semantic_indexed: 900, keyword_indexed: 1000 },
    "/api/search": (route: Route, req: Request) => {
      const q = new URL(req.url()).searchParams.get("q");
      return json(route, { query: q, mode: "semantic", status: "ok", exact_match: null, results: [repo(1), repo(2), repo(3)], latency_ms: 12 });
    },
    "/api/popular": { results: [repo(50), repo(51)] },
    "/api/similar": { source: { full_name: "org1/repo-1", in_catalog: true, description: null }, results: [explained(9)], note: null, latency_ms: 5 },
    "/api/recommendations": recs(),
    "/auth/logout": { ok: true },
  };
  const table = { ...defaults, ...overrides };
  await page.route(/\/(api|auth)\//, async (route, req) => {
    calls.push(req);
    const h = table[new URL(req.url()).pathname];
    if (h === undefined) return json(route, { detail: "unmocked" }, 500);
    return typeof h === "function" ? (h as Handler)(route, req) : json(route, h);
  });
  return calls;
}

export { json };
