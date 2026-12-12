"""Recommendation evaluation must rank and score the same searchable catalogue."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.eval import recommend_eval as ev
from git_affinity.recommend import profile as P
from tests.integration.search.builders import (
    SPACE,
    Repo,
    axis_vector,
    execute,
    index_profile,
    seed,
    service,
)

pytestmark = pytest.mark.integration


async def test_evaluation_excludes_seed_and_unindexed_targets(
    monkeypatch: pytest.MonkeyPatch,
    pg_engine: AsyncEngine,
    pg_store: PostgresIngestionStore,
    estore: PostgresEmbeddingStore,
) -> None:
    repos = [Repo(i, f"project-{i}", stars=100 - i) for i in range(1, 9)]
    await seed(pg_store, repos)
    run = await estore.create_embedding_run(SPACE, "v1", "subset", {})
    for r in repos[:-1]:
        await index_profile(estore, run.id, r, axis_vector({0: 1.0, r.id: 0.01 * r.id}))
    await execute(
        pg_engine, "UPDATE repositories SET content_hash = repeat('f', 64) WHERE github_id = 7"
    )
    assert await ev.popular_catalog(pg_engine) == [1, 2, 3, 4, 5, 6]
    # First repository discovered the user. Only 2 and 3 may enter the profile.
    # Repository 6 is the target, 7 is stale, 8 is unindexed. All share an org.
    act = P.Activity(
        "tester",
        [
            P.RepoRef(i, f"acme/project-{i}", "starred", f"2025-01-0{i}T00:00:00Z")
            for i in [1, 2, 3, 6, 7, 8]
        ],
    )
    monkeypatch.setattr(ev, "sample_users", AsyncMock(return_value=[("tester", 1)]))
    monkeypatch.setattr(P, "fetch_activity", AsyncMock(return_value=act))
    external = AsyncMock()
    result = await ev.evaluate(
        service(pg_engine),
        pg_engine,
        None,
        external=external,
        external_sample=1,
        log=lambda msg: None,
    )
    assert result["catalog_size"] == 6
    assert result["catalog_profile_items_median"] == 2
    assert result["systems"]["popularity"]["mrr@20"] == 0.3333
    assert result["systems"]["weighted_recency"]["recall@20"] == 0
    assert result["systems"]["weighted_recency_nocap"]["recall@20"] == 1
    assert result["external_vectors"]["catalog_only"]["recall@20"] == 1
    assert result["external_vectors"]["with_external"]["recall@20"] == 1
    external.assert_not_awaited()
