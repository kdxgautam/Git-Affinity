"""Recommendation endpoints: validation, response shape, errors."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from git_affinity.api import app as api
from git_affinity.api import auth
from git_affinity.api.auth import SessionUser
from git_affinity.recommend.engine import Rec
from git_affinity.search.contract import RepositoryCard


def _rec(i: int) -> Rec:
    card = RepositoryCard(repository_id=i, full_name=f"o/r{i}", html_url="u", ingestion_source="x")
    return Rec(
        i,
        0.8,
        card,
        {
            "text": "Similar to a/b (you starred).",
            "similar_to": [],
            "shared_topics": [],
            "language_match": False,
        },
    )


class FakeRS:
    def __init__(self) -> None:
        self.kw: dict[str, Any] = {}

    async def for_user(self, login: str | None, **kw: Any) -> dict[str, Any]:
        from git_affinity.recommend.profile import UserNotFoundError

        if login == "ghost":
            raise UserNotFoundError(login)
        self.kw = kw | {"login": login}
        return {
            "user": login,
            "mode": "profile",
            "strategy": "weighted_recency",
            "profile": {"starred": 3},
            "results": [_rec(1), _rec(2)],
            "latency_ms": 5,
        }

    async def similar_to(self, repo: str, **kw: Any) -> dict[str, Any]:
        from git_affinity.recommend.service import RepositoryNotFoundError

        if repo == "x/missing":
            raise RepositoryNotFoundError(repo)
        if repo == "bad":
            raise ValueError("bad")
        return {
            "source": {"full_name": repo, "in_catalog": True, "description": None},
            "results": [_rec(3)],
            "note": None,
            "latency_ms": 4,
        }


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> tuple[httpx.AsyncClient, FakeRS]:
    from unittest.mock import AsyncMock

    rs = FakeRS()

    async def no_prefs(_user: SessionUser) -> None:
        return None

    monkeypatch.setitem(api.state, "recommend", rs)
    monkeypatch.setattr(api, "limits", api._Limits())
    monkeypatch.setattr(
        auth, "session_user", AsyncMock(return_value=SessionUser(7, "octocat", None, 9999999999))
    )
    monkeypatch.setattr(auth, "saved_preferences", no_prefs)
    monkeypatch.setitem(auth.auth_state, "engine", object())
    monkeypatch.setattr(auth, "hidden_repositories", AsyncMock(return_value=set()))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://t"), rs


async def test_recommendations_shape_and_inputs(client: Any) -> None:
    c, rs = client
    async with c:
        r = await c.get(
            "/api/recommendations",
            params={
                "interests": "tracing",
                "languages": "Go, Rust",
                "topics": "otel",
                "language": "Go",
                "limit": 5,
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert [x["id"] for x in body["results"]] == [1, 2]
        assert body["results"][0]["explanation"]["text"].startswith("Similar to")
        assert rs.kw["languages"] == ["Go", "Rust"] and rs.kw["topics"] == ["otel"]
        assert rs.kw["filters"].languages == ["Go"] and rs.kw["limit"] == 5
        assert (await c.get("/api/recommendations", params={"user": "ghost"})).status_code == 403
        assert (
            await c.get("/api/recommendations", params={"user": "bad name!"})
        ).status_code == 403
        # Cold start can use the signed-in identity with stated interests.
        assert (await c.get("/api/recommendations", params={"topics": "cli"})).status_code == 200


async def test_similar_endpoint(client: Any) -> None:
    c, _ = client
    async with c:
        r = await c.get("/api/similar", params={"repo": "livekit/agents"})
        assert r.status_code == 200 and r.json()["results"][0]["id"] == 3
        assert (await c.get("/api/similar", params={"repo": "x/missing"})).status_code == 404
        assert (await c.get("/api/similar", params={"repo": "bad"})).status_code == 400


async def test_rate_limited(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c, _ = client
    monkeypatch.setattr(api.limits, "allow", lambda _c: False)
    async with c:
        assert (await c.get("/api/similar", params={"repo": "a/b"})).status_code == 429


async def test_status_endpoint_advances_and_has_own_rate_bucket(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    c, rs = client
    calls: list[str] = []

    async def advance(login: str, limits: Any) -> dict[str, Any]:
        calls.append(login)
        assert limits.daily_external_usd == api.DAILY_EXTERNAL_EMBED_USD
        return {"login": login, "state": "running", "total": 10, "done": 6, "failed": 0}

    rs.advance = advance
    async with c:
        r = await c.get("/api/recommendations/status")
        assert r.status_code == 200 and r.json()["done"] == 6 and calls == ["octocat"]
        assert (
            await c.get("/api/recommendations/status", params={"user": "other"})
        ).status_code == 403
        for _ in range(api.RATE_PER_MINUTE):  # exhaust the normal bucket
            api.limits.allow("127.0.0.1")
        r = await c.get("/api/recommendations/status")
        assert r.status_code == 200  # polling is not blocked by the search bucket


async def test_per_user_limits_apply_across_client_addresses(client: Any) -> None:
    c, rs = client

    async def advance(login: str, _limits: Any) -> dict[str, Any]:
        return {"login": login, "state": "done", "total": 0, "done": 0, "failed": 0}

    rs.advance = advance
    async with c:
        for i in range(api.RECOMMEND_RATE_PER_USER):
            r = await c.get("/api/recommendations", headers={"x-forwarded-for": f"client-{i}"})
            assert r.status_code == 200
        r = await c.get("/api/recommendations", headers={"x-forwarded-for": "another-client"})
        assert r.status_code == 429
        for i in range(api.STATUS_RATE_PER_USER):
            r = await c.get("/api/recommendations/status", headers={"x-forwarded-for": f"poll-{i}"})
            assert r.status_code == 200
        r = await c.get("/api/recommendations/status", headers={"x-forwarded-for": "last-client"})
        assert r.status_code == 429


async def test_profile_refresh_can_skip_enrichment(client: Any) -> None:
    c, rs = client
    async with c:
        r = await c.get("/api/recommendations", params={"enrich": "false"})
    assert r.status_code == 200
    assert rs.kw["enrich"] is False


async def test_github_outage_is_not_a_missing_repository(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import AsyncMock

    from git_affinity.errors import GitHubError
    from git_affinity.recommend.service import RecommendationService

    c, _ = client
    service = RecommendationService(None, None, None, None, None, lambda: None, None)
    monkeypatch.setattr(
        service, "resolve_repository", AsyncMock(side_effect=GitHubError("unavailable"))
    )
    monkeypatch.setitem(api.state, "recommend", service)
    async with c:
        r = await c.get("/api/similar", params={"repo": "org/project"})
    assert r.status_code == 503
