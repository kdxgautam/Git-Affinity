"""Migration 0002_embeddings and runtime HNSW index creation (`ensure_space`)."""

from __future__ import annotations

import importlib.util
from collections.abc import AsyncIterator
from types import ModuleType
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db import embedding_models
from git_affinity.db.embedding_models import EMBEDDING_TABLES
from git_affinity.db.embedding_store import (
    PostgresEmbeddingStore,
    hnsw_index_ddl,
    hnsw_index_name,
)
from git_affinity.db.migrate import MIGRATIONS_DIR
from git_affinity.db.models import Base
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.schemas.embeddings import (
    EmbeddingRunStatus,
    LedgerStatus,
    Provider,
    Representation,
    SubjectKind,
)
from tests.integration.db.builders import fetch_all, fetch_one
from tests.integration.db.embedding_builders import (
    GEMINI,
    OPENAI,
    embedding_store_for,
    seed_repositories,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def store(pg_engine: AsyncEngine) -> AsyncIterator[PostgresEmbeddingStore]:
    async with embedding_store_for(pg_engine) as s:
        yield s


def _load_migration() -> ModuleType:
    path = MIGRATIONS_DIR / "versions" / "0002_embeddings.py"
    spec = importlib.util.spec_from_file_location("migration_0002_embeddings", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _hnsw_indexes(engine: AsyncEngine) -> dict[str, str]:
    rows = await fetch_all(
        engine,
        "SELECT indexname, indexdef FROM pg_indexes "
        "WHERE schemaname = 'public' AND indexname LIKE 'ix\\_eie\\_hnsw\\_%'",
    )
    return {row["indexname"]: row["indexdef"] for row in rows}


async def test_extension_and_tables_exist(pg_engine: AsyncEngine) -> None:
    ext = await fetch_one(pg_engine, "SELECT extversion FROM pg_extension WHERE extname = 'vector'")
    assert ext["extversion"]
    tables = {
        row["table_name"]
        for row in await fetch_all(
            pg_engine,
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
        )
    }
    assert set(EMBEDDING_TABLES) <= tables
    assert set(_load_migration().M2_TABLES) == set(EMBEDDING_TABLES)


async def test_vector_columns_are_768_dimensional(pg_engine: AsyncEngine) -> None:
    rows = await fetch_all(
        pg_engine,
        "SELECT c.relname AS table_name, a.attname AS column_name, "
        "format_type(a.atttypid, a.atttypmod) AS type "
        "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND a.attnum > 0 AND NOT a.attisdropped "
        "AND format_type(a.atttypid, a.atttypmod) LIKE 'vector%'",
    )
    assert {(r["table_name"], r["column_name"], r["type"]) for r in rows} == {
        ("embedding_cache", "embedding", "vector(768)"),
        ("embedding_index_entries", "embedding", "vector(768)"),
        ("query_cache", "embedding", "vector(768)"),
    }


async def test_schema_matches_models(pg_engine: AsyncEngine) -> None:
    assert embedding_models.EmbeddingCache.__table__ is Base.metadata.tables["embedding_cache"]

    def _diff(connection: Connection) -> list[Any]:
        context = MigrationContext.configure(
            connection, opts={"compare_type": True, "compare_server_default": True}
        )
        return list(compare_metadata(context, Base.metadata))

    async with pg_engine.connect() as conn:
        diff = await conn.run_sync(_diff)
    assert diff == []


def test_frozen_migration_enums_match_application_enums() -> None:
    migration = _load_migration()
    assert tuple(Provider) == migration.PROVIDERS
    assert tuple(Representation) == migration.REPRESENTATIONS
    assert tuple(SubjectKind) == migration.SUBJECT_KINDS
    assert tuple(LedgerStatus) == migration.LEDGER_STATUSES
    assert tuple(EmbeddingRunStatus) == migration.EMBEDDING_RUN_STATUSES
    assert migration.down_revision == "0001_initial"


async def test_constraints_reject_invalid_rows(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore, store: PostgresEmbeddingStore
) -> None:
    await seed_repositories(pg_store, [100])
    bad_statements = [
        # dimensions fixed at 768
        "INSERT INTO embedding_spaces (space_key, provider, model_id, dimensions, "
        "format_version, max_input_tokens, price_per_mtok_usd) "
        "VALUES ('m:1536:f1', 'openai', 'm', 1536, 'f1', 8192, 0.13)",
        # both subjects set
        "INSERT INTO embedding_documents (subject_kind, repository_id, external_repository_id, "
        "builder_version, representation, chunk_index, title, text, text_sha256, char_count) "
        "VALUES ('catalog', 100, 100, 'v1', 'profile', 0, 't', 'x', repeat('0', 64), 1)",
        # subject kind does not match the subject column
        "INSERT INTO embedding_documents (subject_kind, repository_id, builder_version, "
        "representation, chunk_index, title, text, text_sha256, char_count) "
        "VALUES ('external', 100, 'v1', 'profile', 0, 't', 'x', repeat('0', 64), 1)",
        # profile must use chunk_index 0
        "INSERT INTO embedding_documents (subject_kind, repository_id, builder_version, "
        "representation, chunk_index, title, text, text_sha256, char_count) "
        "VALUES ('catalog', 100, 'v1', 'profile', 2, 't', 'x', repeat('0', 64), 1)",
    ]
    for sql in bad_statements:
        with pytest.raises(IntegrityError):
            async with pg_engine.begin() as conn:
                await conn.execute(text(sql))

    insert_current = (
        "INSERT INTO embedding_documents (subject_kind, repository_id, builder_version, "
        "representation, chunk_index, title, text, text_sha256, char_count, is_current) "
        "VALUES ('catalog', 100, 'v1', 'chunk', 0, 't', :body, repeat('0', 64), 1, :current)"
    )
    async with pg_engine.begin() as conn:
        await conn.execute(text(insert_current), {"body": "a", "current": True})
        await conn.execute(text(insert_current), {"body": "b", "current": False})
    with pytest.raises(IntegrityError):  # only one CURRENT row per key
        async with pg_engine.begin() as conn:
            await conn.execute(text(insert_current), {"body": "c", "current": True})


async def test_ensure_space_creates_partial_hnsw_indexes_idempotently(
    pg_engine: AsyncEngine, store: PostgresEmbeddingStore
) -> None:
    await store.ensure_space(GEMINI)
    await store.ensure_space(GEMINI)  # idempotent
    indexes = await _hnsw_indexes(pg_engine)
    expected = {
        hnsw_index_name(GEMINI.space_key, rep, builder): (rep, builder)
        for rep in Representation
        for builder in ("v1", "v1-ki")
    }
    assert set(indexes) == set(expected)
    for name, (rep, builder) in expected.items():
        definition = indexes[name]
        assert "USING hnsw (embedding vector_cosine_ops)" in definition
        assert "m='16'" in definition and "ef_construction='64'" in definition
        assert f"space_key = '{GEMINI.space_key}'::text" in definition
        assert f"representation = '{rep.value}'::text" in definition
        assert f"builder_version = '{builder}'::text" in definition
        assert "is_active" in definition

    await store.ensure_space(OPENAI, builder_versions=["v2"])
    assert len(await _hnsw_indexes(pg_engine)) == 6

    space = await fetch_one(
        pg_engine, "SELECT * FROM embedding_spaces WHERE space_key = :k", k=GEMINI.space_key
    )
    assert space["provider"] == "gemini"
    assert space["dimensions"] == 768
    assert space["distance"] == "cosine"
    assert space["active"] is True


async def test_new_format_version_retires_the_old_space(
    pg_engine: AsyncEngine, store: PostgresEmbeddingStore
) -> None:
    await store.ensure_space(GEMINI)
    await store.ensure_space(OPENAI)
    await store.ensure_space(GEMINI.model_copy(update={"format_version": "f2"}))
    rows = await fetch_all(pg_engine, "SELECT space_key, active FROM embedding_spaces")
    assert {r["space_key"]: r["active"] for r in rows} == {
        "gemini-embedding-2:768:f1": False,
        "gemini-embedding-2:768:f2": True,
        "text-embedding-3-large:768:f1": True,
    }


async def test_ensure_space_validates_identifiers_and_dimensions(
    pg_engine: AsyncEngine, store: PostgresEmbeddingStore
) -> None:
    with pytest.raises(ValueError, match="invalid space key"):
        await store.ensure_space(GEMINI.model_copy(update={"model_id": "x'; DROP TABLE r; --"}))
    with pytest.raises(ValueError, match="invalid builder version"):
        await store.ensure_space(GEMINI, builder_versions=["v1' OR true"])
    with pytest.raises(ValueError, match="768"):
        await store.ensure_space(GEMINI.model_copy(update={"dimensions": 1536}))
    assert await _hnsw_indexes(pg_engine) == {}
    assert (await fetch_one(pg_engine, "SELECT count(*) AS n FROM embedding_spaces"))["n"] == 0


def test_ddl_quotes_values_and_uses_safe_names(pg_engine: AsyncEngine) -> None:
    ddl = hnsw_index_ddl(
        "a.b:768:f-1", Representation.CHUNK, "v1-ki", pg_engine.sync_engine.dialect
    )
    name = hnsw_index_name("a.b:768:f-1", Representation.CHUNK, "v1-ki")
    assert name.startswith("ix_eie_hnsw_") and len(name) == len("ix_eie_hnsw_") + 8
    assert f"CREATE INDEX IF NOT EXISTS {name} ON embedding_index_entries" in ddl
    assert "space_key = 'a.b:768:f-1'" in ddl
    assert "builder_version = 'v1-ki'" in ddl
