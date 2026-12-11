"""Durable enrichment jobs: dedup, bounded batches, lock contention, daily cap."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.recommend import jobs
from git_affinity.recommend.profile import ExternalStats, RepoRef

pytestmark = pytest.mark.integration


def refs(n: int) -> list[RepoRef]:
    return [RepoRef(i, f"o/r{i}", "starred", None, None, ("cli",)) for i in range(1, n + 1)]


class Embed:
    def __init__(self, fail: set[int] | None = None, delay: float = 0.0) -> None:
        self.calls: list[list[int]] = []
        self.fail, self.delay = fail or set(), delay

    async def __call__(self, take: list[RepoRef]) -> tuple[dict[int, list[float]], Any]:
        self.calls.append([r.github_id for r in take])
        await asyncio.sleep(self.delay)
        return {r.github_id: [1.0] for r in take if r.github_id not in self.fail}, ExternalStats()


async def test_job_lifecycle_dedup_and_batches(pg_engine: AsyncEngine) -> None:
    st = await jobs.ensure_job(pg_engine, "User", refs(8))
    assert st["state"] == "queued" and st["total"] == 8
    again = await jobs.ensure_job(pg_engine, "user", refs(3))  # concurrent request: shared
    assert again["total"] == 8
    emb = Embed(fail={7})
    s1 = await jobs.advance(pg_engine, "user", emb, batch=5)
    assert s1["state"] == "running" and s1["done"] == 5 and emb.calls == [[1, 2, 3, 4, 5]]
    s2 = await jobs.advance(pg_engine, "user", emb, batch=5)
    assert s2["state"] == "done" and s2["done"] == 7 and s2["failed"] == 1
    assert await jobs.queued_logins(pg_engine) == []
    s3 = await jobs.advance(pg_engine, "user", emb, batch=5)  # nothing left: no work
    assert len(emb.calls) == 2 and s3["state"] == "done"
    s4 = await jobs.ensure_job(pg_engine, "user", refs(2))  # new work after completion
    assert s4["state"] == "queued" and s4["total"] == 2


async def test_concurrent_advance_is_deduplicated(pg_engine: AsyncEngine) -> None:
    await jobs.ensure_job(pg_engine, "busy", refs(12))
    emb = Embed(delay=0.3)
    await asyncio.gather(*(jobs.advance(pg_engine, "busy", emb, batch=4) for _ in range(3)))
    assert len(emb.calls) == 1  # only the lock holder worked; the others returned status
    assert (await jobs.job_status(pg_engine, "busy"))["done"] == 4


async def test_daily_cap_stops_the_job(pg_engine: AsyncEngine) -> None:
    await jobs.ensure_job(pg_engine, "capped", refs(3))
    emb = Embed()
    st = await jobs.advance(pg_engine, "capped", emb, batch=3, daily_cap_usd=0.0)
    assert st["state"] == "failed" and "daily" in (st["error"] or "") and emb.calls == []
    assert await jobs.daily_spend(pg_engine) == 0.0
