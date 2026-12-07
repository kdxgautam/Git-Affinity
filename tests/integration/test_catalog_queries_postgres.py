"""M2 catalogue queries against real PostgreSQL."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db import catalog_queries as Q
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.documents.subset import SubsetMember
from git_affinity.quality.features import compute_features
from tests.integration.db.embedding_builders import embedding_store_for, seed_repositories

pytestmark = pytest.mark.integration


async def test_contents_features_and_subsets(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine
) -> None:
    async with embedding_store_for(pg_engine):
        await seed_repositories(pg_store, [1, 2, 3], rejected=[3])
        everything = await Q.load_repository_contents(pg_engine)
        assert [r.github_id for r in everything] == [1, 2]  # eligible only
        some = await Q.load_repository_contents(pg_engine, [2])
        assert [r.github_id for r in some] == [2] and isinstance(some[0].topics, tuple)

        rows, expanded = await Q.load_feature_inputs(pg_engine)
        assert {r.github_id for r in rows} == {1, 2, 3} and expanded == set()
        feats = compute_features(rows, expanded_org_ids=expanded, now=datetime.now(UTC))
        assert await Q.save_features(pg_engine, feats) == 2
        assert await Q.save_features(pg_engine, feats) == 2  # replace, not duplicate
        cands = await Q.load_subset_candidates_rows(pg_engine)
        assert [c["github_id"] for c in cands] == [1, 2]

        members = [SubsetMember(github_id=1, organization_id=1, stratum={"star": "0"})]
        assert await Q.save_subset(pg_engine, "t", members) == 1
        assert await Q.subset_ids(pg_engine, "t") == [1]
        assert await Q.subset_strata(pg_engine, "t") == {1: {"star": "0"}}
