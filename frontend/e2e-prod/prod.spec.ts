import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

/**
 * Real-backend checks against production. No route mocking.
 * One shared page in serial mode keeps API volume low (the API allows 30 req/min per client).
 */
test.describe.configure({ mode: "serial" });

let context: BrowserContext;
let page: Page;
let errors: string[] = [];
const apiCalls: string[] = [];
const timings: Record<string, number> = {};
/** Console errors whose URL/text matches one of these are expected for a given step. */
let allowedErrors: RegExp[] = [];

const SHOTS = "test-results/prod-shots";
const searchPanel = () => page.locator("#panel-search");
const recPanel = () => page.locator("#panel-recommend");
const recCards = () => recPanel().locator("main > .grid > article.card");
const similarSection = () => recPanel().locator("section.section[aria-labelledby='similar-title']");

async function newPage(browser: Browser) {
  context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  page = await context.newPage();
  page.on("console", (msg) => {
    if (msg.type() !== "error") return;
    const text = `${msg.text()} @ ${msg.location().url}`;
    if (/favicon/i.test(text)) return;
    if (allowedErrors.some((r) => r.test(text))) return;
    errors.push(text);
  });
  page.on("pageerror", (err) => errors.push(`pageerror: ${err.message}`));
  page.on("request", (req) => {
    if (new URL(req.url()).pathname.startsWith("/api/")) apiCalls.push(`${new Date().toISOString()} ${req.method()} ${req.url()}`);
  });
}

async function timed<T>(name: string, fn: () => Promise<T>): Promise<T> {
  const t0 = Date.now();
  const out = await fn();
  timings[name] = Date.now() - t0;
  console.log(`[timing] ${name}: ${timings[name]} ms`);
  return out;
}

async function noNesting() {
  await expect(page.locator("a button, button a, a a, button button")).toHaveCount(0);
}

function expectNoConsoleErrors() {
  expect(errors, `console errors:\n${errors.join("\n")}`).toEqual([]);
}

test.beforeAll(async ({ browser }) => {
  await newPage(browser);
});

test.beforeEach(() => {
  errors = [];
  allowedErrors = [];
});

test.afterEach(async ({}, info) => {
  if (info.status !== info.expectedStatus) {
    const path = `${SHOTS}/${info.title.replace(/\W+/g, "_")}.png`;
    await page.screenshot({ path }).catch(() => null);
    console.log(`[failure] screenshot: ${path}\n[failure] console errors: ${JSON.stringify(errors)}`);
  }
});

test.afterAll(async () => {
  console.log(`[api] ${apiCalls.length} API calls:\n${apiCalls.join("\n")}`);
  console.log(`[timings] ${JSON.stringify(timings)}`);
  await context.close();
});

test("search: one default experience, results, no console errors, no nesting", async () => {
  await timed("initial load", async () => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Find open-source projects/ })).toBeVisible();
  });
  await expect(page.getByRole("group", { name: "Search mode" })).toHaveCount(0);
  await page.getByLabel("Search repositories").fill("voice AI agent framework");
  await timed("search", async () => {
    await searchPanel().locator("form[role=search] button[type=submit]").click();
    await expect(searchPanel().locator(".summary")).toContainText(/results/, { timeout: 30_000 });
  });
  const cards = searchPanel().locator(".grid article.card");
  expect(await cards.count()).toBeGreaterThanOrEqual(5);
  console.log(`[search] summary: ${await searchPanel().locator(".summary").innerText()}`);
  await noNesting();
  expectNoConsoleErrors();
});

test("language filter re-runs search", async () => {
  await page.waitForTimeout(1500);
  await timed("filtered search", async () => {
    await Promise.all([
      page.waitForResponse((r) => r.url().includes("/api/search") && new URL(r.url()).searchParams.get("language") === "Python"),
      searchPanel().getByLabel("Language filter").selectOption("Python"),
    ]);
    await expect(searchPanel().locator(".summary")).toContainText(/results/, { timeout: 30_000 });
  });
  expect(await searchPanel().locator(".grid article.card").count()).toBeGreaterThan(0);
  console.log(`[filtered] summary: ${await searchPanel().locator(".summary").innerText()}`);
  await noNesting();
  expectNoConsoleErrors();
});

test("similar: Similar on first card opens Recommendations with results", async () => {
  await page.waitForTimeout(1500);
  const first = searchPanel().locator(".grid article.card").first();
  const name = (await first.locator(".repo-name").innerText()).trim();
  await timed("similar (from card)", async () => {
    await first.getByRole("button", { name: /Find repositories similar to/ }).click();
    await expect(page.getByRole("tab", { name: "Recommendations" })).toHaveAttribute("aria-selected", "true");
    await expect(similarSection().locator(".summary")).toContainText(`Similar to ${name}`, { timeout: 30_000 });
  });
  expect(await similarSection().locator(".grid article.card").count()).toBeGreaterThan(0);
  console.log(`[similar] ${await similarSection().locator(".summary").innerText()}`);
  await noNesting();
  expectNoConsoleErrors();
});

test("popular section renders", async () => {
  const popular = recPanel().locator("details.popular");
  await expect(popular.getByRole("heading", { name: "Popular in the catalogue" })).toBeVisible();
  await expect(popular.locator(".grid article.card").first()).toBeVisible({ timeout: 30_000 });
  console.log(`[popular] ${await popular.locator(".grid article.card").count()} cards`);
  expectNoConsoleErrors();
});

test("recommendations: torvalds (cached) with explanation chips within 20 s", async () => {
  await page.waitForTimeout(1500);
  await page.getByLabel("GitHub username").fill("torvalds");
  await timed("recommendations torvalds", async () => {
    await page.getByRole("button", { name: "Recommend", exact: true }).click();
    await expect(recCards().first()).toBeVisible({ timeout: 20_000 });
    await expect(recCards().locator(".chip").first()).toBeVisible({ timeout: 20_000 });
  });
  console.log(`[torvalds] ${await recPanel().locator("main > .summary").innerText()}; chips=${await recCards().locator(".chip").count()}`);
  await noNesting();
  expectNoConsoleErrors();
});

test("recommendations: gaearon (cached)", async () => {
  await page.waitForTimeout(1500);
  await page.getByLabel("GitHub username").fill("gaearon");
  await timed("recommendations gaearon", async () => {
    await page.getByRole("button", { name: "Recommend", exact: true }).click();
    await expect(recPanel().locator("main > .summary")).toContainText("for @gaearon", { timeout: 60_000 });
    await expect(recCards().first()).toBeVisible();
  });
  const progress = recPanel().locator(".notice.progress");
  if (await progress.isVisible()) {
    console.log(`[gaearon] progress indicator shown: ${await progress.innerText()}`);
    // Polling hits /api/recommendations/status every 2 s; cap the wait so we stay under the rate limit.
    const t0 = Date.now();
    await progress.waitFor({ state: "hidden", timeout: 40_000 }).catch(() => null);
    console.log(`[gaearon] progress ${(await progress.isVisible()) ? "still visible" : "finished"} after ${Date.now() - t0} ms`);
  } else {
    console.log("[gaearon] no progress indicator");
  }
  console.log(`[gaearon] ${await recPanel().locator("main > .summary").innerText()}`);
  expect(await recCards().count()).toBeGreaterThan(0);
  expectNoConsoleErrors();
});

test("cold start: interests + Go", async () => {
  await page.waitForTimeout(1500);
  await page.getByLabel("GitHub username").fill("");
  const toggle = page.getByRole("button", { name: /Or describe your interests/ });
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  await page.getByLabel("Interests", { exact: true }).fill("kubernetes observability");
  await page.getByLabel("Languages", { exact: true }).fill("Go");
  await timed("cold start", async () => {
    await page.getByRole("button", { name: "Recommend", exact: true }).click();
    await expect(recPanel().locator("main > .summary")).toContainText("for your interests", { timeout: 30_000 });
    await expect(recCards().first()).toBeVisible();
  });
  console.log(`[cold start] ${await recPanel().locator("main > .summary").innerText()}`);
  await noNesting();
  expectNoConsoleErrors();
});

test("sign-in link points to /auth/github/login", async () => {
  const link = page.getByRole("link", { name: "Sign in with GitHub" });
  await expect(link).toBeVisible();
  await expect(link).toHaveAttribute("href", "/auth/github/login");
});

test("unknown user shows not-found message", async () => {
  await page.waitForTimeout(1500);
  // The 404 response itself is logged by Chromium as a resource error; that one is expected.
  allowedErrors = [/status of 404/];
  const toggle = page.getByRole("button", { name: /Or describe your interests/ });
  if ((await toggle.getAttribute("aria-expanded")) === "true") {
    await page.getByLabel("Interests", { exact: true }).fill("");
    await page.getByLabel("Languages", { exact: true }).fill("");
  }
  await page.getByLabel("GitHub username").fill("this-user-should-not-exist-9f8e7d");
  await timed("unknown user", async () => {
    await page.getByRole("button", { name: "Recommend", exact: true }).click();
    await expect(recPanel().getByRole("alert")).toContainText(/not found/i, { timeout: 30_000 });
  });
  console.log(`[unknown] ${await recPanel().getByRole("alert").innerText()}`);
  expectNoConsoleErrors();
});

test("mobile 375x812: no horizontal overflow on both tabs", async () => {
  await page.setViewportSize({ width: 375, height: 812 });
  const overflow = () =>
    page.evaluate(() => ({ scroll: document.documentElement.scrollWidth, client: document.documentElement.clientWidth }));
  for (const tab of ["Recommendations", "Search"]) {
    await page.getByRole("tab", { name: tab }).click();
    await page.waitForTimeout(500);
    const o = await overflow();
    console.log(`[mobile] ${tab}: scrollWidth=${o.scroll} clientWidth=${o.client}`);
    await page.screenshot({ path: `${SHOTS}/mobile-${tab}.png` });
    expect(o.scroll, `${tab} overflows horizontally`).toBeLessThanOrEqual(o.client);
  }
  expectNoConsoleErrors();
});
