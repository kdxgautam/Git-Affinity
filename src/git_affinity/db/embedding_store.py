"""PostgreSQL implementation of `EmbeddingStoreProtocol` (design sections 4, 5 and 8).

Semantics:
- Cache vs membership: `embedding_cache` is keyed by (space, sha256 of the exact provider
  input) and is never searched; `embedding_index_entries` is keyed by (space, document)
  and copies the cached vector. Several entries may share one cache row.
- Staleness: `register_documents` supersedes changed documents and deactivates their
  index entries in the same transaction that inserts the replacements. `search` also
  requires `documents.source_content_hash` to equal the repository's current source key
  (`documents.source_key`: content hash + full name + organisation + language + license),
  so a repository whose content or profile metadata changed is hidden even before
  re-registration.
- Catalogue only: `current_documents`, `unindexed_documents` and `search` consider
  `subject_kind = 'catalog'` documents only. External subjects can be registered and
  indexed (`store_vectors_and_index`) but are never listed or searched here.
- Budget: `reserve_spend` serialises every reservation (all runs, all spaces) with
  `pg_advisory_xact_lock(hashtext('git_affinity.spend'))`. Spent = committed actuals +
  reserved and unknown estimates. Amounts are NUMERIC(14, 8), rounded up.
- HNSW: `ensure_space` creates one partial HNSW index per (space, representation,
  builder) at runtime. With `exact=False`, extra filters (eligibility, content hash,
  `repository_ids`) are applied after the index scan, so fewer than `limit` rows can be
  returned even with `hnsw.iterative_scan = strict_order` (pgvector >= 0.8). Evaluation
  therefore defaults to `exact=True` with a `repository_ids` filter.

Database errors are re-raised as `PersistenceError`. Argument errors raise `ValueError`;
`SpendLimitExceededError`, `RunNotFoundError` and `RunNotResumableError` propagate.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from decimal import ROUND_CEILING, Decimal
from typing import Any, Final, cast

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Table,
    Text,
    bindparam,
    literal,
    literal_column,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Dialect, RowMapping
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql import func

from git_affinity.db.embedding_models import (
    EMBEDDING_DIMENSIONS,
    HNSW_INDEX_PREFIX,
    EmbeddingCache,
    EmbeddingDocument,
    EmbeddingIndexEntry,
    EmbeddingRequest,
    EmbeddingRun,
    EmbeddingSpace,
    EmbeddingTokenCount,
    QueryCache,
    SpendLedger,
)
from git_affinity.db.locks import LockGuard, held_advisory_lock
from git_affinity.db.models import Repository
from git_affinity.db.store import _chunks, _db_errors, _utc, _utc_opt
from git_affinity.documents.source_key import source_key_sql
from git_affinity.errors import RunNotFoundError, RunNotResumableError, SpendLimitExceededError
from git_affinity.schemas.embedding_protocols import CacheEntry, IndexHit, StoredDocument
from git_affinity.schemas.embeddings import (
    EmbeddingRunCounters,
    EmbeddingRunRecord,
    EmbeddingRunStatus,
    EmbeddingVector,
    LedgerStatus,
    Representation,
    SectionKind,
    SourceDocument,
    SpaceSpec,
    SubjectKind,
)

logger = logging.getLogger(__name__)

SPACES = cast(Table, EmbeddingSpace.__table__)
TOKENS = cast(Table, EmbeddingTokenCount.__table__)
DOCS = cast(Table, EmbeddingDocument.__table__)
CACHE = cast(Table, EmbeddingCache.__table__)
ENTRIES = cast(Table, EmbeddingIndexEntry.__table__)
LEDGER = cast(Table, SpendLedger.__table__)
REQUESTS = cast(Table, EmbeddingRequest.__table__)
EMB_RUNS = cast(Table, EmbeddingRun.__table__)
QUERIES = cast(Table, QueryCache.__table__)
REPOS = cast(Table, Repository.__table__)

DEFAULT_BUILDER_VERSIONS: Final[tuple[str, ...]] = ("v1", "v1-ki")
HNSW_M: Final = 16
HNSW_EF_CONSTRUCTION: Final = 64
EF_SEARCH_RANGE: Final = (1, 1000)  # pgvector's accepted hnsw.ef_search range
MAX_SEARCH_LIMIT: Final = 10_000
SOURCE_KEY_R: Final = source_key_sql("r")

_SPACE_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_BUILDER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_SPACE_LOCK_NAMESPACE = "git_affinity.space:"
_DOCS_LOCK_NAMESPACE = "git_affinity.docs:"
_USD_QUANTUM = Decimal("0.00000001")
_CACHE_INSERT_CHUNK = 200
_DOC_INSERT_CHUNK = 500
_COUNTED = (LedgerStatus.RESERVED.value, LedgerStatus.UNKNOWN.value)
_SETTLEABLE = (LedgerStatus.RESERVED.value, LedgerStatus.UNKNOWN.value)


# --- validation and conversion helpers ------------------------------------------------


def validate_space_key(space_key: str) -> str:
    if not _SPACE_KEY_RE.fullmatch(space_key):
        raise ValueError(f"invalid space key {space_key!r}")
    return space_key


def validate_builder_version(builder_version: str) -> str:
    if not _BUILDER_RE.fullmatch(builder_version):
        raise ValueError(f"invalid builder version {builder_version!r}")
    return builder_version


def hnsw_index_name(space_key: str, representation: Representation, builder_version: str) -> str:
    digest = hashlib.sha256(
        f"{space_key}\x1f{representation.value}\x1f{builder_version}".encode()
    ).hexdigest()
    return f"{HNSW_INDEX_PREFIX}{digest[:8]}"


def _sql_literal(value: str, dialect: Dialect) -> str:
    """Render a quoted SQL string literal with the dialect's escaping."""
    compiled = literal(value, Text()).compile(
        dialect=dialect, compile_kwargs={"literal_binds": True}
    )
    return str(compiled)


def hnsw_index_ddl(
    space_key: str, representation: Representation, builder_version: str, dialect: Dialect
) -> str:
    validate_space_key(space_key)
    validate_builder_version(builder_version)
    name = hnsw_index_name(space_key, representation, builder_version)
    return (
        f"CREATE INDEX IF NOT EXISTS {name} ON embedding_index_entries "
        f"USING hnsw (embedding vector_cosine_ops) "
        f"WITH (m = {HNSW_M}, ef_construction = {HNSW_EF_CONSTRUCTION}) "
        f"WHERE space_key = {_sql_literal(space_key, dialect)} "
        f"AND representation = {_sql_literal(representation.value, dialect)} "
        f"AND builder_version = {_sql_literal(builder_version, dialect)} "
        f"AND is_active"
    )


def _check_vector(values: Sequence[float]) -> list[float]:
    if len(values) != EMBEDDING_DIMENSIONS:
        raise ValueError(f"expected a {EMBEDDING_DIMENSIONS}-dimensional vector, got {len(values)}")
    vector = [float(v) for v in values]
    if not all(math.isfinite(v) for v in vector):
        raise ValueError("vector contains non-finite values")
    return vector


def _usd(value: float, what: str) -> Decimal:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{what} must be a finite non-negative amount")
    return Decimal(repr(float(value))).quantize(_USD_QUANTUM, rounding=ROUND_CEILING)


def _limit(value: float, what: str) -> Decimal:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{what} must be a finite non-negative amount")
    return Decimal(repr(float(value)))


def _jsonable(value: Any) -> Any:
    """Round-trip through JSON so JSONB never fails on datetimes/UUIDs/enums."""
    return json.loads(json.dumps(value, default=str))


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolation percentile (numpy's default); None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _stored_document(row: RowMapping) -> StoredDocument:
    kind = SubjectKind(row["subject_kind"])
    subject_id = (
        row["repository_id"] if kind is SubjectKind.CATALOG else row["external_repository_id"]
    )
    section = row["section_kind"]
    return StoredDocument(
        id=row["id"],
        doc=SourceDocument(
            subject_kind=kind,
            subject_id=subject_id,
            builder_version=row["builder_version"],
            representation=Representation(row["representation"]),
            chunk_index=row["chunk_index"],
            section_kind=SectionKind(section) if section is not None else None,
            section_title=row["section_title"],
            title=row["title"],
            text=row["text"],
            source_content_hash=row["source_content_hash"],
        ),
    )


def _document_row(doc: SourceDocument) -> dict[str, Any]:
    catalog = doc.subject_kind is SubjectKind.CATALOG
    return {
        "subject_kind": doc.subject_kind.value,
        "repository_id": doc.subject_id if catalog else None,
        "external_repository_id": None if catalog else doc.subject_id,
        "builder_version": doc.builder_version,
        "representation": doc.representation.value,
        "chunk_index": doc.chunk_index,
        "section_kind": doc.section_kind.value if doc.section_kind is not None else None,
        "section_title": doc.section_title,
        "title": doc.title,
        "text": doc.text,
        "text_sha256": doc.text_sha256,
        "source_content_hash": doc.source_content_hash,
        "char_count": len(doc.text),
        "is_current": True,
    }


def _run_record(row: RowMapping) -> EmbeddingRunRecord:
    return EmbeddingRunRecord(
        id=row["id"],
        space_key=row["space_key"],
        builder_version=row["builder_version"],
        scope=row["scope"],
        status=EmbeddingRunStatus(row["status"]),
        counters=EmbeddingRunCounters.model_validate(row["counters"] or {}),
        started_at=_utc(row["started_at"]),
        completed_at=_utc_opt(row["completed_at"]),
    )


_DOC_COLUMNS = (
    DOCS.c.id,
    DOCS.c.subject_kind,
    DOCS.c.repository_id,
    DOCS.c.external_repository_id,
    DOCS.c.builder_version,
    DOCS.c.representation,
    DOCS.c.chunk_index,
    DOCS.c.section_kind,
    DOCS.c.section_title,
    DOCS.c.title,
    DOCS.c.text,
    DOCS.c.source_content_hash,
)

# Defence in depth if a web or worker caller forgets its per-scope ceiling.
# Other operator-initiated CLI/benchmark work has independent explicit budgets.
_PUBLIC_DAY_LIMITS: Final = {
    "search": Decimal("0.10"),
    "catalogue-daily-gemini": Decimal("0.10"),
    "recommend-external": Decimal("0.50"),
}
_PUBLIC_DAY_TOTAL: Final = sum(_PUBLIC_DAY_LIMITS.values(), Decimal(0))


def _budget_blocked(reason: str) -> SpendLimitExceededError:
    logger.warning(
        "embedding reservation refused",
        extra={"ctx": {"event": "embedding_budget_exhausted", "reason": reason}},
    )
    return SpendLimitExceededError(reason)


_SPENT_CASE = (
    "CASE WHEN status = 'committed' THEN actual_usd "
    "WHEN status IN ('reserved', 'unknown') THEN estimated_usd ELSE 0 END"
)

_ACTIVATE_SQL = text(
    """
    INSERT INTO embedding_index_entries (
        space_key, document_id, representation, builder_version, subject_kind,
        repository_id, external_repository_id, input_sha256, embedding, is_active,
        run_id, created_at, deactivated_at
    )
    SELECT c.space_key, d.id, d.representation, d.builder_version, d.subject_kind,
           d.repository_id, d.external_repository_id, c.input_sha256, c.embedding, true,
           CAST(:run_id AS uuid), now(), NULL
    FROM unnest(CAST(:document_ids AS bigint[]), CAST(:input_sha256s AS text[]))
         AS i(document_id, input_sha256)
    JOIN embedding_documents d ON d.id = i.document_id AND d.is_current
    JOIN embedding_cache c
      ON c.space_key = CAST(:space_key AS text) AND c.input_sha256 = i.input_sha256
    ON CONFLICT (space_key, document_id) DO UPDATE SET
        input_sha256 = EXCLUDED.input_sha256,
        embedding = EXCLUDED.embedding,
        is_active = true,
        deactivated_at = NULL,
        run_id = EXCLUDED.run_id
    RETURNING document_id
    """
)


def _search_sql(*, filter_ids: bool, exact: bool) -> str:
    ids_clause = (
        "AND e.repository_id = ANY(CAST(:repository_ids AS bigint[]))" if filter_ids else ""
    )
    # A secondary sort key makes exact results deterministic but would prevent an HNSW
    # index scan, so it is only added for exact search.
    tie_break = ", e.document_id" if exact else ""
    return f"""
    SELECT e.repository_id, e.document_id, e.representation, d.chunk_index,
           e.embedding <=> CAST(:query AS vector) AS distance
    FROM embedding_index_entries e
    JOIN embedding_documents d ON d.id = e.document_id
    JOIN repositories r ON r.github_id = e.repository_id
    WHERE e.space_key = :space_key
      AND e.builder_version = :builder_version
      AND e.representation = :representation
      AND e.is_active
      AND d.is_current
      AND e.subject_kind = 'catalog'
      AND r.eligibility_status = 'eligible'
      AND d.source_content_hash = {SOURCE_KEY_R}
      {ids_clause}
    ORDER BY e.embedding <=> CAST(:query AS vector){tie_break}
    LIMIT :limit
    """  # noqa: S608 - only fixed fragments are interpolated; values are bind parameters


# --- store ----------------------------------------------------------------------------


class PostgresEmbeddingStore:
    """`EmbeddingStoreProtocol` on PostgreSQL + pgvector via SQLAlchemy Core + asyncpg."""

    def __init__(self, engine: AsyncEngine, *, lock_heartbeat_seconds: float = 30.0) -> None:
        self._engine = engine
        self.lock_heartbeat_seconds = lock_heartbeat_seconds

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    # Spaces / documents ----------------------------------------------------------------

    async def ensure_space(
        self, space: SpaceSpec, *, builder_versions: Sequence[str] = DEFAULT_BUILDER_VERSIONS
    ) -> None:
        """Upsert the space row (other format versions of the same model become
        inactive) and create its partial HNSW indexes for each builder version."""
        key = validate_space_key(space.space_key)
        builders = [validate_builder_version(b) for b in builder_versions]
        if space.dimensions != EMBEDDING_DIMENSIONS:
            raise ValueError(
                f"space {key!r} has {space.dimensions} dimensions; "
                f"the schema supports {EMBEDDING_DIMENSIONS} only"
            )
        insert_stmt = pg_insert(SPACES).values(
            space_key=key,
            provider=space.provider.value,
            model_id=space.model_id,
            dimensions=space.dimensions,
            format_version=space.format_version,
            max_input_tokens=space.max_input_tokens,
            price_per_mtok_usd=Decimal(repr(space.price_per_mtok_usd)),
            active=True,
        )
        ex = insert_stmt.excluded
        upsert = insert_stmt.on_conflict_do_update(
            index_elements=[SPACES.c.space_key],
            set_={
                "provider": ex.provider,
                "max_input_tokens": ex.max_input_tokens,
                "price_per_mtok_usd": ex.price_per_mtok_usd,
                "active": True,
            },
        )
        retire_others = (
            update(SPACES)
            .where(
                SPACES.c.provider == space.provider.value,
                SPACES.c.model_id == space.model_id,
                SPACES.c.dimensions == space.dimensions,
                SPACES.c.space_key != key,
                SPACES.c.active,
            )
            .values(active=False)
        )
        async with _db_errors("ensure_space"), self._engine.begin() as conn:
            # Serialises concurrent CREATE INDEX IF NOT EXISTS (which can otherwise race).
            await conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('git_affinity.ensure_space'))")
            )
            await conn.execute(upsert)
            await conn.execute(retire_others)
            for builder in builders:
                for representation in Representation:
                    # exec_driver_sql: the DDL holds ':' inside quoted literals, which
                    # text() would misread as bind parameters.
                    await conn.exec_driver_sql(
                        hnsw_index_ddl(key, representation, builder, conn.dialect)
                    )

    async def register_documents(
        self,
        subject_kind: SubjectKind,
        subject_id: int,
        builder_version: str,
        documents: Sequence[SourceDocument],
    ) -> list[StoredDocument]:
        keys: set[tuple[str, int]] = set()
        for doc in documents:
            if (doc.subject_kind, doc.subject_id, doc.builder_version) != (
                subject_kind,
                subject_id,
                builder_version,
            ):
                raise ValueError("every document must belong to the given subject and builder")
            key = (doc.representation.value, doc.chunk_index)
            if key in keys:
                raise ValueError(f"duplicate document key {key} for subject {subject_id}")
            keys.add(key)

        catalog = subject_kind is SubjectKind.CATALOG
        subject_column = DOCS.c.repository_id if catalog else DOCS.c.external_repository_id
        subject_filter = (
            DOCS.c.subject_kind == subject_kind.value,
            subject_column == subject_id,
            DOCS.c.builder_version == builder_version,
            DOCS.c.is_current,
        )
        lock_key = f"{_DOCS_LOCK_NAMESPACE}{subject_kind.value}:{subject_id}:{builder_version}"

        async with _db_errors("register_documents"), self._engine.begin() as conn:
            await conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": lock_key}
            )
            existing_rows = (
                (
                    await conn.execute(
                        select(
                            DOCS.c.id,
                            DOCS.c.representation,
                            DOCS.c.chunk_index,
                            DOCS.c.text_sha256,
                            DOCS.c.source_content_hash,
                        )
                        .where(*subject_filter)
                        .with_for_update()
                    )
                )
                .mappings()
                .all()
            )
            existing = {(row["representation"], row["chunk_index"]): row for row in existing_rows}

            kept: set[tuple[str, int]] = set()
            new_docs: list[SourceDocument] = []
            for doc in documents:
                key = (doc.representation.value, doc.chunk_index)
                row = existing.get(key)
                if (
                    row is not None
                    and row["text_sha256"] == doc.text_sha256
                    and row["source_content_hash"] == doc.source_content_hash
                ):
                    kept.add(key)
                else:
                    new_docs.append(doc)

            superseded = [row["id"] for key, row in existing.items() if key not in kept]
            if superseded:
                await conn.execute(
                    update(DOCS)
                    .where(DOCS.c.id.in_(superseded))
                    .values(is_current=False, superseded_at=func.now())
                )
                await conn.execute(
                    update(ENTRIES)
                    .where(ENTRIES.c.document_id.in_(superseded), ENTRIES.c.is_active)
                    .values(is_active=False, deactivated_at=func.now())
                )
            for chunk in _chunks(new_docs, _DOC_INSERT_CHUNK):
                await conn.execute(pg_insert(DOCS).values([_document_row(doc) for doc in chunk]))

            current = (
                (
                    await conn.execute(
                        select(*_DOC_COLUMNS)
                        .where(*subject_filter)
                        .order_by(DOCS.c.representation, DOCS.c.chunk_index)
                    )
                )
                .mappings()
                .all()
            )
        return [_stored_document(row) for row in current]

    async def current_documents(
        self,
        builder_version: str,
        *,
        repository_ids: Sequence[int] | None = None,
        representations: Sequence[Representation] | None = None,
    ) -> list[StoredDocument]:
        """Current catalogue documents (external subjects are not listed)."""
        stmt = select(*_DOC_COLUMNS).where(
            DOCS.c.subject_kind == SubjectKind.CATALOG.value,
            DOCS.c.builder_version == builder_version,
            DOCS.c.is_current,
        )
        if repository_ids is not None:
            stmt = stmt.where(DOCS.c.repository_id.in_(list(set(repository_ids))))
        if representations is not None:
            stmt = stmt.where(DOCS.c.representation.in_([r.value for r in representations]))
        stmt = stmt.order_by(DOCS.c.repository_id, DOCS.c.representation, DOCS.c.chunk_index)
        async with _db_errors("current_documents"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).mappings().all()
        return [_stored_document(row) for row in rows]

    async def unindexed_documents(
        self, space_key: str, builder_version: str, *, repository_ids: Sequence[int] | None
    ) -> list[StoredDocument]:
        """Current catalogue documents without an active entry in `space_key`.

        Documents whose `source_content_hash` no longer matches the repository's
        `content_hash` are excluded: they would never be searchable, so embedding them
        would waste budget (re-register the repository first).
        """
        active_entry = (
            select(literal(1))
            .where(
                ENTRIES.c.space_key == space_key,
                ENTRIES.c.document_id == DOCS.c.id,
                ENTRIES.c.is_active,
            )
            .exists()
        )
        stmt = (
            select(*_DOC_COLUMNS)
            .join(REPOS, REPOS.c.github_id == DOCS.c.repository_id)
            .where(
                DOCS.c.subject_kind == SubjectKind.CATALOG.value,
                DOCS.c.builder_version == builder_version,
                DOCS.c.is_current,
                DOCS.c.source_content_hash == literal_column(source_key_sql("repositories")),
                ~active_entry,
            )
            .order_by(DOCS.c.repository_id, DOCS.c.representation, DOCS.c.chunk_index)
        )
        if repository_ids is not None:
            stmt = stmt.where(DOCS.c.repository_id.in_(list(set(repository_ids))))
        async with _db_errors("unindexed_documents"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).mappings().all()
        return [_stored_document(row) for row in rows]

    # Cache / index -----------------------------------------------------------------------

    async def get_cached(
        self, space_key: str, input_sha256s: Sequence[str]
    ) -> dict[str, CacheEntry]:
        if not input_sha256s:
            return {}
        stmt = select(CACHE).where(
            CACHE.c.space_key == space_key, CACHE.c.input_sha256.in_(list(set(input_sha256s)))
        )
        async with _db_errors("get_cached"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).mappings().all()
        return {
            row["input_sha256"]: CacheEntry(
                input_sha256=row["input_sha256"],
                vector=EmbeddingVector(
                    values=list(row["embedding"]),
                    input_tokens=row["input_tokens"],
                    tokens_estimated=row["tokens_estimated"],
                    provider_truncated=row["provider_truncated"],
                ),
                original_tokens=row["original_tokens"],
                truncated=row["truncated"],
                model_version=row["model_version"],
            )
            for row in rows
        }

    async def store_vectors_and_index(
        self,
        run_id: uuid.UUID,
        space_key: str,
        *,
        cache_entries: Sequence[CacheEntry],
        index: Sequence[tuple[int, str]],
    ) -> int:
        """One transaction. Cache rows: INSERT ... ON CONFLICT DO NOTHING (an existing
        vector is never replaced). Index entries: upserted and activated only for
        documents that are still current; others are skipped. Every referenced input
        must be cached (in this call or before), otherwise ValueError and rollback."""
        cache_rows: dict[str, dict[str, Any]] = {}
        for entry in cache_entries:
            cache_rows[entry.input_sha256] = {
                "space_key": space_key,
                "input_sha256": entry.input_sha256,
                "embedding": _check_vector(entry.vector.values),
                "input_tokens": entry.vector.input_tokens,
                "tokens_estimated": entry.vector.tokens_estimated,
                "original_tokens": entry.original_tokens,
                "truncated": entry.truncated,
                "provider_truncated": entry.vector.provider_truncated,
                "model_version": entry.model_version,
                "run_id": run_id,
            }
        targets: dict[int, str] = dict(index)  # last pair wins for a repeated document

        async with _db_errors("store_vectors_and_index"), self._engine.begin() as conn:
            for chunk in _chunks(list(cache_rows.values()), _CACHE_INSERT_CHUNK):
                await conn.execute(pg_insert(CACHE).values(list(chunk)).on_conflict_do_nothing())
            if not targets:
                return 0
            wanted = sorted(set(targets.values()))
            present = set(
                (
                    await conn.execute(
                        select(CACHE.c.input_sha256).where(
                            CACHE.c.space_key == space_key, CACHE.c.input_sha256.in_(wanted)
                        )
                    )
                ).scalars()
            )
            missing = [sha for sha in wanted if sha not in present]
            if missing:
                raise ValueError(
                    f"{len(missing)} index inputs have no cached vector in {space_key!r}"
                )
            document_ids = sorted(targets)
            activated = (
                await conn.execute(
                    _ACTIVATE_SQL,
                    {
                        "run_id": str(run_id),
                        "space_key": space_key,
                        "document_ids": document_ids,
                        "input_sha256s": [targets[doc_id] for doc_id in document_ids],
                    },
                )
            ).all()
        return len(activated)

    # Budget ledger -----------------------------------------------------------------------

    async def reserve_spend(
        self,
        run_id: uuid.UUID,
        space_key: str,
        estimated_usd: float,
        *,
        run_limit_usd: float,
        total_limit_usd: float,
        daily_scope_limit_usd: float | None = None,
    ) -> int:
        estimate = _usd(estimated_usd, "estimated_usd")
        run_limit = _limit(run_limit_usd, "run_limit_usd")
        total_limit = _limit(total_limit_usd, "total_limit_usd")
        totals_sql = text(
            f"SELECT COALESCE(SUM({_SPENT_CASE}), 0) AS total, "  # noqa: S608 - constant
            f"COALESCE(SUM({_SPENT_CASE}) FILTER (WHERE run_id = CAST(:run_id AS uuid)), 0) "
            "AS run_total FROM spend_ledger"
        )
        async with _db_errors("reserve_spend"), self._engine.begin() as conn:
            await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('git_affinity.spend'))"))
            totals = (await conn.execute(totals_sql, {"run_id": str(run_id)})).mappings().one()
            spent_total = Decimal(totals["total"])
            spent_run = Decimal(totals["run_total"])
            if spent_total + estimate > total_limit:
                raise _budget_blocked(
                    f"total spend limit ${total_limit} reached "
                    f"(counted ${spent_total}, requested ${estimate})"
                )
            if spent_run + estimate > run_limit:
                raise _budget_blocked(
                    f"per-run spend limit ${run_limit} reached "
                    f"(run counted ${spent_run}, requested ${estimate})"
                )
            scope = await conn.scalar(select(EMB_RUNS.c.scope).where(EMB_RUNS.c.id == run_id))
            daily_limit = (
                _limit(daily_scope_limit_usd, "daily_scope_limit_usd")
                if daily_scope_limit_usd is not None
                else None
            )
            if scope in _PUBLIC_DAY_LIMITS:
                public_cap = _PUBLIC_DAY_LIMITS[scope]
                daily_limit = (
                    min(public_cap, daily_limit) if daily_limit is not None else public_cap
                )
                spent_today = await conn.scalar(
                    text(
                        f"SELECT COALESCE(SUM({_SPENT_CASE}),0) FROM spend_ledger "  # noqa: S608
                        "WHERE created_at >= date_trunc('day',now(),'UTC') "
                        "AND run_id IN (SELECT id FROM embedding_runs WHERE scope=ANY(:scopes))"
                    ),
                    {"scopes": list(_PUBLIC_DAY_LIMITS)},
                )
                if Decimal(spent_today or 0) + estimate > _PUBLIC_DAY_TOTAL:
                    raise _budget_blocked("global daily spend limit reached")
            if daily_limit is not None:
                daily = await conn.scalar(
                    text(
                        f"SELECT COALESCE(SUM({_SPENT_CASE}), 0) FROM spend_ledger "  # noqa: S608
                        "WHERE created_at >= date_trunc('day', now(), 'UTC') "
                        "AND run_id IN (SELECT id FROM embedding_runs WHERE scope = "
                        "(SELECT scope FROM embedding_runs WHERE id = :run_id))"
                    ),
                    {"run_id": run_id},
                )
                if Decimal(daily or 0) + estimate > daily_limit:
                    raise _budget_blocked("daily spend limit reached")
            ledger_id = await conn.scalar(
                pg_insert(LEDGER)
                .values(
                    run_id=run_id,
                    space_key=space_key,
                    status=LedgerStatus.RESERVED.value,
                    estimated_usd=estimate,
                )
                .returning(LEDGER.c.id)
            )
        return int(cast(int, ledger_id))

    async def settle_spend(
        self,
        ledger_id: int,
        status: LedgerStatus,
        *,
        actual_usd: float | None = None,
        tokens: int | None = None,
    ) -> None:
        """Settle a `reserved` (or previously expired `unknown`) entry. `committed`
        requires `actual_usd`. Settled `committed`/`released` entries are final."""
        if status is LedgerStatus.RESERVED:
            raise ValueError("cannot settle a ledger entry as 'reserved'")
        if status is LedgerStatus.COMMITTED and actual_usd is None:
            raise ValueError("'committed' requires actual_usd")
        actual = None if actual_usd is None else _usd(actual_usd, "actual_usd")
        stmt = (
            update(LEDGER)
            .where(LEDGER.c.id == ledger_id, LEDGER.c.status.in_(_SETTLEABLE))
            .values(status=status.value, actual_usd=actual, tokens=tokens, settled_at=func.now())
            .returning(LEDGER.c.id)
        )
        async with _db_errors("settle_spend"), self._engine.begin() as conn:
            row = (await conn.execute(stmt)).first()
            if row is None:
                # Idempotent retry: a commit whose acknowledgement was lost.
                current = (
                    await conn.execute(select(LEDGER.c.status).where(LEDGER.c.id == ledger_id))
                ).scalar()
                if current == status.value:
                    return
        if row is None:
            raise ValueError(f"ledger entry {ledger_id} does not exist or is already settled")

    async def expire_stale_reservations(self, older_than_seconds: int) -> int:
        """`reserved` entries older than the threshold become `unknown` (still counted
        at their estimate). A late `settle_spend` on such an entry is still accepted."""
        if older_than_seconds < 0:
            raise ValueError("older_than_seconds must be >= 0")
        stmt = text(
            "UPDATE spend_ledger SET status = 'unknown', settled_at = now() "
            "WHERE status = 'reserved' "
            "AND created_at < now() - make_interval(secs => CAST(:seconds AS double precision))"
        )
        async with _db_errors("expire_stale_reservations"), self._engine.begin() as conn:
            result = await conn.execute(stmt, {"seconds": older_than_seconds})
        return int(result.rowcount)

    async def spend_summary(self) -> dict[str, float]:
        stmt = text(
            "SELECT "
            "COALESCE(SUM(actual_usd) FILTER (WHERE status = 'committed'), 0) AS committed, "
            "COALESCE(SUM(estimated_usd) FILTER (WHERE status = 'reserved'), 0) AS reserved, "
            "COALESCE(SUM(estimated_usd) FILTER (WHERE status = 'unknown'), 0) AS unknown, "
            "COUNT(*) FILTER (WHERE status = 'released') AS released_count "
            "FROM spend_ledger"
        )
        async with _db_errors("spend_summary"), self._engine.connect() as conn:
            row = (await conn.execute(stmt)).mappings().one()
        committed = Decimal(row["committed"])
        reserved = Decimal(row["reserved"])
        unknown = Decimal(row["unknown"])
        return {
            "committed": float(committed),
            "reserved": float(reserved),
            "unknown": float(unknown),
            "released_count": float(row["released_count"]),
            "total_counted": float(committed + reserved + unknown),
        }

    # Runs and request log -------------------------------------------------------------

    async def create_embedding_run(
        self, space_key: str, builder_version: str, scope: str, params: dict[str, object]
    ) -> EmbeddingRunRecord:
        git_commit = params.get("git_commit")
        stmt = (
            pg_insert(EMB_RUNS)
            .values(
                id=uuid.uuid4(),
                space_key=space_key,
                builder_version=builder_version,
                scope=scope,
                status=EmbeddingRunStatus.RUNNING.value,
                params=_jsonable(params),
                counters=EmbeddingRunCounters().model_dump(mode="json"),
                failure_summary=[],
                git_commit=git_commit if isinstance(git_commit, str) else None,
                started_at=func.now(),
                heartbeat_at=func.now(),
            )
            .returning(*EMB_RUNS.c)
        )
        async with _db_errors("create_embedding_run"), self._engine.begin() as conn:
            row = (await conn.execute(stmt)).mappings().one()
        return _run_record(row)

    async def get_embedding_run(self, run_id: uuid.UUID) -> EmbeddingRunRecord | None:
        """Not part of the protocol; used by tests and reporting."""
        stmt = select(EMB_RUNS).where(EMB_RUNS.c.id == run_id)
        async with _db_errors("get_embedding_run"), self._engine.connect() as conn:
            row = (await conn.execute(stmt)).mappings().first()
        return None if row is None else _run_record(row)

    async def update_embedding_run(
        self,
        run_id: uuid.UUID,
        *,
        status: EmbeddingRunStatus | None = None,
        counters: EmbeddingRunCounters | None = None,
        failures: Sequence[dict[str, object]] | None = None,
        completed: bool = False,
    ) -> None:
        values: dict[str, Any] = {"heartbeat_at": func.now()}
        if status is not None:
            values["status"] = status.value
        if counters is not None:
            values["counters"] = counters.model_dump(mode="json")
            values["cost_usd"] = _usd(counters.cost_usd, "cost_usd")
            values["latency_p50_ms"] = percentile(counters.latencies_ms, 0.50)
            values["latency_p95_ms"] = percentile(counters.latencies_ms, 0.95)
        if failures is not None:
            values["failure_summary"] = _jsonable(list(failures))
        if completed:
            values["completed_at"] = func.now()
        stmt = (
            update(EMB_RUNS)
            .where(EMB_RUNS.c.id == run_id)
            .values(**values)
            .returning(EMB_RUNS.c.id)
        )
        async with _db_errors("update_embedding_run"), self._engine.begin() as conn:
            row = (await conn.execute(stmt)).first()
        if row is None:
            raise RunNotFoundError(f"embedding run {run_id} does not exist")

    async def log_request(
        self,
        run_id: uuid.UUID,
        space_key: str,
        *,
        n_inputs: int,
        input_tokens: int | None,
        tokens_estimated: bool,
        cost_usd: float | None,
        latency_ms: float | None,
        attempts: int,
        status: str,
        error_type: str | None,
        sdk_version: str,
        model_version: str | None,
        ledger_id: int | None,
    ) -> None:
        stmt = pg_insert(REQUESTS).values(
            run_id=run_id,
            space_key=space_key,
            n_inputs=n_inputs,
            input_tokens=input_tokens,
            tokens_estimated=tokens_estimated,
            cost_usd=None if cost_usd is None else _usd(cost_usd, "cost_usd"),
            latency_ms=latency_ms,
            attempts=attempts,
            status=status,
            error_type=error_type,
            sdk_version=sdk_version,
            model_version=model_version,
            ledger_id=ledger_id,
        )
        async with _db_errors("log_request"), self._engine.begin() as conn:
            await conn.execute(stmt)

    @asynccontextmanager
    async def space_lock(self, space_key: str) -> AsyncIterator[LockGuard]:
        """Session advisory lock with heartbeat and loss detection (db.locks)."""
        async with held_advisory_lock(
            self._engine,
            f"{_SPACE_LOCK_NAMESPACE}{space_key}",
            busy_error=lambda: RunNotResumableError(
                f"an embedding run for space {space_key!r} is already running"
            ),
            heartbeat_seconds=self.lock_heartbeat_seconds,
        ) as guard:
            yield guard

    # Retrieval ------------------------------------------------------------------------

    async def search(
        self,
        space_key: str,
        builder_version: str,
        representation: Representation,
        query_vector: Sequence[float],
        *,
        limit: int,
        repository_ids: Sequence[int] | None = None,
        exact: bool = True,
        ef_search: int | None = None,
    ) -> list[IndexHit]:
        """Cosine top-`limit` entries, isolated by space, builder, representation and
        activity; eligible catalogue repositories with a matching content hash only.

        `exact=True` disables index and bitmap scans for the transaction (exact scan).
        `exact=False` allows the per-space partial HNSW index (custom plans are forced so
        the partial-index predicate can match) with `hnsw.ef_search` and
        `hnsw.iterative_scan = strict_order`; it may return fewer than `limit` rows.
        """
        vector = _check_vector(query_vector)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_SEARCH_LIMIT
        ):
            raise ValueError(f"limit must be an integer in 1..{MAX_SEARCH_LIMIT}")
        if ef_search is not None and (
            isinstance(ef_search, bool)
            or not isinstance(ef_search, int)
            or not EF_SEARCH_RANGE[0] <= ef_search <= EF_SEARCH_RANGE[1]
        ):
            raise ValueError(
                f"ef_search must be an integer in {EF_SEARCH_RANGE[0]}..{EF_SEARCH_RANGE[1]}"
            )
        if repository_ids is not None and not repository_ids:
            return []

        stmt = text(_search_sql(filter_ids=repository_ids is not None, exact=exact)).bindparams(
            bindparam("query", type_=Vector(EMBEDDING_DIMENSIONS)),
        )
        params: dict[str, Any] = {
            "query": vector,
            "space_key": space_key,
            "builder_version": builder_version,
            "representation": representation.value,
            "limit": limit,
        }
        if repository_ids is not None:
            stmt = stmt.bindparams(bindparam("repository_ids", type_=ARRAY(BigInteger)))
            params["repository_ids"] = sorted(set(repository_ids))

        settings: list[tuple[str, str]]
        if exact:
            settings = [("enable_indexscan", "off"), ("enable_bitmapscan", "off")]
        else:
            settings = [
                ("plan_cache_mode", "force_custom_plan"),
                ("hnsw.iterative_scan", "strict_order"),
                # Without these the planner, once it has statistics, answers with an
                # exact scan + sort instead of the HNSW index (M3.md §5, issue 1).
                ("enable_seqscan", "off"),
                ("enable_sort", "off"),
            ]
            if ef_search is not None:
                settings.append(("hnsw.ef_search", str(ef_search)))

        async with _db_errors("search"), self._engine.begin() as conn:
            for name, value in settings:
                # set_config(..., true) == SET LOCAL, with bind parameters.
                await conn.execute(
                    text("SELECT set_config(:name, :value, true)"), {"name": name, "value": value}
                )
            rows = (await conn.execute(stmt, params)).mappings().all()
        return [
            IndexHit(
                repository_id=row["repository_id"],
                document_id=row["document_id"],
                representation=Representation(row["representation"]),
                chunk_index=row["chunk_index"],
                score=1.0 - float(row["distance"]),
            )
            for row in rows
        ]

    async def get_query_vector(self, space_key: str, query_sha256: str) -> list[float] | None:
        stmt = select(QUERIES.c.embedding).where(
            QUERIES.c.space_key == space_key, QUERIES.c.query_sha256 == query_sha256
        )
        async with _db_errors("get_query_vector"), self._engine.connect() as conn:
            value = await conn.scalar(stmt)
        return None if value is None else [float(v) for v in value]

    async def put_query_vector(
        self,
        space_key: str,
        query_sha256: str,
        text: str,
        vector: Sequence[float],
        tokens: int | None,
    ) -> None:
        """Insert-once: an existing (space, query) vector is kept."""
        stmt = (
            pg_insert(QUERIES)
            .values(
                space_key=space_key,
                query_sha256=query_sha256,
                query_text=text,
                embedding=_check_vector(vector),
                input_tokens=tokens,
            )
            .on_conflict_do_nothing()
        )
        async with _db_errors("put_query_vector"), self._engine.begin() as conn:
            await conn.execute(stmt)

    async def get_query_vectors(
        self, space_key: str, query_sha256s: Sequence[str]
    ) -> dict[str, list[float]]:
        """Batched lookup: one round trip for many queries."""
        if not query_sha256s:
            return {}
        stmt = select(QUERIES.c.query_sha256, QUERIES.c.embedding).where(
            QUERIES.c.space_key == space_key, QUERIES.c.query_sha256.in_(list(query_sha256s))
        )
        async with _db_errors("get_query_vectors"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).all()
        return {str(r[0]): [float(v) for v in r[1]] for r in rows}

    async def put_query_vectors(
        self, space_key: str, rows: Sequence[tuple[str, str, Sequence[float], int | None]]
    ) -> None:
        """Batched insert-once of (query_sha256, text, vector, tokens) in one transaction."""
        if not rows:
            return
        values = [
            {
                "space_key": space_key,
                "query_sha256": h,
                "query_text": t,
                "embedding": _check_vector(v),
                "input_tokens": n,
            }
            for h, t, v, n in rows
        ]
        stmt = pg_insert(QUERIES).values(values).on_conflict_do_nothing()
        async with _db_errors("put_query_vectors"), self._engine.begin() as conn:
            await conn.execute(stmt)

    # Token-count cache (0005) -------------------------------------------------------------

    async def get_token_counts(
        self, counter_key: str, text_sha256s: Sequence[str]
    ) -> dict[str, tuple[int, bool]]:
        if not text_sha256s:
            return {}
        stmt = select(TOKENS.c.text_sha256, TOKENS.c.tokens, TOKENS.c.exact).where(
            TOKENS.c.counter_key == counter_key, TOKENS.c.text_sha256.in_(list(text_sha256s))
        )
        async with _db_errors("get_token_counts"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).all()
        return {str(r[0]): (int(r[1]), bool(r[2])) for r in rows}

    async def put_token_counts(
        self, counter_key: str, rows: Sequence[tuple[str, int, bool]]
    ) -> None:
        if not rows:
            return
        values = [
            {"counter_key": counter_key, "text_sha256": h, "tokens": n, "exact": e}
            for h, n, e in rows
        ]
        stmt = pg_insert(TOKENS).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=[TOKENS.c.counter_key, TOKENS.c.text_sha256],
            set_={"tokens": stmt.excluded.tokens, "exact": stmt.excluded.exact},
            where=~TOKENS.c.exact,  # an exact count replaces an estimate, never the reverse
        )
        async with _db_errors("put_token_counts"), self._engine.begin() as conn:
            await conn.execute(stmt)

    async def load_token_counts(self, counter_key: str) -> dict[str, tuple[int, bool]]:
        """All cached counts for a counter (one round trip; bounded by catalogue size)."""
        stmt = select(TOKENS.c.text_sha256, TOKENS.c.tokens, TOKENS.c.exact).where(
            TOKENS.c.counter_key == counter_key
        )
        async with _db_errors("load_token_counts"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).all()
        return {str(r[0]): (int(r[1]), bool(r[2])) for r in rows}
