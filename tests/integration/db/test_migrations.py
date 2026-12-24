from __future__ import annotations

import asyncio
import importlib.util
from types import ModuleType
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_models import EMBEDDING_TABLES, TOKEN_COUNT_TABLES
from git_affinity.db.engine import create_engine
from git_affinity.db.judge_models import JUDGE_TABLES
from git_affinity.db.migrate import MIGRATIONS_DIR, current_revision, head_revision, upgrade_to_head
from git_affinity.db.models import ALL_TABLES, Base
from git_affinity.db.recommend_models import RECOMMEND_TABLES
from git_affinity.db.search_models import BENCHMARK_TABLES, SEARCH_TABLES
from git_affinity.schemas.domain import (
    EligibilityStatus,
    IngestionSource,
    ReadmeStatus,
    RejectionReason,
)
from git_affinity.schemas.runs import PartitionSource, PartitionStatus, RunStatus, RunType
from tests.integration.db.builders import fetch_all, fetch_one

pytestmark = pytest.mark.integration

M1_TABLES = {
    "organizations",
    "repositories",
    "repository_topics",
    "ingestion_runs",
    "sync_state",
    "repository_discoveries",  # M1.1 (0003)
}
# M2 (0002_embeddings) is covered in detail by test_embedding_schema.py; M3
# (0004_search_index) by tests/integration/search/test_migration_0004.py.
M3_TABLES = {"search_refresh_runs", "repository_search_documents"}
EXPECTED_TABLES = {
    "alembic_version",
    *M1_TABLES,
    *EMBEDDING_TABLES,
    *M3_TABLES,
    *TOKEN_COUNT_TABLES,
    *BENCHMARK_TABLES,
    *JUDGE_TABLES,
    *RECOMMEND_TABLES,
}
HEAD = "0014_m23_profiles_and_policy"


def _load_initial_migration() -> ModuleType:
    path = MIGRATIONS_DIR / "versions" / "0001_initial.py"
    spec = importlib.util.spec_from_file_location("migration_0001_initial", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _public_tables(engine: AsyncEngine) -> set[str]:
    rows = await fetch_all(
        engine,
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
    )
    return {row["table_name"] for row in rows}


async def test_migration_creates_exactly_the_expected_tables(pg_engine: AsyncEngine) -> None:
    assert set(ALL_TABLES) == M1_TABLES
    assert set(SEARCH_TABLES) == M3_TABLES
    assert await _public_tables(pg_engine) == EXPECTED_TABLES
    assert await current_revision(pg_engine) == HEAD
    assert head_revision() == HEAD


async def test_no_vector_objects_in_m1_tables_or_migrations(pg_engine: AsyncEngine) -> None:
    m1_vector_columns = await fetch_one(
        pg_engine,
        "SELECT count(*) AS n FROM information_schema.columns "
        "WHERE table_schema = 'public' AND udt_name IN ('vector', 'halfvec', 'sparsevec') "
        "AND table_name = ANY(:tables)",
        tables=sorted(M1_TABLES),
    )
    # HNSW indexes are created at runtime by PostgresEmbeddingStore.ensure_space, never
    # by a migration (embedding tests drop the ones they create).
    vector_indexes = await fetch_one(
        pg_engine,
        "SELECT count(*) AS n FROM pg_class c JOIN pg_am a ON a.oid = c.relam "
        "WHERE c.relkind = 'i' AND a.amname IN ('hnsw', 'ivfflat')",
    )
    assert m1_vector_columns["n"] == vector_indexes["n"] == 0


async def test_migrated_schema_matches_models(pg_engine: AsyncEngine) -> None:
    def _diff(connection: Connection) -> list[Any]:
        context = MigrationContext.configure(
            connection, opts={"compare_type": True, "compare_server_default": True}
        )
        return list(compare_metadata(context, Base.metadata))

    async with pg_engine.connect() as conn:
        diff = await conn.run_sync(_diff)
    assert diff == []


async def test_expected_indexes_and_constraints_exist(pg_engine: AsyncEngine) -> None:
    indexes = {
        row["indexname"]: row["indexdef"]
        for row in await fetch_all(
            pg_engine, "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
        )
    }
    assert "lower(login)" in indexes["ix_organizations_login_lower"]
    assert "lower(full_name)" in indexes["ix_repositories_full_name_lower"]
    assert "UNIQUE" not in indexes["ix_organizations_login_lower"]
    assert "UNIQUE" not in indexes["ix_repositories_full_name_lower"]
    for name in (
        "ix_repository_topics_topic",
        "ix_repositories_eligibility_status",
        "ix_repositories_organization_id",
    ):
        assert name in indexes

    fks = {
        row["conname"]: row["confdeltype"]
        for row in await fetch_all(
            pg_engine,
            "SELECT conname, confdeltype::text AS confdeltype "
            "FROM pg_constraint WHERE contype = 'f' AND conrelid::regclass::text = ANY(:tables)",
            tables=sorted(M1_TABLES),
        )
    }
    assert fks == {
        "fk_repositories_organization_id_organizations": "r",  # RESTRICT
        "fk_repositories_last_ingestion_run_id_ingestion_runs": "n",  # SET NULL
        "fk_repository_topics_repository_id_repositories": "c",  # CASCADE
        "fk_sync_state_run_id_ingestion_runs": "n",
        "fk_repository_discoveries_repository_id_repositories": "c",  # M1.1
        "fk_repository_discoveries_run_id_ingestion_runs": "c",
    }

    timestamp_types = await fetch_all(
        pg_engine,
        "SELECT DISTINCT data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND data_type LIKE 'timestamp%'",
    )
    assert [row["data_type"] for row in timestamp_types] == ["timestamp with time zone"]


def test_frozen_migration_enums_match_application_enums() -> None:
    migration = _load_initial_migration()
    assert tuple(RunType) == migration.RUN_TYPES
    assert tuple(RunStatus) == migration.RUN_STATUSES
    assert tuple(ReadmeStatus) == migration.README_STATUSES
    assert tuple(EligibilityStatus) == migration.ELIGIBILITY_STATUSES
    assert tuple(IngestionSource) == migration.INGESTION_SOURCES
    assert tuple(RejectionReason) == migration.REJECTION_REASONS
    assert tuple(PartitionSource) == migration.PARTITION_SOURCES
    assert tuple(PartitionStatus) == migration.PARTITION_STATUSES


def test_upgrade_is_idempotent_from_sync_code(pg_url: str) -> None:
    upgrade_to_head(pg_url)
    upgrade_to_head(pg_url)

    async def _inspect() -> tuple[set[str], str | None, int]:
        engine = create_engine(pg_url)
        try:
            versions = await fetch_one(engine, "SELECT count(*) AS n FROM alembic_version")
            return await _public_tables(engine), await current_revision(engine), versions["n"]
        finally:
            await engine.dispose()

    tables, revision, version_rows = asyncio.run(_inspect())
    assert tables == EXPECTED_TABLES
    assert revision == HEAD
    assert version_rows == 1


async def test_upgrade_from_async_code_uses_a_thread(pg_url: str, pg_engine: AsyncEngine) -> None:
    await asyncio.to_thread(upgrade_to_head, pg_url)
    assert await current_revision(pg_engine) == HEAD


async def test_upgrade_inside_running_loop_fails_clearly(pg_url: str) -> None:
    with pytest.raises(RuntimeError, match=r"asyncio\.to_thread"):
        upgrade_to_head(pg_url)
