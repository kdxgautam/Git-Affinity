"""M1.1 discovery provenance is written in the same transaction as repositories."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.store import PostgresIngestionStore
from git_affinity.errors import LeaseLostError
from git_affinity.schemas.domain import DiscoveryRecord, IngestionSource
from git_affinity.schemas.runs import PartitionSource, RunType
from tests.integration.db.builders import make_org, make_params, make_repo

pytestmark = pytest.mark.integration


def rec(rid: int, key: str = "search:v1:x") -> DiscoveryRecord:
    return DiscoveryRecord(
        repository_id=rid,
        partition_key=key,
        source=IngestionSource.SEARCH,
        domain="databases",
        language="rust",
        window_tier="historical",
        observed_at=datetime.now(UTC),
    )


async def count(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(
            (await conn.execute(text("SELECT count(*) FROM repository_discoveries"))).scalar_one()
        )


async def test_provenance_commits_and_rolls_back_with_batch(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine
) -> None:
    run = await pg_store.create_run(RunType.DISCOVER, make_params())
    await pg_store.claim_partition("search:v1:x", PartitionSource.SEARCH, run.id, lease_seconds=600)
    await pg_store.persist_batch(
        run.id,
        organizations=[make_org()],
        repositories=[make_repo(1), make_repo(2)],
        partition_key="search:v1:x",
        discoveries=[rec(1), rec(2), rec(9)],
    )
    assert await count(pg_engine) == 2  # rec(9) has no repository in the batch: skipped
    # Idempotent: the same observation again adds nothing.
    await pg_store.persist_batch(
        run.id,
        organizations=[make_org()],
        repositories=[make_repo(1)],
        partition_key="search:v1:x",
        discoveries=[rec(1)],
    )
    assert await count(pg_engine) == 2

    other = await pg_store.create_run(RunType.DISCOVER, make_params(seed=9))
    with pytest.raises(LeaseLostError):  # fenced checkpoint fails -> whole batch rolls back
        await pg_store.persist_batch(
            other.id,
            organizations=[make_org()],
            repositories=[make_repo(3)],
            partition_key="search:v1:x",
            discoveries=[rec(3)],
        )
    assert await count(pg_engine) == 2
