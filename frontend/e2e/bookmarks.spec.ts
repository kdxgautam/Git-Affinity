import { expect, test } from "@playwright/test";
import { json, mockApi, repo } from "./helpers";

const signedIn = { authenticated: true, login: "octocat", avatar_url: null, preferences: null };

test("signed-out visitors do not see Save buttons or Saved tab", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await expect(page.getByRole("tab", { name: "Home" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "For You" })).toBeVisible();
  await expect(page.getByRole("tab", { name: /Saved/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Save / })).toHaveCount(0);
});

test("signed-in user can save, view under Saved tab, and remove a bookmark", async ({ page }) => {
  const r1 = repo(1);
  const saved = new Map<number, typeof r1>();

  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/bookmarks": (route) => json(route, { items: [...saved.values()], count: saved.size, limit: 20 }),
    "/api/me/bookmarks/1": (route, req) => {
      if (req.method() === "PUT") {
        saved.set(1, r1);
        return json(route, { saved: true, repository_id: 1, count: saved.size, limit: 20 });
      }
      if (req.method() === "DELETE") {
        saved.delete(1);
        return json(route, { saved: false, repository_id: 1, count: saved.size, limit: 20 });
      }
      return json(route, { detail: "method not allowed" }, 405);
    },
  });

  await page.goto("/");
  await expect(page.getByRole("tab", { name: /^Saved/ })).toBeVisible();

  // Save repo 1 from signed-in Home preview.
  const saveBtn = page.getByRole("button", { name: "Save org1/repo-1" }).first();
  await expect(saveBtn).toBeVisible();
  await saveBtn.click();

  await expect(page.getByRole("button", { name: "Remove org1/repo-1 from saved" }).first()).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.getByRole("tab", { name: /Saved.*1/ })).toBeVisible();

  // Open Saved tab and verify repo + counter.
  await page.getByRole("tab", { name: /Saved/ }).click();
  await expect(page).toHaveURL(/#saved$/);
  await expect(page.getByText("1 / 20 saved")).toBeVisible();
  const savedPanel = page.locator("#panel-saved");
  await expect(savedPanel.getByRole("link", { name: "org1/repo-1" })).toBeVisible();

  // Remove bookmark from Saved tab -> empty state.
  await savedPanel.getByRole("button", { name: "Remove org1/repo-1 from saved" }).click();
  await expect(page.getByText("0 / 20 saved")).toBeVisible();
  await expect(savedPanel.getByText("You haven't saved any repositories yet.")).toBeVisible();
});

test("shows bookmark limit notice on 409 response", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/bookmarks/1": (route) =>
      json(
        route,
        { detail: "Bookmark limit reached (20/20). Remove a saved repository to add another." },
        409,
      ),
  });

  await page.goto("/");
  await page.getByRole("button", { name: "Save org1/repo-1" }).first().click();
  await expect(page.getByRole("status").filter({ hasText: "Bookmark limit reached (20/20)." })).toBeVisible();
});

test("mobile 375x812 signed-in 3-tab nav has no horizontal overflow", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/bookmarks": { items: [repo(50)], count: 1, limit: 20 },
  });
  await page.goto("/");
  await expect(page.getByRole("tab", { name: /Saved/ })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  expect(overflow).toBe(false);

  await page.getByRole("tab", { name: /Saved/ }).click();
  const overflowSaved = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  expect(overflowSaved).toBe(false);
});
