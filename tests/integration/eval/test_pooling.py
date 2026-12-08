"""M4.1 candidate pooling on local PostgreSQL: separate sources, auxiliary candidates,
blinded evidence snapshots, resume after interruption."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.eval import pooling as P
from git_affinity.eval.relevance import RelevanceDataset, freeze
from git_affinity.search.benchmark import Recorder
from git_affinity.search.refresh import refresh_lexical
from git_affinity.search.service import SearchService
from tests.integration.search.builders import (
    SPACE,
    FakeQueryVectors,
    Repo,
    axis_vector,
    execute,
    index_profile,
    seed,
)

pytestmark = pytest.mark.integration


def dataset() -> RelevanceDataset:
    base: dict[str, Any] = {
        "intent": "find something",
        "relevance_criteria": "topical match criteria",
        "provenance": {"source": "new"},
    }
    queries = [
        base
        | {
            "id": "nl01",
            "text": "kafka streaming tool",
            "category": "nl_discovery",
            "query_type": "exploratory",
            "group": "g-a",
        },
        base
        | {
            "id": "ki01",
            "text": "acme/stream-2",
            "category": "known_item",
            "query_type": "known_item",
            "group": "g-b",
            "known_items": [{"repository_id": 7, "full_name": "acme/stream-7"}],
        },
        base
        | {
            "id": "me01",
            "text": "kafka streaming tool in go",
            "category": "metadata",
            "query_type": "exploratory",
            "group": "g-c",
            "hard_constraints": {"languages": ["Go"]},
        },
    ]
    return freeze(RelevanceDataset(name="t", version="1", description="d", queries=queries))


@pytest.fixture
async def catalogue(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore, estore: PostgresEmbeddingStore
) -> None:
    repos = [
        Repo(
            i,
            f"stream-{i}",
            language="Go" if i % 2 else "Python",
            description=f"kafka streaming tool number {i}",
            readme="[![badge](x)]\n\n# Stream\n\nStreams kafka.\n\n## License\n\nMIT text\n\n"
            "## Contributing\n\nRun make test.",
        )
        for i in range(1, 9)
    ]
    await seed(pg_store, repos)
    run = await estore.create_embedding_run(SPACE, "v1", "t", {})
    for r in repos:
        await index_profile(estore, run.id, r, axis_vector({0: 1.0, r.id: 0.05 * r.id}))
    await refresh_lexical(pg_engine)
    await execute(
        pg_engine,
        "INSERT INTO embedding_subsets (name, repository_id) SELECT 'prod-t', github_id "
        "FROM repositories",
    )


def service(engine: AsyncEngine) -> tuple[SearchService, FakeQueryVectors]:
    vectors = FakeQueryVectors({})
    for q in dataset().queries:
        vectors.embeddable[q.text] = axis_vector({0: 1.0})
    return SearchService(engine, query_vectors=vectors), vectors


@pytest.mark.usefixtures("catalogue")
async def test_pool_records_sources_separately_and_resumes(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = dataset()
    svc, _ = service(pg_engine)
    real = P.pool_query
    calls: list[str] = []

    async def flaky(service: Any, q: Any, **kw: Any) -> Any:
        calls.append(q.id)
        if q.id == "me01" and calls.count("me01") == 1:
            raise ConnectionResetError("simulated interruption")
        return await real(service, q, **kw)

    monkeypatch.setattr(P, "pool_query", flaky)
    with pytest.raises(ConnectionResetError):
        await P.run_pool(pg_engine, svc, ds, "p1", manifest="prod-t", depth=5, log=lambda *_: None)
    summary = await P.run_pool(
        pg_engine, svc, ds, "p1", manifest="prod-t", depth=5, log=lambda *_: None
    )
    # Completed queries were not pooled again after the interruption.
    assert calls == ["nl01", "ki01", "me01", "me01"]

    pools = {p["query"]: p for p in await Recorder(pg_engine, "p1").load("pool")}
    nl = pools["nl01"]
    assert nl["sources"]["semantic"]["status"] == "ok"
    assert len(nl["sources"]["semantic"]["hits"]) == 5
    assert nl["sources"]["exact_name"]["status"] == "not_name_like"
    hit = nl["sources"]["semantic"]["hits"][0]
    assert {"repository_id", "rank", "score", "distance", "reasons"} <= set(hit)
    cand = next(c for c in nl["candidates"] if c["repository_id"] == hit["repository_id"])
    assert cand["sources"]["semantic"]["rank"] == 1  # ranks kept per source

    ki = pools["ki01"]
    seven = next(c for c in ki["candidates"] if c["repository_id"] == 7)
    assert "known_item" in seven["sources"]  # target always in the pool
    assert ki["sources"]["exact_name"]["hits"][0]["repository_id"] == 2

    me = pools["me01"]
    assert all(h["repository_id"] % 2 == 1 for s in me["sources"].values() for h in s["hits"]), (
        "hard filter applied to every source"
    )
    negatives = me["auxiliary"]["constraint_negative"]
    assert negatives and all(n["violates"] == ["languages"] for n in negatives)

    assert summary["queries"] == 3 and summary["unique_repositories"] == 8
    assert summary["source_status"]["exact_name"] == {"not_name_like": 2, "ok": 1}

    evidence = {e["repository_id"]: e for e in await Recorder(pg_engine, "p1").load("evidence")}
    assert set(evidence) == set(range(1, 9))
    ev = evidence[1]
    visible = ev["judge_visible"]
    assert set(visible) == {
        "full_name",
        "description",
        "topics",
        "primary_language",
        "license",
        "archived",
        "fork",
        "readme_excerpt",
    }  # no stars, ranks, scores or sources
    assert "badge" not in visible["readme_excerpt"] and "MIT text" not in visible["readme_excerpt"]
    assert "Contributing" in visible["readme_excerpt"]
    assert ev["metadata"]["stargazers_count"] is not None and len(ev["evidence_sha256"]) == 64

    async with pg_engine.connect() as conn:
        n = (
            await conn.execute(
                text("SELECT count(*) FROM search_benchmark_measurements WHERE run_name = 'p1'")
            )
        ).scalar_one()
    assert n == 3 + 8
