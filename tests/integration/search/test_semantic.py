"""Semantic source on local PostgreSQL + pgvector: exact / HNSW paths, iterative-scan
detection and fallback, freshness on both paths, query-vector cache (no provider)."""

from __future__ import annotations

import itertools
import json
from dataclasses import replace
from typing import Any

import pytest
from pgvector.sqlalchemy import Vector
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.search.capabilities import Capabilities
from git_affinity.search.contract import ServedBy, SourceName, SourceStatus
from git_affinity.search.filters import compile_filters
from git_affinity.search.service import SearchService
from git_affinity.search.sources import semantic_statement
from tests.integration.db.embedding_builders import seed_external
from tests.integration.search.builders import (
    SPACE,
    FakeQueryVectors,
    Repo,
    axis_vector,
    execute,
    ids,
    index_profile,
    seed,
    service,
)

pytestmark = pytest.mark.integration

SEM = [SourceName.SEMANTIC]
N = 40
Q = "voice agents"
QV = axis_vector({0: 1.0})


def repo_vector(i: int) -> list[float]:
    # distance to QV grows strictly with i: repository i is the i-th nearest
    return axis_vector({0: 1.0, i: 0.02 * i})


def catalogue() -> list[Repo]:
    return [
        Repo(i, f"repo-{i}", language="Python" if i % 2 else "Go", description=f"d{i}")
        for i in range(1, N + 1)
    ]


@pytest.fixture
async def indexed(pg_store: PostgresIngestionStore, estore: PostgresEmbeddingStore) -> list[Repo]:
    repos = catalogue()
    await seed(pg_store, repos)
    run = await estore.create_embedding_run(SPACE, "v1", "subset", {})
    for r in repos:
        await index_profile(estore, run.id, r, repo_vector(r.id))
    return repos


def svc(engine: AsyncEngine, **kw: Any) -> SearchService:
    return SearchService(engine, query_vectors=FakeQueryVectors({Q: QV}), **kw)


@pytest.mark.usefixtures("indexed")
async def test_exact_and_hnsw_paths_on_current_pgvector(pg_engine: AsyncEngine) -> None:
    s = svc(pg_engine)
    caps = await s.capabilities()
    assert caps.iterative_scan and caps.hnsw_index
    exact = await s.search(Q, sources=SEM, semantic_mode="exact", limit=10)
    hnsw = await s.search(Q, sources=SEM, semantic_mode="hnsw", limit=10)
    auto = await s.search(Q, sources=SEM, limit=10)
    assert exact.sources[SourceName.SEMANTIC].served_by is ServedBy.EXACT
    assert hnsw.sources[SourceName.SEMANTIC].served_by is ServedBy.HNSW_ITERATIVE_STRICT
    assert auto.sources[SourceName.SEMANTIC].served_by is ServedBy.HNSW_ITERATIVE_STRICT
    assert ids(exact, SourceName.SEMANTIC) == list(range(1, 11))
    assert ids(hnsw, SourceName.SEMANTIC) == list(range(1, 11))
    page = hnsw.sources[SourceName.SEMANTIC]
    assert page.params["path"] == "hnsw_iterative_strict"
    assert page.params["effective_ef_search"] == 100  # production default ef_search
    hits = page.hits
    assert [h.rank for h in hits] == list(range(1, 11))
    assert all(a.score >= b.score for a, b in itertools.pairwise(hits))
    assert hits[0].distance == pytest.approx(1.0 - hits[0].score)


async def _plan(engine: AsyncEngine, *, exact: bool, filters: Any = None) -> str:
    stmt = semantic_statement(
        QV,
        compile_filters(filters, "r"),
        space_key=SPACE,
        builder_version="v1",
        representation="profile",
        limit=10,
        exact=exact,
        keyset=None,
    )
    clause = text("EXPLAIN (FORMAT JSON) " + stmt.sql).bindparams(
        bindparam("qv", type_=Vector(768))
    )
    async with engine.begin() as conn:
        await conn.execute(text("SELECT set_config('plan_cache_mode', 'force_custom_plan', true)"))
        await conn.execute(text("SELECT set_config('enable_seqscan', 'off', true)"))
        plan = (await conn.execute(clause, stmt.params)).scalar_one()
    return json.dumps(plan)


@pytest.mark.usefixtures("indexed")
async def test_exact_order_expression_never_uses_hnsw(pg_engine: AsyncEngine) -> None:
    # Even with sequential scans discouraged, the `+ 0` order expression cannot be
    # served by the HNSW index; the plain distance order is.
    hnsw_name = svc(pg_engine).hnsw_index
    assert hnsw_name in await _plan(pg_engine, exact=False)
    assert hnsw_name not in await _plan(pg_engine, exact=True)


@pytest.mark.usefixtures("indexed")
async def test_filters_apply_before_the_limit_on_every_path(pg_engine: AsyncEngine) -> None:
    from git_affinity.search.filters import SearchFilters

    s = svc(pg_engine)
    f = SearchFilters(languages=["go"])  # even ids only
    for mode in ("exact", "hnsw"):
        resp = await s.search(Q, sources=SEM, semantic_mode=mode, filters=f, limit=10)
        assert ids(resp, SourceName.SEMANTIC) == list(range(2, 21, 2)), mode
        assert resp.sources[SourceName.SEMANTIC].status is SourceStatus.OK


def old_caps(caps: Capabilities) -> Capabilities:
    return replace(caps, vector_version="0.7.4")


@pytest.mark.usefixtures("indexed")
async def test_old_pgvector_path_selection_and_overfetch(pg_engine: AsyncEngine) -> None:
    from git_affinity.search.filters import SearchFilters

    real = await svc(pg_engine).capabilities()
    s = svc(pg_engine, capabilities=old_caps(real))
    plain = await s.search(Q, sources=SEM, limit=5)
    page = plain.sources[SourceName.SEMANTIC]
    assert page.served_by is ServedBy.HNSW_OVERFETCH
    assert page.params["overfetch_limit"] == 20
    assert ids(plain, SourceName.SEMANTIC) == [1, 2, 3, 4, 5]
    filtered = await s.search(Q, sources=SEM, limit=5, filters=SearchFilters(languages=["go"]))
    assert filtered.sources[SourceName.SEMANTIC].served_by is ServedBy.EXACT
    no_index = svc(pg_engine, capabilities=replace(real, hnsw_index=False))
    resp = await no_index.search(Q, sources=SEM, semantic_mode="hnsw", limit=5)
    assert resp.sources[SourceName.SEMANTIC].served_by is ServedBy.EXACT


@pytest.mark.usefixtures("indexed")
async def test_underfilled_hnsw_page_falls_back_to_exact(pg_engine: AsyncEngine) -> None:
    # Old-pgvector overfetch (iterative scan off): the 30 nearest repositories are
    # ineligible, so the HNSW candidates (ef_search = 4 x 5 = 20) are all filtered out
    # after the index scan and the page underfills.
    await execute(
        pg_engine,
        "UPDATE repositories SET eligibility_status = 'rejected', "
        "rejection_reasons = ARRAY['fork'] WHERE github_id <= 30",
    )
    real = await svc(pg_engine).capabilities()
    s = svc(pg_engine, capabilities=old_caps(real))
    resp = await s.search(Q, sources=SEM, limit=5)
    page = resp.sources[SourceName.SEMANTIC]
    assert page.served_by is ServedBy.EXACT_FALLBACK
    assert page.statements == 4  # planner settings, HNSW, planner reset, exact fallback
    assert ids(resp, SourceName.SEMANTIC) == [31, 32, 33, 34, 35]
    no_fb = await s.search(Q, sources=SEM, limit=5, fallback_exact=False)
    page = no_fb.sources[SourceName.SEMANTIC]
    assert page.status is SourceStatus.UNDERFILLED and page.underfilled
    assert page.served_by is ServedBy.HNSW_OVERFETCH
    assert len(page.hits) < 5


@pytest.mark.usefixtures("indexed")
@pytest.mark.parametrize("mode", ["exact", "hnsw"])
async def test_stale_and_ineligible_profiles_are_never_returned(
    pg_engine: AsyncEngine, estore: PostgresEmbeddingStore, mode: str
) -> None:
    # 1: content changed; 2: renamed (source key covers full_name); 3: license changed;
    # 4: ineligible; 5: entry deactivated; 6: document no longer current (re-registered
    # with different text, not yet embedded). An external subject is never returned.
    await execute(
        pg_engine, "UPDATE repositories SET content_hash = repeat('f', 64) WHERE github_id = 1"
    )
    await execute(
        pg_engine,
        "UPDATE repositories SET full_name = 'acme/renamed', name = 'renamed' WHERE github_id = 2",
    )
    await execute(
        pg_engine, "UPDATE repositories SET license_spdx_id = 'GPL-3.0' WHERE github_id = 3"
    )
    await execute(
        pg_engine,
        "UPDATE repositories SET eligibility_status = 'rejected', "
        "rejection_reasons = ARRAY['fork'] WHERE github_id = 4",
    )
    await execute(
        pg_engine,
        "UPDATE embedding_index_entries SET is_active = false, deactivated_at = now() "
        "WHERE repository_id = 5",
    )
    await execute(
        pg_engine, "UPDATE embedding_documents SET is_current = false WHERE repository_id = 6"
    )
    await seed_external(pg_engine, 9000)
    resp = await svc(pg_engine).search(Q, sources=SEM, semantic_mode=mode, limit=10)  # type: ignore[arg-type]
    assert ids(resp, SourceName.SEMANTIC) == list(range(7, 17))


@pytest.mark.usefixtures("indexed")
async def test_query_vector_cache_only_and_budgeted_miss(pg_engine: AsyncEngine) -> None:
    fake = FakeQueryVectors({})
    s = SearchService(pg_engine, query_vectors=fake)
    resp = await s.search("unseen query", sources=SEM)
    page = resp.sources[SourceName.SEMANTIC]
    assert page.status is SourceStatus.QUERY_NOT_CACHED and page.statements == 0
    assert resp.query_embedding.cache_hit is False and fake.embeds == []
    fake.embeddable["unseen query"] = QV
    resp = await s.search("unseen query", sources=SEM, cache_only=False)
    assert fake.embeds == ["unseen query"]
    assert resp.query_embedding.embedded
    assert ids(resp, SourceName.SEMANTIC)[:3] == [1, 2, 3]
    none = SearchService(pg_engine)  # no vector source configured
    resp = await none.search(Q, sources=SEM)
    assert resp.sources[SourceName.SEMANTIC].status is SourceStatus.QUERY_NOT_CACHED


@pytest.mark.parametrize("query", ["", "   ", "\t\n"])
async def test_blank_query_is_rejected_before_any_source_runs(
    pg_engine: AsyncEngine, query: str
) -> None:
    with pytest.raises(ValueError, match="non-whitespace"):
        await service(pg_engine, {}).search(query, sources=list(SourceName))


@pytest.mark.usefixtures("indexed")
@pytest.mark.parametrize("mode", ["hnsw", None])  # None: the production default config
@pytest.mark.parametrize("filters", [None, {"languages": ["Go"]}])
async def test_hnsw_mode_plan_uses_the_hnsw_index_after_analyze(
    pg_engine: AsyncEngine, filters: dict[str, Any] | None, mode: str | None
) -> None:
    """With table statistics the planner prefers a bitmap scan + sort over the HNSW
    index unless sorting is disabled (found on the production catalogue, M3.md §5)."""
    from git_affinity.search.benchmark import capture_plans
    from git_affinity.search.filters import SearchFilters

    await execute(pg_engine, "ANALYZE")
    with capture_plans() as cap:
        resp = await svc(pg_engine).search(
            Q,
            sources=SEM,
            semantic_mode=mode,  # type: ignore[arg-type]
            limit=10,
            filters=SearchFilters(**(filters or {})),
            exact_below_candidates=0,  # the fixture is tiny; test the index path itself
        )
    assert resp.sources[SourceName.SEMANTIC].served_by is ServedBy.HNSW_ITERATIVE_STRICT
    assert any(i.startswith("ix_eie_hnsw_") for i in cap.plans[-1]["indexes"]), cap.plans


PLANNER_SETTINGS = (
    "enable_seqscan",
    "enable_sort",
    "enable_indexscan",
    "hnsw.ef_search",
    "hnsw.iterative_scan",
    "plan_cache_mode",
    "pg_trgm.similarity_threshold",
)


async def _settings_of(conn: Any) -> tuple[int, dict[str, str]]:
    # Load pgvector and pg_trgm in this backend so their settings exist with defaults.
    await conn.execute(text("SELECT CAST('[1]' AS vector), similarity('a', 'b')"))
    pid = (await conn.execute(text("SELECT pg_backend_pid()"))).scalar_one()
    values = {
        n: (await conn.execute(text("SELECT current_setting(:n)"), {"n": n})).scalar_one()
        for n in PLANNER_SETTINGS
    }
    return int(pid), values


@pytest.mark.usefixtures("indexed")
@pytest.mark.parametrize("fail", [False, True])
async def test_planner_settings_never_leak_to_the_next_pooled_use(
    pg_url: str, fail: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every planner setting is transaction-local (`set_config(..., true)`): after a
    search, committed or rolled back, the same pooled connection has its defaults."""
    from sqlalchemy.ext.asyncio import create_async_engine

    from git_affinity.db.engine import create_engine
    from git_affinity.search import service as service_mod

    base = create_engine(pg_url)
    engine = create_async_engine(base.url, pool_size=1, max_overflow=0)
    await base.dispose()
    try:
        async with engine.connect() as conn:
            pid0, defaults = await _settings_of(conn)
        if fail:
            original = service_mod._execute

            async def boom(conn: Any, stmt: Any) -> Any:
                rows = await original(conn, stmt)
                if "repository_search_documents" in stmt.sql:
                    raise RuntimeError("simulated failure after the lexical statement")
                return rows

            monkeypatch.setattr(service_mod, "_execute", boom)
        s = svc(engine)
        try:
            await s.search(Q, sources=list(SourceName), semantic_mode="hnsw", limit=5)
        except RuntimeError:
            assert fail
        async with engine.connect() as conn:
            pid1, after = await _settings_of(conn)
        assert pid1 == pid0  # same physical connection, reused from the pool
        assert after == defaults
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("indexed")
async def test_selective_filters_route_to_exact_using_the_prelude_count(
    pg_engine: AsyncEngine,
) -> None:
    from git_affinity.search.benchmark import capture_plans
    from git_affinity.search.filters import SearchFilters

    s = svc(pg_engine)
    go = SearchFilters(languages=["Go"])  # 20 of the 40 fixture repositories
    exact = await s.search(Q, sources=SEM, semantic_mode="exact", limit=10, filters=go)

    with capture_plans() as cap:
        routed = await s.search(Q, sources=SEM, limit=10, filters=go, exact_below_candidates=21)
    page = routed.sources[SourceName.SEMANTIC]
    assert page.served_by is ServedBy.EXACT
    assert page.params["routing"] == "exact_selective_filter"
    assert page.params["filter_candidates"] == 20
    assert "effective_ef_search" not in page.params
    assert ids(routed, SourceName.SEMANTIC) == ids(exact, SourceName.SEMANTIC)
    assert routed.statements == 2  # the count rides in the prelude: no extra round trip
    assert not any(i.startswith("ix_eie_hnsw_") for i in cap.plans[-1]["indexes"])

    broad = await s.search(Q, sources=SEM, limit=10, filters=go, exact_below_candidates=20)
    bp = broad.sources[SourceName.SEMANTIC]
    assert bp.served_by is ServedBy.HNSW_ITERATIVE_STRICT
    assert bp.params["filter_candidates"] == 20 and bp.params["filter_candidates_capped"]

    unfiltered = await s.search(Q, sources=SEM, limit=10, exact_below_candidates=1000)
    up = unfiltered.sources[SourceName.SEMANTIC]
    assert up.served_by is ServedBy.HNSW_ITERATIVE_STRICT
    assert "filter_candidates" not in up.params  # no filters: nothing counted

    forced = await s.search(Q, sources=SEM, limit=10, filters=go, exact_below_candidates=0)
    assert forced.sources[SourceName.SEMANTIC].served_by is ServedBy.HNSW_ITERATIVE_STRICT
