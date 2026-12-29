import { expect, test } from "@playwright/test";
import { mockApi } from "./helpers";

for (const vp of [{ width: 1280, height: 800 }, { width: 375, height: 812 }]) {
  test(`brand logo, favicon and social metadata at ${vp.width}px`, async ({ page }) => {
    await page.setViewportSize(vp);
    await mockApi(page);
    await page.goto("/");
    const logo = page.getByRole("img", { name: "GitAffinity" }).first();
    await expect(logo).toBeVisible();
    const loaded = await logo.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0);
    expect(loaded).toBe(true);
    const box = await logo.boundingBox();
    expect(box && box.height).toBeGreaterThanOrEqual(24);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(vp.width);
    await expect(page.locator('link[rel="icon"][type="image/svg+xml"]')).toHaveAttribute("href", "/favicon.svg");
    await expect(page.locator('meta[property="og:image"]')).toHaveAttribute("content", /\/brand\/og-image\.png(\?v=\d+)?$/);
    for (const url of ["/favicon.svg", "/favicon.ico", "/apple-touch-icon.png", "/brand/og-image.png", "/site.webmanifest"]) {
      const r = await page.request.get(url);
      expect(r.status(), url).toBe(200);
    }
    await page.getByLabel("Search repositories").fill("rust database");
    await page.keyboard.press("Enter");
    await expect(page.locator("article.card").first()).toBeVisible();
    await page.screenshot({ path: `../reports/brand-check/site-${vp.width}.png` });
  });
}
