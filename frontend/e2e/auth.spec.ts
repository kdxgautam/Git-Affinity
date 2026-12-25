import { expect, test } from "@playwright/test";
import { anonymous, json, mockApi } from "./helpers";

const signedIn = {
  authenticated: true,
  login: "octocat",
  avatar_url: "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
  preferences: { interests: "databases in rust", languages: ["Rust", "Go"], topics: ["cli"] },
};

test("anonymous header shows a sign-in link", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await expect(page.getByRole("banner").getByRole("link", { name: "Sign in with GitHub" })).toHaveAttribute(
    "href",
    "/auth/github/login",
  );
});

test("signed-in flow: my recommendations, save preferences, sign out", async ({ page }) => {
  let me: unknown = signedIn;
  const calls = await mockApi(page, {
    "/api/me": (route: Parameters<typeof json>[0]) => json(route, me),
    "/api/me/preferences": (route: Parameters<typeof json>[0], req: { postDataJSON(): unknown }) => {
      me = { ...signedIn, preferences: req.postDataJSON() };
      return json(route, req.postDataJSON());
    },
    "/auth/logout": (route: Parameters<typeof json>[0]) => {
      me = anonymous;
      return json(route, { ok: true });
    },
  });
  await page.goto("/#recommend");
  await expect(page.getByRole("img", { name: "Avatar of @octocat" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Recommendations for @octocat" })).toBeVisible();

  await expect(page.getByText("2 recommendations for @octocat")).toBeVisible();
  const rec = calls.find((r) => r.url().includes("/api/recommendations"))!;
  expect(new URL(rec.url()).searchParams.has("user")).toBe(false);

  await page.getByText("Edit interests", { exact: true }).click();
  const interests = page.getByLabel("Your interests", { exact: true });
  await expect(interests).toHaveValue("databases in rust");
  await expect(page.getByLabel("Your languages (comma-separated)")).toHaveValue("Rust, Go");
  await interests.fill("observability");
  await page.getByLabel("Your topics (comma-separated)").fill("tracing, metrics");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Preferences saved.")).toBeVisible();
  const put = calls.find((r) => r.url().endsWith("/api/me/preferences"))!;
  expect(put.method()).toBe("PUT");
  expect(put.headers()["x-requested-with"]).toBe("fetch");
  expect(put.postDataJSON()).toEqual({
    interests: "observability",
    languages: ["Rust", "Go"],
    topics: ["tracing", "metrics"],
  });

  await expect.poll(() => calls.filter((r) => new URL(r.url()).pathname === "/api/recommendations").length).toBe(2);
  expect(calls.some((r) => r.url().includes("user=torvalds"))).toBe(false);

  await page.reload();
  await page.getByText("Edit interests", { exact: true }).click();
  await expect(interests).toHaveValue("observability");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("banner").getByRole("link", { name: "Sign in with GitHub" })).toBeVisible();
  const logout = calls.find((r) => r.url().endsWith("/auth/logout"))!;
  expect(logout.method()).toBe("POST");
  expect(logout.headers()["x-requested-with"]).toBe("fetch");
  await expect(page.getByRole("heading", { name: "Find projects that fit you" })).toBeVisible();
});

test("saving preferences shows an error on 401", async ({ page }) => {
  await mockApi(page, {
    "/api/me": signedIn,
    "/api/me/preferences": (route: Parameters<typeof json>[0]) => json(route, {}, 401),
  });
  await page.goto("/#recommend");
  await page.getByText("Edit interests", { exact: true }).click();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Find projects that fit you" })).toBeVisible();
  await expect(page.locator("#panel-recommend").getByText("Your session has expired. Please sign in again.")).toBeVisible();
});
