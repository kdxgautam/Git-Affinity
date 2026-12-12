import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy.exc import TimeoutError as PoolTimeout

from git_affinity.api import app as api
from git_affinity.search import sources


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    engine = MagicMock()
    engine.pool.checkedout.return_value = 1
    monkeypatch.setitem(api.state, "engine", engine)
    monkeypatch.setitem(api.state, "locks", {})
    monkeypatch.setitem(api.state, "stats", (0, None))
    monkeypatch.setitem(api.state, "popular", {})
    monkeypatch.setitem(api.state, "ready", (0, False))
    monkeypatch.setattr(api, "limits", api._Limits())
    return engine


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://test")


async def test_readiness_is_bounded_and_liveness_independent(
    engine: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    conn = engine.connect.return_value.__aenter__.return_value
    conn.execute = AsyncMock(side_effect=TimeoutError("private detail"))
    async with client() as c:
        assert (await c.get("/api/health")).status_code == 200
        engine.connect.assert_not_called()
        responses = await asyncio.gather(*(c.get("/api/ready") for _ in range(12)))
        assert all(
            r.status_code == 503 and r.json() == {"status": "unavailable"} for r in responses
        )
        assert "private detail" not in caplog.text
        conn.execute.assert_awaited_once()
        api.state["ready"] = (0, False)
        conn.execute.side_effect = None
        assert (await c.get("/api/ready")).status_code == 200
        assert conn.execute.await_count == 2


async def test_cache_miss_burst(engine: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    async def load(*args: object) -> dict[str, int]:
        await asyncio.sleep(0)
        return {"repositories": 1}

    stats = AsyncMock(side_effect=load)
    popular = AsyncMock(return_value=[])
    monkeypatch.setattr(sources, "catalogue_stats", stats)
    monkeypatch.setattr(api, "_popular_cards", popular)
    async with client() as c:
        for path in ["/api/stats", "/api/popular?language=rust"]:
            responses = await asyncio.gather(*(c.get(path) for _ in range(12)))
            assert all(r.status_code == 200 for r in responses)
        await c.get("/api/popular?language=Python")
    stats.assert_awaited_once_with(engine)
    assert popular.await_count == 2


async def test_pool_pressure_and_safe_logging(
    engine: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        sources, "catalogue_stats", AsyncMock(side_effect=PoolTimeout("private detail"))
    )
    caplog.set_level(logging.INFO, logger="git_affinity.api")
    async with client() as c:
        response = await c.get(
            "/api/stats?q=private-query", headers={"cookie": "session=private-cookie"}
        )
        assert response.status_code == 503 and response.headers["Retry-After"] == "5"
        assert "private detail" not in response.text
        assert (await c.get("/api/repositories/invalid-id/contributing")).status_code == 422
    events = [getattr(r, "ctx", {}) for r in caplog.records if r.getMessage() == "api request"]
    assert [e["status"] for e in events] == [503, 422]
    assert events[1]["route"] == "/api/repositories/{repository_id}/contributing"
    assert events[1]["active_at_start"] == 1 and events[0]["pool_checked_out"] == 1
    assert "private" not in str(events) and "invalid-id" not in str(events)
