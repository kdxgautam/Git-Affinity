"""Public launch controls using ASGI, mocked OAuth and actual PostgreSQL."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import text

from git_affinity.api import app as api
from git_affinity.api import auth, insights
from git_affinity.cli.launch import purge_expired, usage
from git_affinity.db.sessions import verify_session
from git_affinity.errors import GitAffinityError
from git_affinity.recommend.jobs import ensure_job
from tests.integration.search.builders import Repo, seed
from tests.unit.api.test_auth import FETCH, GitHubFake, _settings, _sign_in
from tests.unit.api.test_recommend_endpoints import FakeRS

VOTE = {
    "repository_id": 1,
    "position": 1,
    "mode": "profile",
    "strategy": "weighted_recency",
    "action": "hide",
}
NOTE = {"category": "bug", "message": "Something is broken."}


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


async def test_login_logout_delete_and_stale_requests(browser, pg_engine, pg_store):
    await seed(pg_store, [Repo(1, "one"), Repo(2, "two")])
    c = browser
    assert (await c.delete("/api/me", headers=FETCH)).status_code == 401
    assert (
        await c.post("/api/recommendations/feedback", json=VOTE, headers=FETCH)
    ).status_code == 401
    assert (await c.post("/api/events", json={"event": "visit"}, headers=FETCH)).status_code == 204
    await _sign_in(c)
    logged_out = c.cookies[auth.SESSION_COOKIE]
    assert (await c.post("/auth/logout", headers=FETCH)).status_code == 204
    c.cookies.set(auth.SESSION_COOKIE, logged_out, domain="t.local")
    assert not (await c.get("/api/me")).json()["authenticated"]
    assert auth.SESSION_COOKIE not in c.cookies
    assert (await c.post("/api/feedback", headers=FETCH, json=NOTE)).status_code == 204
    await _sign_in(c)
    first = c.cookies[auth.SESSION_COOKIE]
    await _sign_in(c)
    second = c.cookies[auth.SESSION_COOKIE]
    assert first != second
    assert (
        await c.put("/api/me/preferences", json={"topics": ["rust"]}, headers=FETCH)
    ).status_code == 200
    assert (await c.post("/api/feedback", json=NOTE, headers=FETCH)).status_code == 204
    for action in ("interested", "not_interested", "hide"):
        assert (
            await c.post(
                "/api/recommendations/feedback", json=VOTE | {"action": action}, headers=FETCH
            )
        ).status_code == 204
        results = (await c.get("/api/recommendations")).json()["results"]
        assert [r["id"] for r in results] == ([1, 2] if action == "interested" else [2])
    assert (
        await c.post(
            "/api/recommendations/feedback", json=VOTE | {"repository_id": 9}, headers=FETCH
        )
    ).status_code == 404
    assert (
        await c.post("/api/recommendations/feedback", json=VOTE | {"position": 0}, headers=FETCH)
    ).status_code == 422
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO github_user_profiles VALUES ('octocat',now(),true,'{}')")
        )
    await ensure_job(pg_engine, "octocat", [])
    assert (await c.delete("/api/me")).status_code == 403
    assert (
        await c.delete("/api/me", headers=FETCH | {"X-Confirm-Login": "someone-else"})
    ).status_code == 409
    assert (
        await c.delete("/api/me", headers=FETCH | {"X-Confirm-Login": "octocat"})
    ).status_code == 204
    assert auth.SESSION_COOKIE not in c.cookies and insights.VISITOR_COOKIE not in c.cookies
    for stale in (first, second):
        c.cookies.set(auth.SESSION_COOKIE, stale, domain="t.local")
        assert not (await c.get("/api/me")).json()["authenticated"]
        assert (await c.get("/api/recommendations")).status_code == 401
        assert (await c.get("/api/recommendations/status")).status_code == 401
        assert (await c.put("/api/me/preferences", json={}, headers=FETCH)).status_code == 401
    async with pg_engine.connect() as conn:
        for table in (
            "launch_sessions",
            "launch_accounts",
            "recommendation_feedback",
            "launch_feedback",
            "launch_events",
            "user_preferences",
            "developer_profiles",
            "github_user_profiles",
            "recommend_jobs",
        ):
            assert await conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        assert await conn.scalar(text("SELECT count(*) FROM repositories")) == 2
    await _sign_in(c)
    assert (await c.get("/api/me")).json()["preferences"] is None


async def test_event_aggregation_and_retention(browser, pg_engine):
    c = browser
    for path, payload in (("/api/events", {"event": "visit"}), ("/api/feedback", NOTE)):
        assert (await c.post(path, json=payload)).status_code == 403
    assert (await c.post("/api/events", json={"event": "signin"}, headers=FETCH)).status_code == 422
    assert (
        await c.post("/api/events", json={"event": "search", "query": "secret"}, headers=FETCH)
    ).status_code == 422
    assert (await c.post("/api/events", json={"event": "visit"}, headers=FETCH)).status_code == 204
    async with pg_engine.begin() as conn:
        await conn.execute(text("UPDATE launch_events SET created_at=now()-interval '2 days'"))
    assert (
        await c.post("/api/events", headers=FETCH, json={"events": [{"event": "search"}] * 3})
    ).status_code == 204
    assert (await c.post("/api/feedback", headers=FETCH, json=NOTE)).status_code == 204
    await _sign_in(c)
    assert (
        await c.post(
            "/api/events",
            headers=FETCH,
            json={
                "events": [
                    {"event": "recommendation_impression", "repository_id": 1, "position": 1},
                    {"event": "recommendation_click", "repository_id": 1, "position": 1},
                ]
            },
        )
    ).status_code == 204
    counts = {
        (r["n"], r["authenticated"], r["event"]): r for r in (await usage(pg_engine))["counts"]
    }
    assert counts[1, False, "search"]["occurrences"] == 3
    assert counts[1, False, "search"]["active"] == counts[1, False, "all"]["returning"] == 1
    assert counts[1, False, "feedback"]["occurrences"] == 1
    assert counts[7, True, "signin"]["occurrences"] == counts[7, True, "all"]["active"] == 1
    assert counts[7, True, "recommendation_impression"]["occurrences"] == 1
    assert counts[7, True, "recommendation_click"]["occurrences"] == 1
    async with pg_engine.begin() as conn:
        await conn.execute(text("UPDATE launch_events SET created_at=now()-interval '91 days'"))
        await conn.execute(text("UPDATE launch_feedback SET created_at=now()-interval '181 days'"))
        await conn.execute(text("UPDATE launch_sessions SET expires_at=now()-interval '1 day'"))
    assert (await c.get("/api/recommendations")).status_code == 401
    await purge_expired(pg_engine)
    async with pg_engine.connect() as conn:
        for table in ("launch_events", "launch_feedback", "launch_sessions"):
            assert await conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0


async def test_analytics_failure_does_not_break_sign_in(browser, monkeypatch):
    monkeypatch.setattr(
        insights, "guard_write", AsyncMock(side_effect=RuntimeError("no analytics"))
    )
    c = browser
    await _sign_in(c)
    assert (await c.get("/api/me")).json()["authenticated"]


async def test_cross_instance_feedback_limit(browser, monkeypatch):
    from git_affinity.api import limits

    # Keep all attempts in the same window, including near a minute boundary.
    monkeypatch.setitem(limits._LIMITS, "feedback", (5, 86400))
    for _ in range(5):
        assert (await browser.post("/api/feedback", headers=FETCH, json=NOTE)).status_code == 204
    assert (await browser.post("/api/feedback", headers=FETCH, json=NOTE)).status_code == 429


async def test_preferences_rate_limit(browser, pg_engine, monkeypatch):
    from git_affinity.api import limits

    monkeypatch.setitem(auth.auth_state, "quota_engine", pg_engine)
    monkeypatch.setitem(limits._LIMITS, "preferences", (2, 86400))
    await _sign_in(browser)
    for _ in range(2):
        assert (
            await browser.put("/api/me/preferences", headers=FETCH, json={"topics": ["rust"]})
        ).status_code == 200
    assert (
        await browser.put("/api/me/preferences", headers=FETCH, json={"topics": ["rust"]})
    ).status_code == 429


async def test_inflight_job_write_blocked_after_deletion(browser, pg_engine):
    await _sign_in(browser)
    cookie = browser.cookies[auth.SESSION_COOKIE]
    ready = asyncio.Event()
    resume = asyncio.Event()

    async def pending() -> None:
        assert await verify_session(pg_engine, cookie)
        ready.set()
        await resume.wait()
        await ensure_job(pg_engine, "octocat", [])

    task = asyncio.create_task(pending())
    await asyncio.wait_for(ready.wait(), timeout=5)
    assert (
        await browser.delete("/api/me", headers=FETCH | {"X-Confirm-Login": "octocat"})
    ).status_code == 204
    resume.set()
    with pytest.raises(GitAffinityError):
        await task
