import { expect, test, type Route } from "@playwright/test";
import { json, mockApi } from "./helpers";

const path = "/api/repositories/1/contributing";

test("public contribution guide loads once on demand and opens issue searches for the correct repository", async ({
  page,
}) => {
  const calls = await mockApi(page, {
    [path]: {
      readme_status: "truncated",
      sections: [{ title: "Contributing", excerpt: "Run the tests. <em>plain text</em>" }],
    },
  });
  await page.goto("/#search?q=tools");
  const button = page.getByRole("button", { name: "How to contribute to org1/repo-1" });
  await expect(button).toBeVisible();
  const requests = () => calls.filter((r) => r.url().includes("/contributing"));
  expect(requests()).toHaveLength(0);
  await button.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: /org1\/repo-1/ });
  await expect(dialog.getByText("Run the tests. <em>plain text</em>")).toBeVisible();
  await expect(dialog.locator("em")).toHaveCount(0);
  await expect(dialog.getByText("Only part of the README was indexed.")).toBeVisible();
  for (const [name, label] of [
    ["Good first issues", "good first issue"],
    ["Help wanted", "help wanted"],
    ["All open issues", ""],
  ]) {
    const link = dialog.getByRole("link", { name });
    const url = new URL((await link.getAttribute("href"))!);
    expect(url.origin + url.pathname).toBe("https://github.com/org1/repo-1/issues");
    expect(url.searchParams.get("q")).toBe("is:issue is:open" + (label ? ' label:"' + label + '"' : ""));
    await expect(link).toHaveAttribute("target", "_blank");
  }
  await page.keyboard.press("Escape");
  await expect(button).toBeFocused();
  await button.click();
  await expect(dialog).toBeVisible();
  expect(requests()).toHaveLength(1);
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(dialog).toBeHidden();
});

test("mobile Explore keeps issue links available on errors and missing READMEs", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  let n = 0;
  await mockApi(page, {
    "/api/repositories/50/contributing": (route: Route) =>
      ++n === 1 ? json(route, {}, 503) : json(route, { readme_status: "missing", sections: [] }),
  });
  await page.goto("/#explore");
  await page.getByRole("button", { name: "How to contribute to org50/repo-50" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("alert")).toBeVisible();
  await expect(dialog.getByRole("link", { name: "Help wanted" })).toBeVisible();
  await dialog.getByRole("button", { name: "Retry" }).click();
  await expect(dialog.getByText("We don’t have a README for this project yet.")).toBeVisible();
  expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test("For You displays the saved README status without claiming projects accept contributions", async ({ page }) => {
  await mockApi(page, {
    "/api/me": { authenticated: true, login: "octocat", preferences: null, avatar_url: null },
    [path]: { readme_status: "present", sections: [] },
  });
  await page.goto("/#recommend");
  await page.getByRole("button", { name: "How to contribute to org1/repo-1" }).click();
  await expect(page.getByText("We couldn’t find contribution or setup instructions")).toBeVisible();
  await expect(page.getByRole("link", { name: /View repository/ })).toHaveAttribute(
    "href",
    "https://github.com/org1/repo-1#readme",
  );
});
