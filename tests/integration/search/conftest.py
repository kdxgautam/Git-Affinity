"""M3 search fixtures. The schema (incl. 0004) and per-test truncation come from
tests/integration/conftest.py; M2 tables are truncated by `embedding_store_for`."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.search.refresh import RefreshResult, refresh_lexical
from tests.integration.db.embedding_builders import GEMINI, embedding_store_for
from tests.integration.search.builders import Repo, seed

Seeder = Callable[[Sequence[Repo]], Awaitable[RefreshResult]]


@pytest.fixture
async def estore(pg_engine: AsyncEngine) -> AsyncIterator[PostgresEmbeddingStore]:
    async with embedding_store_for(pg_engine) as store:
        await store.ensure_space(GEMINI)  # production space + its partial HNSW index
        yield store


@pytest.fixture
def seed_and_refresh(pg_store: PostgresIngestionStore, pg_engine: AsyncEngine) -> Seeder:
    async def go(repos: Sequence[Repo]) -> RefreshResult:
        await seed(pg_store, repos)
        return await refresh_lexical(pg_engine, batch_size=50)

    return go
