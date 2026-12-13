"""Bounded local ASGI replay. The tests/integration guard requires a loopback test database."""

import asyncio
import math
import time
from collections import Counter
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.api import app as api
from git_affinity.api import auth, limits
from git_affinity.config import Settings
from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.recommend.profile import Activity, RepoRef, save_cached
from git_affinity.recommend.service import RecommendationService
from tests.integration.search.builders import (
    SPACE,
    FakeQueryVectors,
    Repo,
    axis_vector,
    index_profile,
    seed,
    service,
)

pytestmark = pytest.mark.integration


async def test_local_authenticated_burst(
    pg_engine: AsyncEngine,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real session registry, profile cache, pgvector, recommendation engine and quotas."""
    settings = Settings(
        _env_file=None,
        session_secret="local-test-signing-key",
        github_client_id="local",
        github_client_secret="dummy",
    )
    monkeypatch.setattr(auth, "_settings", lambda: settings)
    monkeypatch.setattr(limits, "get_settings", lambda: settings)
    monkeypatch.setitem(auth.auth_state, "engine", pg_engine)
    monkeypatch.setitem(api.state, "engine", pg_engine)
    monkeypatch.setitem(api.state, "limit_engine", pg_engine)
    monkeypatch.setattr(api, "limits", api._Limits())
    assert settings.session_secret
    key = settings.session_secret.get_secret_value().encode()

    github = MagicMock(side_effect=AssertionError("unexpected network request"))
    vectors = FakeQueryVectors({})
    rec = RecommendationService(
        settings, pg_engine, service(pg_engine), None, estore, github, vectors
    )
    monkeypatch.setitem(api.state, "recommend", rec)
    repos = [Repo(1, "seed"), Repo(2, "target")]
    await seed(pg_store, repos)
    run = await estore.create_embedding_run(SPACE, "v1", "local-burst", {})
    for repo in repos:
        await index_profile(estore, run.id, repo, axis_vector({0: 1}))
    clients: dict[int, httpx.AsyncClient] = {}
    for i in range(1, 52):
        user = auth.SessionUser(i, f"tester-{i}", None, int(time.time()) + 3600)
        cookie = auth.encode_session(key, user)
        await auth.issue_session(pg_engine, user, cookie)
        await save_cached(
            pg_engine, Activity(user.login, [RepoRef(1, "acme/seed", "starred", None)])
        )
        clients[i] = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api.app, client=(f"192.0.2.{i}", 1234)),
            base_url="https://local.test",
            cookies={auth.SESSION_COOKIE: cookie},
        )

    peak = 0

    def on_checkout(*_: Any) -> None:
        nonlocal peak
        peak = max(peak, pg_engine.sync_engine.pool.checkedout())  # type: ignore[attr-defined]

    async def fetch(i: int) -> tuple[int, float]:
        start = time.perf_counter()
        response = await clients[i].get("/api/recommendations")
        elapsed = (time.perf_counter() - start) * 1000
        if response.status_code == 200:
            result = response.json()
            assert result["profile"]["cached"] and result["user"] == f"tester-{i}"
            assert [r["id"] for r in result["results"]] == [2]
        else:
            assert response.status_code == 429 and response.headers["retry-after"] == "60"
        return response.status_code, elapsed

    event.listen(pg_engine.sync_engine, "checkout", on_checkout)
    try:
        for n in [1, 5, 10, 20, 50]:
            peak = 0
            start = time.perf_counter()
            responses = await asyncio.gather(*(fetch(i) for i in range(1, n + 1)))
            duration = time.perf_counter() - start
            assert all(code == 200 for code, _ in responses)
            latencies = sorted(t for _, t in responses)
            # Nearest rank, measured end-to-end inside the ASGI process.
            pct = [round(latencies[math.ceil(p * n / 100) - 1], 2) for p in (50, 95, 99)]
            print(f"users={n} rps={n / duration:.2f} p50/p95/p99_ms={pct} peak_connections={peak}")
            assert not vectors.embeds and not github.called
            if latencies[-1] > 10000:
                pytest.fail("local latency exceeded ten seconds, stopping replay")
        burst = await asyncio.gather(*(fetch(51) for _ in range(20)))
        assert Counter(status for status, _ in burst) == {200: 12, 429: 8}
        assert not vectors.embeds and not github.called
    finally:
        event.remove(pg_engine.sync_engine, "checkout", on_checkout)
        await asyncio.gather(*(c.aclose() for c in clients.values()))
