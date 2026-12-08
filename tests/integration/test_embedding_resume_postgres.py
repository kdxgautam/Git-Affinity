"""Interruption-safe production embedding (M2 completion): small workloads, mocked
providers, real PostgreSQL."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, cast

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.cli.m2 import fresh_subjects
from git_affinity.config import Settings
from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.embeddings.pipeline import EmbeddingPipeline
from git_affinity.embeddings.tokens import DurableTokenCounter, GeminiTokenCounter
from git_affinity.errors import EmbeddingTimeoutError, PersistenceError
from git_affinity.schemas.embeddings import EmbeddingRunStatus, Representation
from tests.integration.db.embedding_builders import embedding_store_for, seed_repositories
from tests.integration.test_embedding_pipeline_postgres import FakeProvider, ledger, register

pytestmark = pytest.mark.integration
PROFILE = [Representation.PROFILE]


@pytest.fixture
async def estore(pg_engine: AsyncEngine) -> AsyncIterator[PostgresEmbeddingStore]:
    async with embedding_store_for(pg_engine) as store:
        yield store


@pytest.fixture
def settings(make_settings: Callable[..., Settings]) -> Settings:
    return make_settings(
        embed_max_cost_usd_total=100.0,
        embed_max_cost_usd_per_run=100.0,
        embed_max_retries=5,
        embed_openai_concurrency=1,
    )


async def _active(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(
            (
                await conn.execute(
                    text("SELECT count(*) FROM embedding_index_entries WHERE is_active")
                )
            ).scalar_one()
        )


async def test_interrupted_run_keeps_completed_batches_and_resume_skips_them(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    ids = list(range(1, 7))
    await seed_repositories(pg_store, ids)
    for rid in ids:
        await register(estore, rid, [f"profile {rid} words"])
    slow = FakeProvider(delay=0.3)  # batch size 2 -> 3 batches, concurrency 1
    task = asyncio.create_task(
        EmbeddingPipeline(settings, slow, estore).run(
            "v1", None, scope="t", representations=PROFILE
        )
    )
    async with asyncio.timeout(10):
        while await _active(pg_engine) < 2:  # noqa: ASYNC110 - bounded poll
            await asyncio.sleep(0.02)
    task.cancel()  # simulated terminal / connection interruption mid-run
    with pytest.raises(asyncio.CancelledError):
        await task
    done = await _active(pg_engine)
    assert 2 <= done < 6  # completed batches were persisted immediately

    resumed = FakeProvider()
    run = await EmbeddingPipeline(settings, resumed, estore).run(
        "v1", None, scope="t", representations=PROFILE
    )
    assert run.status is EmbeddingRunStatus.COMPLETED
    assert sum(resumed.calls) == 6 - done  # only the outstanding work is requested
    assert await _active(pg_engine) == 6
    states = await ledger(pg_engine)
    assert states.get("reserved", 0) == 0  # every reservation settled
    # Second rerun: nothing outstanding, no paid requests.
    again = FakeProvider()
    await EmbeddingPipeline(settings, again, estore).run(
        "v1", None, scope="t", representations=PROFILE
    )
    assert again.calls == []


async def test_ambiguous_outcomes_do_not_repeat_paid_requests_unboundedly(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    await seed_repositories(pg_store, [1])
    await register(estore, 1, ["only profile"])
    flaky = FakeProvider(fail=lambda call: EmbeddingTimeoutError("timeout"))
    run = await EmbeddingPipeline(settings, flaky, estore).run(
        "v1", None, scope="t", representations=PROFILE
    )
    # 1 attempt + EMBED_MAX_AMBIGUOUS_RETRIES (1) despite EMBED_MAX_RETRIES=5.
    assert flaky.calls == [1, 1]
    assert run.status is EmbeddingRunStatus.FAILED
    assert await ledger(pg_engine) == {"unknown": 2}  # counted as spent, never lost
    assert await _active(pg_engine) == 0  # still outstanding for a later run


class FlakyStore:
    """Proxy that fails `store_vectors_and_index` once with a transient DB error."""

    def __init__(self, inner: PostgresEmbeddingStore) -> None:
        self._inner = inner
        self.failures = 1

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def store_vectors_and_index(self, *args: Any, **kwargs: Any) -> int:
        if self.failures:
            self.failures -= 1
            raise PersistenceError("store_vectors_and_index failed: connection reset")
        return await self._inner.store_vectors_and_index(*args, **kwargs)


async def test_transient_db_failure_is_retried_without_new_paid_request(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    await seed_repositories(pg_store, [1, 2])
    await register(estore, 1, ["profile one"])
    await register(estore, 2, ["profile two"])
    provider = FakeProvider()
    store = FlakyStore(estore)
    run = await EmbeddingPipeline(settings, provider, cast(Any, store)).run(
        "v1", None, scope="t", representations=PROFILE
    )
    assert run.status is EmbeddingRunStatus.COMPLETED
    assert provider.calls == [2]  # the DB write was retried, the provider was not
    assert store.failures == 0 and await _active(pg_engine) == 2
    assert await ledger(pg_engine) == {"committed": 1}


class SlowSettleStore:
    """Proxy whose `settle_spend` is slow and signals once vectors are persisted, so a
    cancellation can be delivered deterministically between persist and settle."""

    def __init__(self, inner: PostgresEmbeddingStore) -> None:
        self._inner = inner
        self.persisted = asyncio.Event()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def store_vectors_and_index(self, *args: Any, **kwargs: Any) -> int:
        n = await self._inner.store_vectors_and_index(*args, **kwargs)
        self.persisted.set()
        return n

    async def settle_spend(self, *args: Any, **kwargs: Any) -> None:
        await asyncio.sleep(0.2)
        await self._inner.settle_spend(*args, **kwargs)


@pytest.mark.parametrize("cancel_during", ["settle", "persist_return"])
async def test_cancellation_after_persist_still_settles_the_reservation(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
    cancel_during: str,
) -> None:
    """Root cause of the former intermittent failure of
    test_interrupted_run_keeps_completed_batches_and_resume_skips_them: a cancel that
    lands after the vectors commit but before `settle_spend` left the reservation of a
    stored, paid batch `reserved`."""
    await seed_repositories(pg_store, [1, 2])
    await register(estore, 1, ["profile one"])
    await register(estore, 2, ["profile two"])
    store = SlowSettleStore(estore)
    task = asyncio.create_task(
        EmbeddingPipeline(settings, FakeProvider(), cast(Any, store)).run(
            "v1", None, scope="t", representations=PROFILE
        )
    )
    async with asyncio.timeout(10):
        await store.persisted.wait()
    if cancel_during == "settle":
        await asyncio.sleep(0.05)  # inside the slow settle
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _active(pg_engine) == 2
    assert await ledger(pg_engine) == {"committed": 1}


class SlowReserveStore:
    """Proxy whose `reserve_spend` commits the reservation, signals, then stalls, so a
    cancel lands after the ledger row exists but before its id reaches the pipeline."""

    def __init__(self, inner: PostgresEmbeddingStore) -> None:
        self._inner = inner
        self.reserved = asyncio.Event()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def reserve_spend(self, *args: Any, **kwargs: Any) -> int:
        lid = await self._inner.reserve_spend(*args, **kwargs)
        self.reserved.set()
        await asyncio.sleep(0.2)
        return lid


async def test_cancellation_during_reserve_releases_the_reservation(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    """The second root cause of the same intermittent failure: no provider call was
    made, so the orphaned reservation must be released, not left `reserved`."""
    await seed_repositories(pg_store, [1])
    await register(estore, 1, ["profile one"])
    store = SlowReserveStore(estore)
    provider = FakeProvider()
    task = asyncio.create_task(
        EmbeddingPipeline(settings, provider, cast(Any, store)).run(
            "v1", None, scope="t", representations=PROFILE
        )
    )
    async with asyncio.timeout(10):
        await store.reserved.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert provider.calls == []
    assert await ledger(pg_engine) == {"released": 1}


class _CountingInner:
    def __init__(self) -> None:
        self.calls = 0

    def needs_exact(self, text_: str) -> bool:
        return len(text_) > 10

    async def count_with_exactness(self, text_: str) -> tuple[int, bool]:
        self.calls += 1
        return len(text_), True


async def test_token_counts_are_durable_across_restarts(estore: PostgresEmbeddingStore) -> None:
    inner = _CountingInner()
    first = DurableTokenCounter(cast(GeminiTokenCounter, inner), estore, "k", flush_every=2)
    texts = ["a long text number one", "a long text number two", "a long text number 3"]
    for t in texts:
        await first.count(t)
    assert inner.calls == 3
    # Interrupted before an explicit flush: two of three were flushed (flush_every=2).
    restarted_inner = _CountingInner()
    second = DurableTokenCounter(cast(GeminiTokenCounter, restarted_inner), estore, "k")
    second._memo.update(await estore.load_token_counts("k"))
    for t in texts:
        await second.count(t)
    assert restarted_inner.calls == 1  # only the unflushed one is recounted
    await second.flush()
    assert len(await estore.load_token_counts("k")) == 3
    assert await second.count("short") == 5  # cheap texts bypass the cache


async def test_cpu_heavy_fallback_counting_does_not_block_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import git_affinity.embeddings.tokens as tokens_mod

    class AlwaysFails:
        class aio:
            class models:
                @staticmethod
                async def count_tokens(**_: Any) -> Any:
                    raise RuntimeError("not enabled")

    def mapper(exc: Exception) -> Any:
        from git_affinity.errors import EmbeddingTransientError

        return EmbeddingTransientError("count failed", status_code=400)

    monkeypatch.setattr(tokens_mod, "COUNT_TOKENS_BACKOFF_SECONDS", 0.0)
    counter = GeminiTokenCounter(
        cast(Any, AlwaysFails()), "m", exact_above_tokens=100, error_mapper=mapper
    )
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    t = asyncio.create_task(ticker())
    text_ = "lorem ipsum dolor sit amet consectetur " * 60_000  # ~2.4 MB
    start = time.perf_counter()
    tokens, exact = await counter.count_with_exactness(text_)
    elapsed = time.perf_counter() - start
    t.cancel()
    assert tokens > 0 and exact is False
    # The heartbeat-like ticker kept running while tiktoken counted in a thread.
    assert ticks >= max(1, int(elapsed / 0.01) // 4)


async def test_registration_resume_skips_current_subjects(
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    await seed_repositories(pg_store, [1, 2, 3])
    await register(estore, 1, ["profile one"])
    await register(estore, 2, ["profile two"])
    assert await fresh_subjects(pg_engine, "v1") == {1, 2}  # 3 never registered
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE repositories SET primary_language = 'Rust' WHERE github_id = 2")
        )
    assert await fresh_subjects(pg_engine, "v1") == {1}  # 2 changed: must be rebuilt
