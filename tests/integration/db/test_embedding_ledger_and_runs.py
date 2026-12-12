"""Budget ledger (concurrency, limits, settlement), embedding runs, request log, space lock."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.engine import create_engine
from git_affinity.errors import RunNotFoundError, RunNotResumableError, SpendLimitExceededError
from git_affinity.schemas.embeddings import (
    EmbeddingRunCounters,
    EmbeddingRunStatus,
    LedgerStatus,
)
from tests.integration.db.builders import fetch_all, fetch_one
from tests.integration.db.embedding_builders import GEMINI, OPENAI, embedding_store_for

pytestmark = pytest.mark.integration

SPACE = GEMINI.space_key


@pytest.fixture
async def store(pg_engine: AsyncEngine) -> AsyncIterator[PostgresEmbeddingStore]:
    async with embedding_store_for(pg_engine) as s:
        await s.ensure_space(GEMINI, builder_versions=())
        await s.ensure_space(OPENAI, builder_versions=())
        yield s


@pytest.fixture
async def run_a(store: PostgresEmbeddingStore) -> UUID:
    return (await store.create_embedding_run(SPACE, "v1", "subset", {})).id


@pytest.fixture
async def run_b(store: PostgresEmbeddingStore) -> UUID:
    return (await store.create_embedding_run(OPENAI.space_key, "v1", "subset", {})).id


# --- ledger ---------------------------------------------------------------------------


async def test_concurrent_reservations_never_exceed_the_total_limit(
    store: PostgresEmbeddingStore, run_a: UUID, run_b: UUID, pg_url: str
) -> None:
    engines = [create_engine(pg_url, pool_size=1) for _ in range(20)]
    try:
        stores = [PostgresEmbeddingStore(engine) for engine in engines]

        async def attempt(i: int) -> bool:
            run, space = (run_a, SPACE) if i % 2 else (run_b, OPENAI.space_key)
            try:
                await stores[i].reserve_spend(
                    run, space, 0.30, run_limit_usd=100.0, total_limit_usd=5.0
                )
            except SpendLimitExceededError:
                return False
            return True

        results = await asyncio.gather(*(attempt(i) for i in range(20)))
    finally:
        await asyncio.gather(*(engine.dispose() for engine in engines))
    assert sum(results) == 16  # 16 x 0.30 = 4.80 <= 5.00 < 17 x 0.30
    summary = await store.spend_summary()
    assert summary["reserved"] == pytest.approx(4.80)
    assert summary["total_counted"] <= 5.0


async def test_per_run_limit(store: PostgresEmbeddingStore, run_a: UUID, run_b: UUID) -> None:
    limits = {"run_limit_usd": 1.0, "total_limit_usd": 10.0}
    await store.reserve_spend(run_a, SPACE, 0.4, **limits)
    await store.reserve_spend(run_a, SPACE, 0.4, **limits)
    with pytest.raises(SpendLimitExceededError, match="per-run"):
        await store.reserve_spend(run_a, SPACE, 0.4, **limits)
    # Another run has its own per-run budget (the total is shared).
    await store.reserve_spend(run_b, OPENAI.space_key, 0.9, **limits)
    with pytest.raises(SpendLimitExceededError, match="total"):
        await store.reserve_spend(
            run_b, OPENAI.space_key, 0.05, run_limit_usd=1.0, total_limit_usd=1.7
        )


async def test_settlement_rules_and_what_counts_as_spent(
    store: PostgresEmbeddingStore, run_a: UUID
) -> None:
    limits = {"run_limit_usd": 10.0, "total_limit_usd": 1.0}
    unknown = await store.reserve_spend(run_a, SPACE, 0.5, **limits)
    await store.settle_spend(unknown, LedgerStatus.UNKNOWN)
    with pytest.raises(SpendLimitExceededError):  # unknown counts at its estimate
        await store.reserve_spend(run_a, SPACE, 0.6, **limits)

    committed = await store.reserve_spend(run_a, SPACE, 0.4, **limits)
    await store.settle_spend(committed, LedgerStatus.COMMITTED, actual_usd=0.1, tokens=500)
    released = await store.reserve_spend(run_a, SPACE, 0.4, **limits)  # 0.5 + 0.1 + 0.4
    await store.settle_spend(released, LedgerStatus.RELEASED)
    await store.reserve_spend(run_a, SPACE, 0.35, **limits)  # released frees its estimate

    assert await store.spend_summary() == pytest.approx(
        {
            "committed": 0.1,
            "reserved": 0.35,
            "unknown": 0.5,
            "released_count": 1.0,
            "total_counted": 0.95,
        }
    )
    row = await fetch_one(
        store.engine, "SELECT tokens, settled_at FROM spend_ledger WHERE id = :i", i=committed
    )
    assert row["tokens"] == 500 and row["settled_at"] is not None

    with pytest.raises(ValueError, match="actual_usd"):
        await store.settle_spend(released, LedgerStatus.COMMITTED)
    with pytest.raises(ValueError, match="already settled"):
        await store.settle_spend(committed, LedgerStatus.RELEASED)
    with pytest.raises(ValueError, match="reserved"):
        await store.settle_spend(unknown, LedgerStatus.RESERVED)
    with pytest.raises(ValueError, match="does not exist"):
        await store.settle_spend(999_999, LedgerStatus.UNKNOWN)
    # A late response for an entry already marked unknown can still be committed.
    await store.settle_spend(unknown, LedgerStatus.COMMITTED, actual_usd=0.2)
    assert (await store.spend_summary())["unknown"] == 0.0
    with pytest.raises(ValueError, match="estimated_usd"):
        await store.reserve_spend(run_a, SPACE, -1.0, **limits)


async def test_tiny_estimates_are_rounded_up_not_to_zero(
    store: PostgresEmbeddingStore, run_a: UUID
) -> None:
    ledger_id = await store.reserve_spend(
        run_a, SPACE, 2e-9, run_limit_usd=1.0, total_limit_usd=1.0
    )
    row = await fetch_one(
        store.engine, "SELECT estimated_usd FROM spend_ledger WHERE id = :i", i=ledger_id
    )
    assert float(row["estimated_usd"]) == pytest.approx(1e-8)


async def test_expire_stale_reservations(store: PostgresEmbeddingStore, run_a: UUID) -> None:
    limits = {"run_limit_usd": 10.0, "total_limit_usd": 10.0}
    stale = await store.reserve_spend(run_a, SPACE, 0.25, **limits)
    fresh = await store.reserve_spend(run_a, SPACE, 0.5, **limits)
    async with store.engine.begin() as conn:
        await conn.execute(
            text("UPDATE spend_ledger SET created_at = now() - interval '1 hour' WHERE id = :i"),
            {"i": stale},
        )
    assert await store.expire_stale_reservations(600) == 1
    assert await store.expire_stale_reservations(600) == 0
    rows = await fetch_all(store.engine, "SELECT id, status FROM spend_ledger ORDER BY id")
    assert [(r["id"], r["status"]) for r in rows] == [(stale, "unknown"), (fresh, "reserved")]
    summary = await store.spend_summary()
    assert summary["unknown"] == pytest.approx(0.25)
    assert summary["total_counted"] == pytest.approx(0.75)


# --- runs / request log -------------------------------------------------------------------


async def test_embedding_run_round_trip(store: PostgresEmbeddingStore) -> None:
    params: dict[str, object] = {"scope": "subset", "git_commit": "abc123", "limit": 150}
    run = await store.create_embedding_run(SPACE, "v1", "subset:m2-150", params)
    assert run.status is EmbeddingRunStatus.RUNNING
    assert run.counters == EmbeddingRunCounters()
    assert run.started_at.tzinfo is not None and run.completed_at is None

    counters = EmbeddingRunCounters(
        documents_in_scope=10,
        embedded=8,
        cache_hits=2,
        requests=3,
        input_tokens=1234,
        cost_usd=0.000247,
        latencies_ms=[10.0, 20.0, 30.0, 40.0],
    )
    failures: list[dict[str, object]] = [
        {"error_type": "EmbeddingTimeoutError", "at": datetime(2026, 1, 1, tzinfo=UTC)}
    ]
    await store.update_embedding_run(
        run.id,
        status=EmbeddingRunStatus.COMPLETED,
        counters=counters,
        failures=failures,
        completed=True,
    )
    fetched = await store.get_embedding_run(run.id)
    assert fetched is not None
    assert fetched.status is EmbeddingRunStatus.COMPLETED
    assert fetched.counters == counters
    assert fetched.completed_at is not None
    row = await fetch_one(store.engine, "SELECT * FROM embedding_runs WHERE id = :i", i=run.id)
    assert row["latency_p50_ms"] == pytest.approx(25.0)
    assert row["latency_p95_ms"] == pytest.approx(38.5)
    assert float(row["cost_usd"]) == pytest.approx(0.000247)
    assert row["git_commit"] == "abc123"
    assert row["params"] == params
    assert row["failure_summary"] == [
        {"error_type": "EmbeddingTimeoutError", "at": "2026-01-01 00:00:00+00:00"}
    ]
    with pytest.raises(RunNotFoundError):
        await store.update_embedding_run(uuid4(), status=EmbeddingRunStatus.FAILED)


async def test_log_request(store: PostgresEmbeddingStore, run_a: UUID) -> None:
    ledger_id = await store.reserve_spend(
        run_a, SPACE, 0.01, run_limit_usd=1.0, total_limit_usd=1.0
    )
    await store.log_request(
        run_a,
        SPACE,
        n_inputs=32,
        input_tokens=4096,
        tokens_estimated=True,
        cost_usd=0.00082,
        latency_ms=812.5,
        attempts=2,
        status="ok",
        error_type=None,
        sdk_version="google-genai 1.0",
        model_version="gemini-embedding-2",
        ledger_id=ledger_id,
    )
    row = await fetch_one(store.engine, "SELECT * FROM embedding_requests")
    assert row["run_id"] == run_a and row["ledger_id"] == ledger_id
    assert (row["n_inputs"], row["input_tokens"], row["attempts"]) == (32, 4096, 2)
    assert row["tokens_estimated"] is True and float(row["cost_usd"]) == pytest.approx(0.00082)


# --- space lock ---------------------------------------------------------------------------


async def test_space_lock_is_exclusive_per_space(
    store: PostgresEmbeddingStore, second_engine: AsyncEngine
) -> None:
    other = PostgresEmbeddingStore(second_engine)
    async with store.space_lock(SPACE):
        with pytest.raises(RunNotResumableError):
            async with other.space_lock(SPACE):
                pass
        async with other.space_lock(OPENAI.space_key):  # different space: independent
            pass
    async with other.space_lock(SPACE):  # released on exit
        pass


async def test_daily_scope_limit_is_atomic(store: PostgresEmbeddingStore, run_a: UUID) -> None:
    limits = dict(run_limit_usd=2.0, total_limit_usd=5.0, daily_scope_limit_usd=0.5)
    await store.reserve_spend(run_a, SPACE, 0.5, **limits)
    runs = [
        await store.create_embedding_run(SPACE, "v1", "recommend-external", {}) for _ in range(2)
    ]
    results = await asyncio.gather(
        *(store.reserve_spend(run.id, SPACE, 0.3, **limits) for run in runs),
        return_exceptions=True,
    )
    assert sum(isinstance(x, int) for x in results) == 1
    assert sum(isinstance(x, SpendLimitExceededError) for x in results) == 1
