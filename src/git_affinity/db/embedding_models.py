"""SQLAlchemy models for the M2 embedding schema (design section 4).

These tables live on the same `Base.metadata` as the M1 models; Alembic revision
``0002_embeddings`` is hand-written to match them exactly.

Notes:
- Vectors are fixed at 768 dimensions (`vector(768)`), and `embedding_spaces.dimensions`
  is CHECKed to equal 768. Supporting another dimensionality needs a new migration
  (new columns or tables), because a pgvector column has one dimension.
- Per-space partial HNSW indexes on `embedding_index_entries` are NOT declared here:
  space keys are data, so `PostgresEmbeddingStore.ensure_space` creates them at runtime
  (names start with `ix_eie_hnsw_`).
- `embedding_documents` has a partial unique index (one current row per subject,
  builder, representation and chunk) instead of the design's full unique key on
  `text_sha256`: a document may legitimately return to an earlier text or keep its
  text under a new `source_content_hash`, which a full unique key would reject.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    REAL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from git_affinity.db.models import Base, TZDateTime, enum_values_sql
from git_affinity.schemas.embeddings import (
    EmbeddingRunStatus,
    LedgerStatus,
    Provider,
    Representation,
    SubjectKind,
)

EMBEDDING_DIMENSIONS = 768
HNSW_INDEX_PREFIX = "ix_eie_hnsw_"

# NUMERIC(14, 8): estimates for short inputs are ~1e-6 USD; never round them to zero.
UsdNumeric = Numeric(14, 8)


def _in_enum(column: str, enum: type[StrEnum]) -> str:
    return f"{column} IN ({enum_values_sql(enum)})"


def _now() -> Any:
    return func.now()


class EmbeddingSpace(Base):
    __tablename__ = "embedding_spaces"

    space_key: Mapped[str] = mapped_column(Text, primary_key=True)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str] = mapped_column(Text, nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    format_version: Mapped[str] = mapped_column(Text, nullable=False)
    distance: Mapped[str] = mapped_column(Text, nullable=False, server_default="cosine")
    max_input_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    price_per_mtok_usd: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("true"))
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())

    __table_args__ = (
        CheckConstraint(_in_enum("provider", Provider), name="provider"),
        CheckConstraint(f"dimensions = {EMBEDDING_DIMENSIONS}", name="dimensions"),
        CheckConstraint("distance = 'cosine'", name="distance"),
        CheckConstraint("max_input_tokens > 0", name="max_input_tokens_positive"),
        CheckConstraint("price_per_mtok_usd >= 0", name="price_non_negative"),
    )


class ExternalRepository(Base):
    """Embedding subjects outside the catalogue (e.g. a user's starred repositories)."""

    __tablename__ = "external_repositories"

    github_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    owner_login: Mapped[str | None] = mapped_column(Text)
    owner_type: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    topics: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )
    primary_language: Mapped[str | None] = mapped_column(Text)
    license_spdx_id: Mapped[str | None] = mapped_column(Text)
    readme_text: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str | None] = mapped_column(CHAR(64))
    source: Mapped[str | None] = mapped_column(Text)
    last_verified_at: Mapped[datetime | None] = mapped_column(TZDateTime)


class EmbeddingRun(Base):
    __tablename__ = "embedding_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    space_key: Mapped[str] = mapped_column(
        Text, ForeignKey("embedding_spaces.space_key", ondelete="RESTRICT"), nullable=False
    )
    builder_version: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")
    )
    counters: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")
    )
    cost_usd: Mapped[Decimal] = mapped_column(UsdNumeric, nullable=False, server_default="0")
    latency_p50_ms: Mapped[float | None] = mapped_column(Float)
    latency_p95_ms: Mapped[float | None] = mapped_column(Float)
    failure_summary: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'[]'::jsonb")
    )
    git_commit: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(TZDateTime)

    __table_args__ = (
        CheckConstraint(_in_enum("status", EmbeddingRunStatus), name="status"),
        Index("ix_embedding_runs_space_key_started_at", "space_key", "started_at"),
    )


class EmbeddingDocument(Base):
    __tablename__ = "embedding_documents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    subject_kind: Mapped[str] = mapped_column(Text, nullable=False)
    repository_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("repositories.github_id", ondelete="CASCADE")
    )
    external_repository_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "external_repositories.github_id",
            ondelete="CASCADE",
            name="fk_embedding_documents_external_repository_id",
        ),
    )
    builder_version: Mapped[str] = mapped_column(Text, nullable=False)
    representation: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_kind: Mapped[str | None] = mapped_column(Text)
    section_title: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    text_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    source_content_hash: Mapped[str | None] = mapped_column(CHAR(64))
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sql_text("true")
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())
    superseded_at: Mapped[datetime | None] = mapped_column(TZDateTime)

    __table_args__ = (
        CheckConstraint(_in_enum("subject_kind", SubjectKind), name="subject_kind"),
        CheckConstraint(_in_enum("representation", Representation), name="representation"),
        CheckConstraint(
            "(subject_kind = 'catalog' AND repository_id IS NOT NULL"
            " AND external_repository_id IS NULL)"
            " OR (subject_kind = 'external' AND external_repository_id IS NOT NULL"
            " AND repository_id IS NULL)",
            name="exactly_one_subject",
        ),
        CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
        CheckConstraint(
            "representation <> 'profile' OR chunk_index = 0", name="profile_chunk_index"
        ),
        Index(
            "uq_embedding_documents_current",
            "subject_kind",
            func.coalesce(sql_text("repository_id"), sql_text("external_repository_id")),
            "builder_version",
            "representation",
            "chunk_index",
            unique=True,
            postgresql_where=sql_text("is_current"),
        ),
        Index("ix_embedding_documents_repository_id", "repository_id"),
        Index("ix_embedding_documents_external_repository_id", "external_repository_id"),
    )


class EmbeddingCache(Base):
    """Content-addressed vectors: (space, sha256 of the exact provider input). Never searched."""

    __tablename__ = "embedding_cache"

    space_key: Mapped[str] = mapped_column(
        Text, ForeignKey("embedding_spaces.space_key", ondelete="RESTRICT"), primary_key=True
    )
    input_sha256: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS), nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    tokens_estimated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    original_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    provider_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sql_text("false")
    )
    model_version: Mapped[str | None] = mapped_column(Text)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("embedding_runs.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())


class EmbeddingIndexEntry(Base):
    """Membership of one current document in one space's searchable index."""

    __tablename__ = "embedding_index_entries"

    space_key: Mapped[str] = mapped_column(
        Text, ForeignKey("embedding_spaces.space_key", ondelete="RESTRICT"), primary_key=True
    )
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("embedding_documents.id", ondelete="CASCADE"), primary_key=True
    )
    representation: Mapped[str] = mapped_column(Text, nullable=False)
    builder_version: Mapped[str] = mapped_column(Text, nullable=False)
    subject_kind: Mapped[str] = mapped_column(Text, nullable=False)
    repository_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("repositories.github_id", ondelete="CASCADE")
    )
    external_repository_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "external_repositories.github_id",
            ondelete="CASCADE",
            name="fk_embedding_index_entries_external_repository_id",
        ),
    )
    input_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sql_text("true")
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("embedding_runs.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())
    deactivated_at: Mapped[datetime | None] = mapped_column(TZDateTime)

    __table_args__ = (
        ForeignKeyConstraint(
            ["space_key", "input_sha256"],
            ["embedding_cache.space_key", "embedding_cache.input_sha256"],
            name="fk_embedding_index_entries_cache",
            ondelete="RESTRICT",
        ),
        CheckConstraint(_in_enum("subject_kind", SubjectKind), name="subject_kind"),
        CheckConstraint(_in_enum("representation", Representation), name="representation"),
        Index("ix_embedding_index_entries_document_id", "document_id"),
        Index("ix_embedding_index_entries_repository_id", "repository_id"),
    )


class SpendLedger(Base):
    __tablename__ = "spend_ledger"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("embedding_runs.id", ondelete="RESTRICT"), nullable=False
    )
    space_key: Mapped[str] = mapped_column(
        Text, ForeignKey("embedding_spaces.space_key", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_usd: Mapped[Decimal] = mapped_column(UsdNumeric, nullable=False)
    actual_usd: Mapped[Decimal | None] = mapped_column(UsdNumeric)
    tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())
    settled_at: Mapped[datetime | None] = mapped_column(TZDateTime)

    __table_args__ = (
        CheckConstraint(_in_enum("status", LedgerStatus), name="status"),
        CheckConstraint("estimated_usd >= 0", name="estimated_non_negative"),
        CheckConstraint("actual_usd IS NULL OR actual_usd >= 0", name="actual_non_negative"),
        CheckConstraint(
            "status <> 'committed' OR actual_usd IS NOT NULL", name="committed_has_actual"
        ),
        Index("ix_spend_ledger_run_id", "run_id"),
        Index("ix_spend_ledger_status", "status"),
    )


class EmbeddingRequest(Base):
    __tablename__ = "embedding_requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("embedding_runs.id", ondelete="CASCADE"), nullable=False
    )
    space_key: Mapped[str] = mapped_column(Text, nullable=False)
    n_inputs: Mapped[int] = mapped_column(Integer, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    tokens_estimated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    cost_usd: Mapped[Decimal | None] = mapped_column(UsdNumeric)
    latency_ms: Mapped[float | None] = mapped_column(Float)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_type: Mapped[str | None] = mapped_column(Text)
    sdk_version: Mapped[str] = mapped_column(Text, nullable=False)
    model_version: Mapped[str | None] = mapped_column(Text)
    ledger_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("spend_ledger.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())

    __table_args__ = (Index("ix_embedding_requests_run_id", "run_id"),)


class QueryCache(Base):
    __tablename__ = "query_cache"

    space_key: Mapped[str] = mapped_column(
        Text, ForeignKey("embedding_spaces.space_key", ondelete="RESTRICT"), primary_key=True
    )
    query_sha256: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS), nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())


class EmbeddingSubset(Base):
    __tablename__ = "embedding_subsets"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    repository_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("repositories.github_id", ondelete="CASCADE"), primary_key=True
    )
    stratum: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")
    )


class RepositoryQualityFeatures(Base):
    """Versioned, API-free audit features per repository (R11). Stored, never filtered on."""

    __tablename__ = "repository_quality_features"

    repository_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("repositories.github_id", ondelete="CASCADE"), primary_key=True
    )
    feature_version: Mapped[str] = mapped_column(Text, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    bulk_created_burst: Mapped[bool | None] = mapped_column(Boolean)
    burst_size: Mapped[int | None] = mapped_column(Integer)
    shared_content_count: Mapped[int | None] = mapped_column(Integer)
    pushed_within_1d_of_creation: Mapped[bool | None] = mapped_column(Boolean)
    star_bucket: Mapped[str | None] = mapped_column(Text)
    age_bucket: Mapped[str | None] = mapped_column(Text)
    activity_bucket: Mapped[str | None] = mapped_column(Text)
    readme_chars: Mapped[int | None] = mapped_column(Integer)
    has_description: Mapped[bool | None] = mapped_column(Boolean)
    topic_count: Mapped[int | None] = mapped_column(Integer)
    org_eligible_count: Mapped[int | None] = mapped_column(Integer)
    org_share: Mapped[float | None] = mapped_column(REAL)
    ingestion_source: Mapped[str | None] = mapped_column(Text)
    org_expanded: Mapped[bool | None] = mapped_column(Boolean)
    inferred_domains: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )


class EvalQuerySet(Base):
    __tablename__ = "eval_query_sets"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())

    __table_args__ = (
        CheckConstraint("kind IN ('known_item', 'discovery', 'relevance')", name="kind"),
    )


class EvalQuery(Base):
    __tablename__ = "eval_queries"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    query_set: Mapped[str] = mapped_column(
        Text, ForeignKey("eval_query_sets.name", ondelete="CASCADE"), nullable=False
    )
    query_key: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(Text)
    target_repository_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("repositories.github_id", ondelete="SET NULL")
    )
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )

    __table_args__ = (UniqueConstraint("query_set", "query_key"),)


class EvalJudgment(Base):
    __tablename__ = "eval_judgments"

    query_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("eval_queries.id", ondelete="CASCADE"), primary_key=True
    )
    repository_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("repositories.github_id", ondelete="CASCADE"), primary_key=True
    )
    judge: Mapped[str] = mapped_column(Text, primary_key=True)
    # NULL only for a skipped human review item (0007).
    grade: Mapped[int | None] = mapped_column(SmallInteger)
    hard_negative: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sql_text("false")
    )
    provisional: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sql_text("true")
    )
    rationale: Mapped[str | None] = mapped_column(Text)
    labeled_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())
    # 0007 (M4.1): judge provenance, uncertainty and human-review state.
    uncertainty: Mapped[str | None] = mapped_column(Text)
    interpretation: Mapped[str | None] = mapped_column(Text)
    skipped: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    first_grade: Mapped[int | None] = mapped_column(SmallInteger)
    revised_after_model: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sql_text("false")
    )
    history: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'[]'::jsonb")
    )
    judge_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    prompt_version: Mapped[str | None] = mapped_column(Text)
    rubric_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    evidence_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    cache_key: Mapped[str | None] = mapped_column(CHAR(64))
    evidence_flags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )

    __table_args__ = (
        CheckConstraint("grade BETWEEN 0 AND 3", name="grade"),
        CheckConstraint("skipped OR grade IS NOT NULL", name="grade_or_skipped"),
        CheckConstraint(
            "uncertainty IS NULL OR uncertainty IN ('low', 'medium', 'high')", name="uncertainty"
        ),
        Index("ix_eval_judgments_cache_key", "cache_key"),
    )


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    query_set: Mapped[str] = mapped_column(
        Text, ForeignKey("eval_query_sets.name", ondelete="RESTRICT"), nullable=False
    )
    space_key: Mapped[str] = mapped_column(
        Text, ForeignKey("embedding_spaces.space_key", ondelete="RESTRICT"), nullable=False
    )
    builder_version: Mapped[str] = mapped_column(Text, nullable=False)
    strategy: Mapped[str] = mapped_column(Text, nullable=False)
    index_kind: Mapped[str] = mapped_column(Text, nullable=False)
    index_params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")
    )
    subset_name: Mapped[str | None] = mapped_column(Text)
    subset_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    query_set_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    judgments_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    git_commit: Mapped[str | None] = mapped_column(Text)
    metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())

    __table_args__ = (CheckConstraint("index_kind IN ('exact', 'hnsw')", name="index_kind"),)


class EvalResult(Base):
    __tablename__ = "eval_results"

    eval_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("eval_runs.id", ondelete="CASCADE"), primary_key=True
    )
    query_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("eval_queries.id", ondelete="CASCADE"), primary_key=True
    )
    rank: Mapped[int] = mapped_column(Integer, primary_key=True)
    repository_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    score: Mapped[float | None] = mapped_column(REAL)

    __table_args__ = (CheckConstraint("rank >= 1", name="rank_positive"),)


class EmbeddingTokenCount(Base):
    """Durable token counts per (counter, exact text) so restarts skip re-counting (0005)."""

    __tablename__ = "embedding_token_counts"

    counter_key: Mapped[str] = mapped_column(Text, primary_key=True)
    text_sha256: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    exact: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())

    __table_args__ = (CheckConstraint("tokens >= 0", name="tokens"),)


# Added after 0002 (kept separate so 0002's frozen table list stays exact).
TOKEN_COUNT_TABLES: tuple[str, ...] = ("embedding_token_counts",)

EMBEDDING_TABLES: tuple[str, ...] = (
    "embedding_spaces",
    "external_repositories",
    "embedding_runs",
    "embedding_documents",
    "embedding_cache",
    "embedding_index_entries",
    "spend_ledger",
    "embedding_requests",
    "query_cache",
    "embedding_subsets",
    "repository_quality_features",
    "eval_query_sets",
    "eval_queries",
    "eval_judgments",
    "eval_runs",
    "eval_results",
)
