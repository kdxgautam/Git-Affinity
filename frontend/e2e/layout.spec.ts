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

  test("no horizontal overflow on both tabs", async ({ page }) => {
    await mockApi(page, { "/api/me": signedIn });
    await page.goto("/");
    await page.getByLabel("Search repositories").fill("rust database");
    await page.keyboard.press("Enter");
    await expect(page.locator("article.card")).toHaveCount(3);
    expect(await noOverflow(page)).toBeLessThanOrEqual(375);

    await page.getByRole("tab", { name: "Recommendations" }).click();
    await page.getByLabel("GitHub username").fill("octocat");
    await page.getByRole("button", { name: "Recommend", exact: true }).click();
    await page.getByRole("button", { name: "Or describe your interests" }).click();
    await expect(page.getByText("2 recommendations for @octocat")).toBeVisible();
    expect(await noOverflow(page)).toBeLessThanOrEqual(375);
  });
});

test("every visible form control has an accessible name; images have alt", async ({ page }) => {
  await mockApi(page, { "/api/me": signedIn });
  for (const hash of ["#search", "#recommend"]) {
    await page.goto(`/${hash}`);
    if (hash === "#recommend") await page.getByRole("button", { name: "Or describe your interests" }).click();
    const controls = page.locator("input:visible, select:visible, textarea:visible");
    expect(await controls.count()).toBeGreaterThan(0);
    for (const c of await controls.all()) await expect(c).toHaveAccessibleName(/\S/);
    for (const b of await page.locator("button:visible").all()) await expect(b).toHaveAccessibleName(/\S/);
  }
  for (const img of await page.locator("img").all()) await expect(img).toHaveAttribute("alt", /.*/);
  await expect(page.getByRole("tab")).toHaveCount(2);
  for (const t of await page.getByRole("tab").all()) {
    const panel = await t.getAttribute("aria-controls");
    await expect(page.locator(`#${panel}`)).toHaveAttribute("role", "tabpanel");
  }
});
