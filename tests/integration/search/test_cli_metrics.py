"""Coverage accounting (independent per source) and benchmark helpers."""

from __future__ import annotations

import json

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.cli.search import coverage, load_benchmark
from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.search.benchmark import dist, pct
from git_affinity.search.refresh import refresh_lexical
from tests.integration.search.builders import Repo, axis_vector, execute, index_profile, seed

pytestmark = pytest.mark.integration


async def test_coverage_tracks_sources_independently(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore, estore: PostgresEmbeddingStore
) -> None:
    repos = [Repo(i, f"repo-{i}") for i in range(1, 6)]
    await seed(pg_store, repos)
    run = await estore.create_embedding_run("gemini-embedding-2:768:f1", "v1", "t", {})
    for r in repos[:3]:  # only 3 of 5 semantically indexed
        await index_profile(estore, run.id, r, axis_vector({r.id: 1.0}))
    await refresh_lexical(pg_engine)  # all 5 lexically indexed
    await execute(
        pg_engine,
        "INSERT INTO embedding_subsets (name, repository_id) "
        "SELECT 'prod-test', github_id FROM repositories WHERE github_id IN (1, 2, 4)",
    )
    # Rename 2: stale for both sources (both keys cover full_name).
    await execute(pg_engine, "UPDATE repositories SET full_name = 'acme/x' WHERE github_id = 2")
    cov = await coverage(pg_engine, "prod-test")
    assert cov["eligible"] == 5
    assert cov["lexical_fresh"] == 4 and cov["semantic_fresh"] == 2
    assert cov["manifest"] == 3
    assert cov["intersection"] == 1  # repo 1: fresh in both and in the manifest
    assert cov["manifest_without_fresh_semantic"] == 2  # 2 (stale) and 4 (never embedded)
    assert cov["manifest_without_fresh_lexical"] == 1  # 2


def test_latency_percentiles() -> None:
    values = [float(v) for v in range(1, 101)]
    assert pct(values, 0.5) in (50.0, 51.0)
    stats = dist(values)
    assert stats["n"] == 100 and stats["p99"] >= stats["p95"] >= stats["p50"]
    assert dist([])["p50"] is None


def test_benchmark_file_covers_required_terms() -> None:
    from pathlib import Path

    queries = load_benchmark(Path("eval_data/search-benchmark-v1.json"))
    text = " ".join(q["text"] for q in queries)
    for term in ("C++", "C++17", "C#", ".NET", "ASP.NET", "Node.js", "Next.js", "CI/CD", "K8s"):
        assert term in text
    assert any("/" in q["text"] and q["kind"] == "name" for q in queries)
    assert {q["kind"] for q in queries} >= {"tech", "name", "typo", "nl", "contrib"}
    assert len({q["key"] for q in queries}) == len(queries)
    json.dumps(queries)
