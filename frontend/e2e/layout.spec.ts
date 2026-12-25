import { expect, test, type Page } from "@playwright/test";
import { mockApi } from "./helpers";

const signedIn = {
  authenticated: true,
  login: "a-rather-long-github-login",
  avatar_url: "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
  preferences: { interests: "", languages: [], topics: [] },
};

const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth);

test.describe("mobile 375x812", () => {
  test.use({ viewport: { width: 375, height: 812 } });

  test("no horizontal overflow on all tabs", async ({ page }) => {
    await mockApi(page, { "/api/me": signedIn });
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Recommended for you" })).toBeVisible();
    expect(await noOverflow(page)).toBeLessThanOrEqual(375);

    await page.getByLabel("Search repositories").fill("rust database");
    await page.keyboard.press("Enter");
    await expect(page.locator("#panel-home article.card")).toHaveCount(3);
    expect(await noOverflow(page)).toBeLessThanOrEqual(375);

    await page.getByRole("button", { name: "Find repositories similar to org1/repo-1" }).click();
    await expect(page.getByText("Similar to org1/repo-1")).toBeVisible();
    expect(await noOverflow(page)).toBeLessThanOrEqual(375);

    await page.getByRole("tab", { name: "For You" }).click();
    await expect(page.getByRole("heading", { name: "Recommendations for @a-rather-long-github-login" })).toBeVisible();
    expect(await noOverflow(page)).toBeLessThanOrEqual(375);
  });
});

test("every visible form control has an accessible name; images have alt", async ({ page }) => {
  await mockApi(page, { "/api/me": signedIn });
  for (const hash of ["#home", "#search", "#explore", "#recommend"]) {
    await page.goto(`/${hash}`);
    const controls = page.locator("input:visible, select:visible, textarea:visible");
    expect(await controls.count()).toBeGreaterThan(0);
    for (const c of await controls.all()) await expect(c).toHaveAccessibleName(/\S/);
    for (const b of await page.locator("button:visible").all()) await expect(b).toHaveAccessibleName(/\S/);
  }
  for (const img of await page.locator("img").all()) await expect(img).toHaveAttribute("alt", /.*/);
  await expect(page.getByRole("tab")).toHaveCount(3);
  for (const t of await page.getByRole("tab").all()) {
    const panel = await t.getAttribute("aria-controls");
    await expect(page.locator(`#${panel}`)).toHaveAttribute("role", "tabpanel");
  }
});
