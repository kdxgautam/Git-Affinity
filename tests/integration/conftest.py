"""Integration-test fixtures backed by the local Docker Compose PostgreSQL.

Safety: the URL comes only from GIT_AFFINITY_TEST_DATABASE_URL (default: the local
`git_affinity_test` database). Non-local hosts or database names not ending in `_test`
abort the whole session; DATABASE_URL is never read. If the server is unreachable the
integration tests are skipped with a clear reason.

Session setup (once): DROP + CREATE the `public` schema of the test database, then
`upgrade_to_head`. Per test: a fresh AsyncEngine (pytest-asyncio uses function-scoped
loops, and asyncpg connections are bound to the loop that created them) and all tables
truncated.

These fixtures live here (not in tests/integration/db/) so pipeline-level integration
tests in tests/integration/ can reuse `pg_engine` / `pg_store`.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.engine import create_engine
from git_affinity.db.judge_models import JUDGE_TABLES
from git_affinity.db.migrate import upgrade_to_head
from git_affinity.db.models import ALL_TABLES
from git_affinity.db.recommend_models import RECOMMEND_TABLES
from git_affinity.db.search_models import BENCHMARK_TABLES, SEARCH_TABLES
from git_affinity.db.store import PostgresIngestionStore
from tests.integration.safety import display_url, resolve_test_database_url, unsafe_reason

# M3 search tables are listed explicitly: `search_refresh_runs` is not reached by the
# CASCADE from `repositories`.
_TRUNCATED = ", ".join(
    (*ALL_TABLES, *SEARCH_TABLES, *BENCHMARK_TABLES, *JUDGE_TABLES, *RECOMMEND_TABLES)
)
_TRUNCATE_SQL = f"TRUNCATE {_TRUNCATED} RESTART IDENTITY CASCADE"


async def _probe_and_reset_schema(url: str) -> None:
    conn = await asyncpg.connect(url, timeout=5)
    try:
        await conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
        await conn.execute("CREATE SCHEMA public")
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def pg_url() -> str:
    """Validated, freshly migrated test database URL (session-scoped)."""
    url = resolve_test_database_url()
    reason = unsafe_reason(url)
    if reason is not None:
        pytest.exit(f"Refusing to run integration tests: {reason}", returncode=2)
    try:
        asyncio.run(_probe_and_reset_schema(url))
    except (OSError, TimeoutError) as exc:
        pytest.skip(
            f"PostgreSQL test database unreachable at {display_url(url)} "
            f"({type(exc).__name__}); start it with `docker compose up -d --wait postgres`"
        )
    upgrade_to_head(url)
    return url


@pytest.fixture(autouse=True, scope="session")
def _integration_database_guard(pg_url: str) -> str:
    """Every test under tests/integration/ goes through the safety guard first."""
    return pg_url


@pytest.fixture
async def pg_engine(pg_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(pg_url, pool_size=5)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(_TRUNCATE_SQL))
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def pg_store(pg_engine: AsyncEngine) -> PostgresIngestionStore:
    return PostgresIngestionStore(pg_engine)
