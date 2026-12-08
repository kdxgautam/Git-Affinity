"""Embedding pipeline on real PostgreSQL + pgvector with a scripted provider."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator, Callable, Sequence

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import Settings
from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.embeddings.pipeline import EmbeddingPipeline
from git_affinity.errors import (
    EmbeddingRateLimitedError,
    EmbeddingTimeoutError,
)
from git_affinity.eval import harness as H
from git_affinity.schemas.embeddings import (
    EmbeddingRunStatus,
    EmbeddingVector,
    EmbedResponse,
    PreparedInput,
    Provider,
    Representation,
    SourceDocument,
    SpaceSpec,
    SubjectKind,
    sha256_text,
)
from tests.integration.db.embedding_builders import (
    embedding_store_for,
    key_for,
    seed_repositories,
)

pytestmark = pytest.mark.integration

DIM = 768


def vector_for(text_: str) -> list[float]:
    """Deterministic unit vector: bag-of-words hashed into 768 buckets."""
    v = [0.0] * DIM
    for word in text_.lower().split():
        v[int(hashlib.sha256(word.encode()).hexdigest(), 16) % DIM] += 1.0
    norm = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / norm for x in v]


class FakeProvider:
    def __init__(
        self,
        *,
        price: float = 1000.0,
        fail: Callable[[int], Exception | None] | None = None,
        delay: float = 0.0,
    ) -> None:
        self._space = SpaceSpec(
            provider=Provider.OPENAI,
            model_id="fake-embed",
            dimensions=DIM,
            format_version="f1",
            max_input_tokens=8192,
            price_per_mtok_usd=price,
        )
        self.calls: list[int] = []
        self.fail = fail
        self.delay = delay

    @property
    def space(self) -> SpaceSpec:
        return self._space

    @property
    def sdk_version(self) -> str:
        return "fake-1"

    @property
    def max_batch_size(self) -> int:
        return 2

    async def prepare_document(self, title: str, text_: str) -> PreparedInput:
        s = f"{title}\n\n{text_}"
        return PreparedInput(
            text=s,
            input_sha256=sha256_text(s),
            estimated_tokens=len(s.split()),
            original_tokens=len(s.split()),
            truncated=False,
        )

    async def prepare_query(self, query: str) -> PreparedInput:
        return PreparedInput(
            text=query,
            input_sha256=sha256_text("q:" + query),
            estimated_tokens=len(query.split()),
            original_tokens=len(query.split()),
            truncated=False,
        )

    async def embed(self, inputs: Sequence[PreparedInput]) -> EmbedResponse:
        self.calls.append(len(inputs))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail is not None:
            exc = self.fail(len(self.calls))
            if exc is not None:
                raise exc
        return EmbedResponse(
            vectors=[
                EmbeddingVector(values=vector_for(i.text), input_tokens=None, tokens_estimated=True)
                for i in inputs
            ],
            total_tokens=sum(i.estimated_tokens for i in inputs),
            model_version="fake-embed-v1",
            latency_ms=1.0,
            attempts=1,
        )

    async def aclose(self) -> None:
        return None


@pytest.fixture
async def estore(pg_engine: AsyncEngine) -> AsyncIterator[PostgresEmbeddingStore]:
    async with embedding_store_for(pg_engine) as store:
        yield store


def doc(
    rid: int,
    rep: Representation,
    idx: int,
    body: str,
    title: str | None = None,
    builder: str = "v1",
) -> SourceDocument:
    return SourceDocument(
        subject_kind=SubjectKind.CATALOG,
        subject_id=rid,
        builder_version=builder,
        representation=rep,
        chunk_index=idx,
        title=title or f"org/repo-{rid}",
        text=body,
        source_content_hash=key_for(rid),
    )


async def register(
    store: PostgresEmbeddingStore, rid: int, bodies: Sequence[str], title: str | None = None
) -> None:
    docs = [doc(rid, Representation.PROFILE, 0, bodies[0], title)]
    docs += [doc(rid, Representation.CHUNK, i, b, title) for i, b in enumerate(bodies[1:], 1)]
    await store.register_documents(SubjectKind.CATALOG, rid, "v1", docs)


async def ledger(engine: AsyncEngine) -> dict[str, int]:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(text("SELECT status, count(*) FROM spend_ledger GROUP BY 1"))
        ).all()
    return {r[0]: int(r[1]) for r in rows}


@pytest.fixture
def settings(make_settings: Callable[..., Settings]) -> Settings:
    return make_settings(
        embed_max_cost_usd_total=100.0, embed_max_cost_usd_per_run=100.0, embed_max_retries=2
    )


async def test_cache_resume_and_identical_inputs(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    await seed_repositories(pg_store, [1, 2, 3])
    shared = "shared readme section about databases and pooling"
    await register(estore, 1, ["profile one postgres pooler", shared])
    await register(estore, 2, ["profile two react ui", shared], title="org/repo-1")  # same title
    await register(estore, 3, ["profile three", shared])  # different title -> different input
    provider = FakeProvider()
    run = await EmbeddingPipeline(settings, provider, estore).run("v1", [1, 2, 3], scope="t")
    assert run.status is EmbeddingRunStatus.COMPLETED
    c = run.counters
    assert c.documents_in_scope == 6
    assert c.inputs_unique == 5  # repo 1 and 2 share the identical formatted chunk
    assert c.embedded == 5 and c.index_entries_activated == 6
    async with pg_engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM embedding_cache"))).scalar() == 5
    assert await ledger(pg_engine) == {"committed": 3}

    # Re-run: nothing left to embed, zero provider calls.
    again = FakeProvider()
    second = await EmbeddingPipeline(settings, again, estore).run("v1", [1, 2, 3], scope="t")
    assert again.calls == [] and second.counters.documents_in_scope == 0

    # Content change for repo 1's chunk: only the new input is embedded.
    await register(estore, 1, ["profile one postgres pooler", "a completely new section"])
    third_p = FakeProvider()
    third = await EmbeddingPipeline(settings, third_p, estore).run("v1", [1, 2, 3], scope="t")
    assert third_p.calls == [1] and third.counters.embedded == 1


async def test_budget_stop_is_partial_and_resumable(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    await seed_repositories(pg_store, [1, 2, 3, 4])
    for rid in (1, 2, 3, 4):
        await register(estore, rid, [f"profile {rid} " + "word " * 50])
    # price 1000 $/Mtok: each batch of 2 x ~53 tokens costs ~0.106 * 1.1 margin.
    tight = settings.model_copy(update={"embed_max_cost_usd_total": 0.15})
    provider = FakeProvider()
    pipe = EmbeddingPipeline(tight, provider, estore)
    pipe._semaphore = asyncio.Semaphore(1)
    run = await pipe.run("v1", None, scope="all")
    assert run.status is EmbeddingRunStatus.PARTIAL
    assert provider.calls == [2]
    resumed = await EmbeddingPipeline(settings, FakeProvider(), estore).run("v1", None, scope="all")
    assert resumed.status is EmbeddingRunStatus.COMPLETED and resumed.counters.embedded == 2


async def test_failed_attempt_accounting(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    await seed_repositories(pg_store, [1, 2])
    await register(estore, 1, ["alpha profile"])
    await register(estore, 2, ["beta profile"])

    def fail(call: int) -> Exception | None:
        return {
            1: EmbeddingRateLimitedError("429", status_code=429),
            2: EmbeddingTimeoutError("timeout"),
        }.get(call)

    provider = FakeProvider(fail=fail)
    run = await EmbeddingPipeline(settings, provider, estore).run("v1", None, scope="all")
    assert run.status is EmbeddingRunStatus.COMPLETED
    assert provider.calls == [2, 2, 2]
    assert run.counters.requests == 3 and run.counters.retries == 2
    # 429 rejected before processing -> released; timeout may be billed -> unknown.
    assert await ledger(pg_engine) == {"released": 1, "unknown": 1, "committed": 1}
    summary = await estore.spend_summary()
    assert summary["unknown"] > 0


async def test_cancellation_marks_unknown_and_resume_completes(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    await seed_repositories(pg_store, [1])
    await register(estore, 1, ["only profile"])
    provider = FakeProvider(delay=5)
    task = asyncio.create_task(
        EmbeddingPipeline(settings, provider, estore).run("v1", None, scope="all")
    )
    async with asyncio.timeout(5):
        while not provider.calls:  # noqa: ASYNC110 - bounded polling of a fake
            await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await ledger(pg_engine) == {"unknown": 1}
    async with pg_engine.connect() as conn:
        status = (await conn.execute(text("SELECT status FROM embedding_runs"))).scalar()
    assert status == "cancelled"
    resumed = await EmbeddingPipeline(settings, FakeProvider(), estore).run("v1", None, scope="all")
    assert resumed.counters.embedded == 1


async def test_rank_queries_isolated_and_repository_level(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
) -> None:
    await seed_repositories(pg_store, [1, 2])
    await register(estore, 1, ["postgres connection pooler", "pooler pooler postgres", "docs"])
    await register(estore, 2, ["react component library", "react hooks ui"])
    provider = FakeProvider()
    await EmbeddingPipeline(settings, provider, estore).run("v1", None, scope="all")
    queries = [H.EvalQuery(key="q1", text="postgres pooler")]
    vectors = await H.embed_queries(settings, provider, estore, ["postgres pooler"], scope="t")
    runs = await H.rank_queries(estore, provider.space.space_key, "v1", vectors, queries, [1, 2])
    for run in runs:
        ranked = [r for r, _ in run.rankings["q1"]]
        assert ranked[0] == 1 and sorted(ranked) == [1, 2]  # unique repositories only
    # Query vectors are cached: a second call makes no provider request.
    before = len(provider.calls)
    await H.embed_queries(settings, provider, estore, ["postgres pooler"], scope="t")
    assert len(provider.calls) == before


async def test_profile_only_run_and_incremental_new_repository(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
    pg_engine: AsyncEngine,
) -> None:
    await seed_repositories(pg_store, [1, 2])
    await register(estore, 1, ["profile one", "chunk one a", "chunk one b"])
    await register(estore, 2, ["profile two", "chunk two a"])
    provider = FakeProvider()
    profile_only = [Representation.PROFILE]
    pipe = EmbeddingPipeline(settings, provider, estore)
    plan = await pipe.plan("v1", None, representations=profile_only)
    assert plan.to_embed == 2
    run = await pipe.run("v1", None, scope="all", representations=profile_only)
    assert run.counters.embedded == 2 and sum(provider.calls) == 2
    async with pg_engine.connect() as conn:
        reps = (
            await conn.execute(
                text("SELECT representation, count(*) FROM embedding_index_entries GROUP BY 1")
            )
        ).all()
    assert dict(reps) == {"profile": 2}  # no chunk vectors generated

    # A repository ingested later is picked up by the next incremental run only.
    await seed_repositories(pg_store, [3])
    await register(estore, 3, ["profile three", "chunk three"])
    later = FakeProvider()
    again = await EmbeddingPipeline(settings, later, estore).run(
        "v1", None, scope="all", representations=profile_only
    )
    assert again.counters.embedded == 1 and later.calls == [1]


async def test_batched_query_vectors(estore: PostgresEmbeddingStore) -> None:
    space = FakeProvider().space
    await estore.ensure_space(space)
    rows = [(f"{i:064x}", f"q{i}", vector_for(f"q{i}"), None) for i in range(3)]
    await estore.put_query_vectors(space.space_key, rows)
    await estore.put_query_vectors(space.space_key, rows)  # insert-once
    got = await estore.get_query_vectors(space.space_key, [r[0] for r in rows] + ["f" * 64])
    assert set(got) == {r[0] for r in rows}
    assert await estore.get_query_vectors(space.space_key, []) == {}


async def test_cache_only_run_indexes_hits_and_makes_no_requests(
    settings: Settings,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
) -> None:
    await seed_repositories(pg_store, [1, 2])
    await register(estore, 1, ["profile one"])
    await register(estore, 2, ["profile two"])
    await EmbeddingPipeline(settings, FakeProvider(), estore).run(
        "v1", [1], scope="t", representations=[Representation.PROFILE]
    )
    # Re-register 1 with identical text but a new document row (simulates a key change).
    async with estore.engine.begin() as conn:
        await conn.execute(text("UPDATE embedding_index_entries SET is_active = false"))
    none = FakeProvider()
    run = await EmbeddingPipeline(settings, none, estore).run(
        "v1", None, scope="t", representations=[Representation.PROFILE], cache_only=True
    )
    assert none.calls == []  # cache-only never calls the provider
    assert run.counters.index_entries_activated == 1 and run.counters.embedded == 0
