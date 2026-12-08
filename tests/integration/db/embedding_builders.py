"""Builders and helpers for the M2 embedding-store integration tests."""

from __future__ import annotations

import math
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_models import (
    EMBEDDING_TABLES,
    HNSW_INDEX_PREFIX,
    TOKEN_COUNT_TABLES,
)
from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.documents.source_key import source_key
from git_affinity.schemas.domain import EligibilityStatus, RejectionReason
from git_affinity.schemas.embedding_protocols import CacheEntry, StoredDocument
from git_affinity.schemas.embeddings import (
    EmbeddingVector,
    Provider,
    Representation,
    SectionKind,
    SourceDocument,
    SpaceSpec,
    SubjectKind,
    sha256_text,
)
from git_affinity.schemas.runs import RunType
from tests.integration.db.builders import make_org, make_params, make_repo

DIM = 768
HASH_A = "a" * 64
HASH_B = "b" * 64

GEMINI = SpaceSpec(
    provider=Provider.GEMINI,
    model_id="gemini-embedding-2",
    dimensions=DIM,
    format_version="f1",
    max_input_tokens=2048,
    price_per_mtok_usd=0.20,
)
OPENAI = SpaceSpec(
    provider=Provider.OPENAI,
    model_id="text-embedding-3-large",
    dimensions=DIM,
    format_version="f1",
    max_input_tokens=8192,
    price_per_mtok_usd=0.13,
)


@asynccontextmanager
async def embedding_store_for(engine: AsyncEngine) -> AsyncIterator[PostgresEmbeddingStore]:
    """Clean M2 tables before the test; drop runtime HNSW indexes afterwards so the
    schema-vs-models comparison in test_migrations.py stays exact."""
    async with engine.begin() as conn:
        tables = ", ".join((*EMBEDDING_TABLES, *TOKEN_COUNT_TABLES))
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    try:
        yield PostgresEmbeddingStore(engine)
    finally:
        await drop_runtime_hnsw_indexes(engine)


async def drop_runtime_hnsw_indexes(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        names = (
            await conn.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = 'public' AND indexname LIKE :prefix"
                ),
                {"prefix": f"{HNSW_INDEX_PREFIX}%"},
            )
        ).scalars()
        for name in list(names):
            assert name.startswith(HNSW_INDEX_PREFIX) and name.replace("_", "").isalnum()
            await conn.exec_driver_sql(f"DROP INDEX IF EXISTS {name}")


# --- vectors ----------------------------------------------------------------------------


def unit(axis: int) -> list[float]:
    values = [0.0] * DIM
    values[axis] = 1.0
    return values


def mix(weights: dict[int, float]) -> list[float]:
    """Unit-normalised combination of basis vectors."""
    norm = math.sqrt(sum(w * w for w in weights.values()))
    values = [0.0] * DIM
    for axis, weight in weights.items():
        values[axis] = weight / norm
    return values


# --- catalogue / subjects ------------------------------------------------------------


async def seed_repositories(
    ingestion: PostgresIngestionStore,
    ids: Sequence[int],
    *,
    rejected: Sequence[int] = (),
    content_hash: str = HASH_A,
) -> None:
    run = await ingestion.create_run(RunType.DISCOVER, make_params())
    repos = []
    for github_id in ids:
        overrides: dict[str, Any] = {"content_hash": content_hash}
        if github_id in rejected:
            overrides["eligibility_status"] = EligibilityStatus.REJECTED
            overrides["rejection_reasons"] = (RejectionReason.FORK,)
        repos.append(make_repo(github_id, **overrides))
    await ingestion.persist_batch(run.id, organizations=[make_org()], repositories=repos)


async def seed_external(engine: AsyncEngine, github_id: int) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO external_repositories (github_id, full_name, content_hash, source) "
                "VALUES (:id, :name, :hash, 'starred')"
            ),
            {"id": github_id, "name": f"someone/ext-{github_id}", "hash": HASH_A},
        )


async def set_content_hash(engine: AsyncEngine, github_id: int, content_hash: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE repositories SET content_hash = :h WHERE github_id = :id"),
            {"h": content_hash, "id": github_id},
        )


def key_for(subject_id: int, content_hash: str | None = HASH_A) -> str:
    """Source key of a repository seeded by `seed_repositories` (acme/repo-N, Python, MIT)."""
    return source_key(content_hash, f"acme/repo-{subject_id}", "acme", "Python", "MIT")


def make_doc(
    subject_id: int,
    representation: Representation = Representation.PROFILE,
    chunk_index: int = 0,
    *,
    body: str | None = None,
    title: str | None = None,
    builder: str = "v1",
    kind: SubjectKind = SubjectKind.CATALOG,
    source_hash: str | None = HASH_A,
) -> SourceDocument:
    chunk = representation is Representation.CHUNK
    return SourceDocument(
        subject_kind=kind,
        subject_id=subject_id,
        builder_version=builder,
        representation=representation,
        chunk_index=chunk_index,
        section_kind=SectionKind.USAGE if chunk else None,
        section_title="Usage" if chunk else None,
        title=title or f"acme/repo-{subject_id}",
        text=body or f"{representation.value} {chunk_index} of {subject_id}",
        # `source_hash` is the repository content hash the document was built from.
        source_content_hash=None if source_hash is None else key_for(subject_id, source_hash),
    )


def cache_entry(input_sha256: str, vector: list[float], *, tokens: int = 10) -> CacheEntry:
    return CacheEntry(
        input_sha256=input_sha256,
        vector=EmbeddingVector(values=vector, input_tokens=tokens, tokens_estimated=False),
        original_tokens=tokens,
        truncated=False,
        model_version="test-model-1",
    )


async def register_one(store: PostgresEmbeddingStore, doc: SourceDocument) -> StoredDocument:
    (stored,) = [
        d
        for d in await store.register_documents(
            doc.subject_kind, doc.subject_id, doc.builder_version, [doc]
        )
        if d.doc.representation is doc.representation and d.doc.chunk_index == doc.chunk_index
    ]
    return stored


async def index_document(
    store: PostgresEmbeddingStore,
    run_id: UUID,
    space_key: str,
    stored: StoredDocument,
    vector: list[float],
    *,
    input_sha256: str | None = None,
) -> int:
    sha = input_sha256 or sha256_text(f"{space_key}|{stored.id}|{stored.doc.text_sha256}")
    return await store.store_vectors_and_index(
        run_id, space_key, cache_entries=[cache_entry(sha, vector)], index=[(stored.id, sha)]
    )
