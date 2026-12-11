"""Recommendation endpoints: validation, response shape, errors."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from git_affinity.api import app as api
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
    rs = FakeRS()
    monkeypatch.setitem(api.state, "recommend", rs)
    monkeypatch.setattr(api, "limits", api._Limits())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://t"), rs


async def test_recommendations_shape_and_inputs(client: Any) -> None:
    c, rs = client
    async with c:
        r = await c.get(
            "/api/recommendations",
            params={
                "user": "octocat",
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
        assert (await c.get("/api/recommendations")).status_code == 400
        assert (
            await c.get("/api/recommendations", params={"user": "bad name!"})
        ).status_code == 422
        assert (await c.get("/api/recommendations", params={"user": "ghost"})).status_code == 404
        # Cold start without a username is allowed.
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
        r = await c.get("/api/recommendations/status", params={"user": "octocat"})
        assert r.status_code == 200 and r.json()["done"] == 6 and calls == ["octocat"]
        assert (await c.get("/api/recommendations/status")).status_code == 400
        for _ in range(api.RATE_PER_MINUTE):  # exhaust the normal bucket
            api.limits.allow("127.0.0.1")
        r = await c.get("/api/recommendations/status", params={"user": "octocat"})
        assert r.status_code == 200  # polling is not blocked by the search bucket
