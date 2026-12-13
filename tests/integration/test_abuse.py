"""Postgres race tests on isolated synthetic activity. No GitHub or model calls."""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.api import limits
from git_affinity.config import Settings
from git_affinity.db.abuse import claim, take
from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.engine import create_engine
from git_affinity.errors import RateLimitExhaustedError, SpendLimitExceededError
from git_affinity.github.client import GitHubClient
from git_affinity.recommend import profile as P
from git_affinity.recommend.service import RecommendationService
from git_affinity.search.service import ProviderQueryVectors
from tests.fixtures.factories import make_repo_payload
from tests.integration.db.embedding_builders import embedding_store_for
from tests.integration.test_recommend_postgres import GH, ProdSpaceProvider, ref

pytestmark = pytest.mark.integration


@pytest.fixture
async def replica(pg_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(pg_url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    settings = Settings(_env_file=None, session_secret="synthetic-session", github_token="dummy")
    monkeypatch.setattr(limits, "get_settings", lambda: settings)
    return settings


async def test_window_shared_and_expires(
    pg_engine: AsyncEngine, replica: AsyncEngine, settings: Settings
) -> None:
    # Use a day-sized window so a minute boundary cannot make the race flaky.
    addresses = ["192.0.2.1", "192.0.2.2"]
    results = await asyncio.gather(*(take(e, "test", 4, 86400) for e in [pg_engine, replica] * 10))
    assert sum(results) == 4
    async with pg_engine.begin() as conn:
        await conn.execute(text("UPDATE rate_buckets SET expires_at=now()-interval '1 day'"))
    assert await take(replica, "test", 4, 86400)
    for address in addresses:
        assert await limits.allow(pg_engine, "feedback", address)
    async with pg_engine.connect() as conn:
        rows = list(
            (
                await conn.execute(text("SELECT key FROM rate_buckets WHERE key LIKE 'feedback:%'"))
            ).scalars()
        )
    assert len(rows) == 2 and not any(ip in str(rows) for ip in addresses)


async def test_lease_fenced_after_expiry(pg_engine: AsyncEngine, replica: AsyncEngine) -> None:
    async with claim(pg_engine, "profile", ["someone"]) as first:
        assert first == {"someone"}
        async with claim(replica, "profile", ["someone", "else"]) as secondary:
            assert secondary == {"else"}
        async with pg_engine.begin() as conn:
            await conn.execute(text("UPDATE work_leases SET expires_at=now()-interval '1 minute'"))
        second = claim(replica, "profile", ["someone"])
        assert await second.__aenter__() == first
    try:
        async with claim(pg_engine, "profile", ["someone"]) as interrupted:
            assert not interrupted
    finally:
        await second.__aexit__(None, None, None)


async def test_shared_daily_reservations(pg_engine: AsyncEngine, replica: AsyncEngine) -> None:
    async with embedding_store_for(pg_engine) as store:
        space = ProdSpaceProvider().space
        await store.ensure_space(space)
        other = PostgresEmbeddingStore(replica)
        runs = [
            await store.create_embedding_run(space.space_key, "queries", scope, {})
            for scope in ("search", "search", "catalogue-daily-gemini", "recommend-external")
        ]

        async def pay(i: int, amount: float) -> int:
            db = other if i % 2 else store
            return await db.reserve_spend(
                runs[i].id, space.space_key, amount, run_limit_usd=1, total_limit_usd=5
            )

        race = await asyncio.gather(pay(0, 0.10), pay(1, 0.10), return_exceptions=True)
        assert sum(isinstance(r, SpendLimitExceededError) for r in race) == 1
        await pay(2, 0.10)
        await pay(3, 0.50)
        with pytest.raises(SpendLimitExceededError, match="global daily"):
            await pay(0, 0.001)


async def test_cached_query_and_external_requests_collapse(
    pg_engine: AsyncEngine,
    replica: AsyncEngine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(limits._LIMITS, "query", (1, 86400))
    provider = ProdSpaceProvider()
    provider.delay = 0.04
    async with embedding_store_for(pg_engine) as store:
        await store.ensure_space(provider.space)
        sources = [
            ProviderQueryVectors(settings, provider, PostgresEmbeddingStore(e), public_engine=e)
            for e in (pg_engine, replica)
        ]
        got = await asyncio.gather(*(s.embed(["example query"]) for s in sources))
        assert all("example query" in x for x in got)
        assert sum(provider.calls) == 1
        assert await sources[0].embed(["second query"]) == {}
        assert "example query" in await sources[1].embed(["example query"])
        assert sum(provider.calls) == 1
        gh = GH()
        await asyncio.gather(
            *(
                P.embed_external(
                    settings,
                    provider,
                    PostgresEmbeddingStore(e),
                    gh,
                    e,
                    [ref(5)],
                    max_new=1,
                    run_limit_usd=0.01,
                )
                for e in (pg_engine, replica)
            )
        )
        assert gh.readmes == 1 and sum(provider.calls) == 2


async def test_shared_github_attempts(
    pg_engine: AsyncEngine,
    replica: AsyncEngine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(limits._LIMITS, "github", (1, 86400))
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=make_repo_payload()))
    async with (
        GitHubClient(settings, public_engine=pg_engine, transport=transport) as a,
        GitHubClient(settings, public_engine=replica, transport=transport) as b,
    ):
        await a.get_repository("org", "repo")
        with pytest.raises(RateLimitExhaustedError):
            await b.get_repository("org", "other")
        assert b.stats.requests == 0


async def test_concurrent_refresh_and_outage_reuse(
    pg_engine: AsyncEngine,
    replica: AsyncEngine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = [
        RecommendationService(settings, e, None, None, None, MagicMock(), None)
        for e in (pg_engine, replica)
    ]
    fetch = AsyncMock(return_value=P.Activity("user", [ref(1)]))
    monkeypatch.setattr(P, "fetch_activity", fetch)
    users = await asyncio.gather(*(s.activity("user") for s in services))
    assert all(u.items for u in users)
    fetch.assert_awaited_once()
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE github_user_profiles SET fetched_at=now()-interval '25 hours'")
        )
    fetch.return_value = P.Activity("user", [], False)
    stale = await services[0].activity("user")
    assert stale.cached and stale.items and stale.notes
