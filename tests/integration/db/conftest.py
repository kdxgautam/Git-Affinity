"""DB-layer fixtures. `pg_url`, `pg_engine` and `pg_store` (with the safety guard,
schema reset, migration and per-test truncation) are inherited from
tests/integration/conftest.py so pipeline integration tests can share them."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.engine import create_engine
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.schemas.runs import RunType
from tests.integration.db.builders import make_params


@pytest.fixture
async def run_id(pg_store: PostgresIngestionStore) -> UUID:
    return (await pg_store.create_run(RunType.DISCOVER, make_params())).id


@pytest.fixture
async def other_run_id(pg_store: PostgresIngestionStore) -> UUID:
    return (await pg_store.create_run(RunType.DISCOVER, make_params(seed=7))).id


@pytest.fixture
async def second_engine(pg_url: str, pg_engine: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    """An independent engine (separate pool), simulating a second process."""
    engine = create_engine(pg_url, pool_size=2)
    try:
        yield engine
    finally:
        await engine.dispose()
