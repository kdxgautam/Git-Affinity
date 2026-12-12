// Capture product screenshots from production. Run: node e2e-prod/screenshots.mjs
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

const BASE = "https://git-affinity-765180907510.asia-southeast1.run.app";
const OUT = resolve(import.meta.dirname, "../../docs/images");
mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch();
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
let apiCalls = 0;

async function open(viewport) {
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: 2 });
  const page = await ctx.newPage();
  page.on("request", (r) => new URL(r.url()).pathname.startsWith("/api/") && apiCalls++);
  page.on("console", (m) => m.type() === "error" && console.log(`[console error] ${m.text()}`));
  await page.goto(BASE + "/");
  await page.getByRole("heading", { name: /Find open-source projects/ }).waitFor();
  return { ctx, page };
}

async function search(page) {
  await page.getByLabel("Search repositories").fill("voice AI agent framework");
  await page.locator("#panel-search form[role=search] button[type=submit]").click();
  await page.locator("#panel-search .summary", { hasText: "results" }).waitFor({ timeout: 30_000 });
  await page.locator("#panel-search .grid article.card").nth(4).waitFor();
  await page.locator("#panel-search input[type=search]").blur();
  await page.mouse.move(0, 0);
  await pause(400);
}

// search.png
{
  const { ctx, page } = await open({ width: 1280, height: 800 });
  await search(page);
  // Show the summary line and the first results under the hero.
  await page.locator("#panel-search .hero h1").evaluate((el) => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 24));
  await pause(400);
  await page.screenshot({ path: `${OUT}/search.png` });
  await ctx.close();
}
await pause(2000);

// recommendations.png
{
  const { ctx, page } = await open({ width: 1280, height: 900 });
  await page.getByRole("tab", { name: "For You" }).click();
  await page.getByRole("heading", { name: "Find projects that fit you" }).waitFor();
  await page.mouse.move(0, 0);
  await page.evaluate(() => window.scrollTo(0, 0));
  await pause(500);
  await page.screenshot({ path: `${OUT}/recommendations.png` });

  // similar.png (same page, reuses session)
  await pause(1500);
  await page.getByRole("tab", { name: "Explore" }).click();
  const section = page.locator("#panel-explore section[aria-labelledby='similar-title']");
  await section.getByLabel("Repository").fill("livekit/agents");
  await section.getByRole("button", { name: "Find similar" }).click();
  await section.locator(".summary", { hasText: "Similar to livekit/agents" }).waitFor({ timeout: 30_000 });
  await section.locator(".grid article.card").first().waitFor();
  await section.getByLabel("Repository").blur();
  await page.mouse.move(0, 0);
  await pause(800); // smooth scroll settles
  await section.evaluate((el) => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 16));
  await pause(400);
  await page.screenshot({ path: `${OUT}/similar.png` });
  await section.getByRole("button", { name: /How to contribute/ }).first().click();
  const guide = page.getByRole("dialog");
  await guide.locator('section[aria-busy="false"]').waitFor();
  await page.mouse.move(0, 0);
  await page.screenshot({ path: `${OUT}/contributing.png` });
  await ctx.close();
}
await pause(2000);

// mobile.png
{
  const { ctx, page } = await open({ width: 390, height: 844 });
  await search(page);
  await page.locator("#panel-search .summary").evaluate((el) => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 12));
  await pause(400);
  await page.screenshot({ path: `${OUT}/mobile.png` });
  await ctx.close();
}

await browser.close();
console.log(`saved to ${OUT}; ${apiCalls} API calls`);
