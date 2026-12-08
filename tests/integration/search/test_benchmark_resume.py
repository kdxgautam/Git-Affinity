"""The M3 benchmark persists every measurement and resumes without redoing work."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.search import benchmark as B
from git_affinity.search.refresh import refresh_lexical
from tests.integration.search.builders import (
    Repo,
    axis_vector,
    execute,
    index_profile,
    seed,
    service,
)

pytestmark = pytest.mark.integration
SPACE = "gemini-embedding-2:768:f1"
QUERIES = [
    {"key": "q1", "text": "repo one", "kind": "name"},
    {"key": "q2", "text": "acme/repo-2", "kind": "name"},
]


@pytest.fixture
async def catalogue(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore, estore: PostgresEmbeddingStore
) -> None:
    repos = [Repo(i, f"repo-{i}", language="Go" if i % 2 else "Python") for i in range(1, 9)]
    await seed(pg_store, repos)
    run = await estore.create_embedding_run(SPACE, "v1", "t", {})
    for r in repos:
        await index_profile(estore, run.id, r, axis_vector({0: 1.0, r.id: 0.05 * r.id}))
    await refresh_lexical(pg_engine)
    await execute(
        pg_engine,
        "INSERT INTO embedding_subsets (name, repository_id) "
        "SELECT 'prod-bench', github_id FROM repositories",
    )


def plan(name: str) -> B.BenchmarkPlan:
    return B.BenchmarkPlan(
        run_name=name,
        manifest="prod-bench",
        queries=QUERIES,
        query_set_name="t",
        query_set_sha256="x" * 64,
        repeats=1,
        explain_queries=1,
        measure_embedding=True,
    )


async def _count(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(
            (
                await conn.execute(text("SELECT count(*) FROM search_benchmark_measurements"))
            ).scalar_one()
        )


@pytest.mark.usefixtures("catalogue")
async def test_benchmark_resumes_and_records_everything(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    vectors = {q["text"]: axis_vector({0: 1.0}) for q in QUERIES}
    svc = service(pg_engine, vectors)
    calls: list[str] = []

    async def probe(q: str) -> dict[str, Any]:
        calls.append(q)
        return {"latency_ms": 12.0, "cost_usd": 0.0}

    # Interrupt after the first latency variant: make the 2nd variant's search fail.
    real_search = svc.search
    state = {"n": 0}

    async def flaky(*args: Any, **kw: Any) -> Any:
        if kw.get("sources") and kw["sources"][0].value == "lexical" and state["n"] == 0:
            state["n"] = 1
            raise ConnectionResetError("simulated connection loss")
        return await real_search(*args, **kw)

    monkeypatch.setattr(svc, "search", flaky)
    with pytest.raises(ConnectionResetError):
        await B.run_benchmark(plan("b1"), pg_engine, svc, embed_latency=probe, log=lambda *_: None)
    partial = await _count(pg_engine)
    assert partial > 0
    assert calls == ["repo one", "acme/repo-2"]

    summary = await B.run_benchmark(
        plan("b1"), pg_engine, svc, embed_latency=probe, log=lambda *_: None
    )
    assert calls == ["repo one", "acme/repo-2"]  # embedding probes not repeated on resume
    total = await _count(pg_engine)
    # baseline + 2 embed + 5 variants x 3 filters x 2 queries
    # + 3 filters x 2 k x 3 ef_search x 2 queries + 5 variants x 3 filters x 1 plan query
    assert total == 1 + 2 + 30 + 36 + 15
    ann = summary["ann_recall_vs_exact"]
    assert set(ann) == {
        f"{f}@{k}|ef{e}" for f in B.filter_sets("m") for k in (10, 50) for e in (40, 100, 200)
    }
    assert ann["unfiltered@10|ef40"]["mean"] == 1.0
    assert ann["unfiltered@10|ef40"]["queries_below_1"] == 0
    assert ann["unfiltered@50|ef40"]["effective_ef"] == [50]  # ef is raised to the page depth
    assert summary["latency"]["lexical|unfiltered"]["low_confidence"] == {
        "cold": True,
        "warm": True,
    }
    lat = summary["latency"]["exact_name|unfiltered"]
    assert lat["queries"] == 2 and lat["empty_rate"] == 0.5  # "repo one" is not a name
    sem = summary["plans"]["semantic_hnsw|unfiltered"]
    assert any(i.startswith("ix_eie_hnsw_") for i in sem["indexes"])
    assert summary["plans"]["lexical|unfiltered"]["indexes"]  # GIN used
    # A different configuration under the same name is refused.
    other = plan("b1")
    other.repeats = 2
    with pytest.raises(ValueError, match="different configuration"):
        await B.run_benchmark(other, pg_engine, svc, embed_latency=probe, log=lambda *_: None)


@pytest.mark.parametrize("ok", [True, False])
async def test_embedding_latency_probe_closes_its_run(
    pg_engine: AsyncEngine, estore: PostgresEmbeddingStore, ok: bool
) -> None:
    from git_affinity.cli.search import _embed_latency_probe
    from git_affinity.config import Settings
    from tests.integration.test_embedding_pipeline_postgres import FakeProvider

    provider = FakeProvider(price=0.15)
    await estore.ensure_space(provider.space)
    settings = Settings(embed_max_cost_usd_total=1.0)
    probe, finish = _embed_latency_probe(settings, pg_engine, provider, 0.01)
    out = await probe("voice agents")
    assert out["latency_ms"] is not None and out["cost_usd"] > 0
    await probe("rust database")
    await finish(ok)
    async with pg_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT status, completed_at, counters FROM embedding_runs "
                    "WHERE scope = 'benchmark-embed-latency'"
                )
            )
        ).one()
    assert row.status == ("completed" if ok else "failed")
    assert row.completed_at is not None
    assert row.counters["embedded"] == 2 and len(row.counters["latencies_ms"]) == 2


@pytest.mark.usefixtures("catalogue")
async def test_selectivity_study_counts_candidates_and_resumes(pg_engine: AsyncEngine) -> None:
    from git_affinity.search.selectivity import run_selectivity, selectivity_filters

    vectors = {q["text"]: axis_vector({0: 1.0}) for q in QUERIES}
    svc = service(pg_engine, vectors)
    kw: dict[str, Any] = {
        "manifest": "prod-bench",
        "queries": QUERIES,
        "query_set_sha256": "x" * 64,
        "repeats": 1,
        "plan_queries": 1,
        "log": lambda *_: None,
    }
    summary = await run_selectivity(pg_engine, svc, "s1", **kw)
    f = summary["filters"]
    assert set(f) == set(selectivity_filters("m"))
    assert f["unfiltered"]["candidates"] == 8 and f["lang_go"]["candidates"] == 4
    assert f["lang_swift"]["candidates"] == 0 and f["lang_swift"]["recall_mean"] is None
    assert f["unfiltered"]["recall_mean"] == 1.0
    assert f["unfiltered"]["hnsw_index_used_in_plans"] == "1/1"
    before = await _count(pg_engine)
    again = await run_selectivity(pg_engine, svc, "s1", **kw)  # resume: nothing re-measured
    assert await _count(pg_engine) == before and again == summary
