"""Saved repository bookmarks API tests using ASGI, mocked OAuth and real PostgreSQL."""

import httpx
import pytest
from sqlalchemy import text

from git_affinity.api import app as api
from git_affinity.api import auth
from git_affinity.api.bookmarks import MAX_BOOKMARKS
from tests.integration.search.builders import Repo, seed
from tests.unit.api.test_auth import FETCH, GitHubFake, _settings, _sign_in
from tests.unit.api.test_recommend_endpoints import FakeRS


@pytest.fixture
async def browser(monkeypatch, pg_engine):
    provider = GitHubFake()
    monkeypatch.setattr(
        auth, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider))
    )
    monkeypatch.setattr(auth, "_settings", _settings)
    monkeypatch.setitem(auth.auth_state, "engine", pg_engine)
    monkeypatch.setitem(api.state, "recommend", FakeRS())
    monkeypatch.setitem(api.state, "limit_engine", pg_engine)
    monkeypatch.setattr(api, "limits", api._Limits())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://t"
    ) as c:
        yield c


async def test_bookmarks_auth_csrf_crud_and_limit(browser, pg_engine, pg_store):
    repos = [Repo(i, f"repo-{i}") for i in range(1, MAX_BOOKMARKS + 3)]
    await seed(pg_store, repos)
    c = browser

    # Unauthenticated access is rejected.
    assert (await c.get("/api/me/bookmarks")).status_code == 401
    assert (await c.put("/api/me/bookmarks/1", headers=FETCH)).status_code == 401
    assert (await c.delete("/api/me/bookmarks/1", headers=FETCH)).status_code == 401

    await _sign_in(c)

    # CSRF header is required for mutations.
    assert (await c.put("/api/me/bookmarks/1")).status_code == 403
    assert (await c.delete("/api/me/bookmarks/1")).status_code == 403

    # Invalid / unavailable repository IDs.
    assert (await c.put("/api/me/bookmarks/0", headers=FETCH)).status_code == 422
    assert (await c.put("/api/me/bookmarks/99999", headers=FETCH)).status_code == 404

    # Initially empty.
    empty = await c.get("/api/me/bookmarks")
    assert empty.status_code == 200
    assert empty.headers["cache-control"] == "no-store"
    assert empty.json() == {"items": [], "count": 0, "limit": MAX_BOOKMARKS}

    # Save and verify idempotency + response shape.
    put1 = await c.put("/api/me/bookmarks/1", headers=FETCH)
    assert put1.status_code == 200
    assert put1.json() == {"saved": True, "repository_id": 1, "count": 1, "limit": MAX_BOOKMARKS}

    put1_again = await c.put("/api/me/bookmarks/1", headers=FETCH)
    assert put1_again.status_code == 200
    assert put1_again.json() == {
        "saved": True,
        "repository_id": 1,
        "count": 1,
        "limit": MAX_BOOKMARKS,
    }

    # Fill up to MAX_BOOKMARKS.
    for repo_id in range(2, MAX_BOOKMARKS + 1):
        r = await c.put(f"/api/me/bookmarks/{repo_id}", headers=FETCH)
        assert r.status_code == 200
        assert r.json()["count"] == repo_id

    # Ordering: newest first.
    listed = (await c.get("/api/me/bookmarks")).json()
    assert listed["count"] == MAX_BOOKMARKS
    assert listed["limit"] == MAX_BOOKMARKS
    assert len(listed["items"]) == MAX_BOOKMARKS
    assert listed["items"][0]["id"] == MAX_BOOKMARKS
    assert listed["items"][-1]["id"] == 1
    first = listed["items"][0]
    for key in (
        "id",
        "full_name",
        "url",
        "description",
        "language",
        "license",
        "stars",
        "forks",
        "open_issues",
        "topics",
        "pushed_at",
        "score",
    ):
        assert key in first

    # 21st bookmark is blocked with 409.
    overflow = await c.put(f"/api/me/bookmarks/{MAX_BOOKMARKS + 1}", headers=FETCH)
    assert overflow.status_code == 409
    assert f"{MAX_BOOKMARKS}/{MAX_BOOKMARKS}" in overflow.json()["detail"]

    # Deleting frees a slot, and deleting a non-bookmarked repo is idempotent.
    del_resp = await c.delete("/api/me/bookmarks/1", headers=FETCH)
    assert del_resp.status_code == 200
    assert del_resp.json() == {
        "saved": False,
        "repository_id": 1,
        "count": MAX_BOOKMARKS - 1,
        "limit": MAX_BOOKMARKS,
    }
    del_again = await c.delete("/api/me/bookmarks/1", headers=FETCH)
    assert del_again.status_code == 200
    assert del_again.json()["count"] == MAX_BOOKMARKS - 1

    # Now saving repo 21 succeeds.
    saved_21 = await c.put(f"/api/me/bookmarks/{MAX_BOOKMARKS + 1}", headers=FETCH)
    assert saved_21.status_code == 200
    assert saved_21.json()["count"] == MAX_BOOKMARKS

    # Account deletion cascades to user_bookmarks.
    assert (
        await c.delete("/api/me", headers=FETCH | {"X-Confirm-Login": "octocat"})
    ).status_code == 204
    async with pg_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM user_bookmarks")) == 0


async def test_bookmarks_list_rate_limit(browser, monkeypatch):
    from git_affinity.api import limits

    monkeypatch.setitem(limits._LIMITS, "bookmarks", (2, 86400))
    await _sign_in(browser)
    assert (await browser.get("/api/me/bookmarks")).status_code == 200
    assert (await browser.get("/api/me/bookmarks")).status_code == 200
    assert (await browser.get("/api/me/bookmarks")).status_code == 429
