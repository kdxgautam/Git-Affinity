"""SQLAlchemy models for the M3 search schema (Alembic `0004_search_index`).

The name indexes on `repositories` (`lower(name)` btree, trigram GIN on `lower(name)`
and `lower(full_name)`) are declared on `Repository` in `db/models.py`, because they
belong to that table.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from git_affinity.db.models import Base, TZDateTime

REFRESH_STATUSES: tuple[str, ...] = ("running", "completed", "failed")


class SearchRefreshRun(Base):
    __tablename__ = "search_refresh_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    lexical_version: Mapped[str] = mapped_column(Text, nullable=False)
    tokenmap_version: Mapped[str] = mapped_column(Text, nullable=False)
    tokenmap_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")
    )
    counters: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")
    )
    git_commit: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(TZDateTime)

    __table_args__ = (
        CheckConstraint("status IN ('running', 'completed', 'failed')", name="status"),
    )


class RepositorySearchDocument(Base):
    __tablename__ = "repository_search_documents"

    repository_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("repositories.github_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    lexical_version: Mapped[str] = mapped_column(Text, nullable=False)
    tokenmap_version: Mapped[str] = mapped_column(Text, nullable=False)
    tokenmap_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    # Freshness: `source_key` = lexical_source_key(...) of the row the texts came from;
    # `source_content_hash` is kept separately so coverage can name the reason.
    source_content_hash: Mapped[str | None] = mapped_column(CHAR(64))
    source_key: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    input_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    document: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)
    lexeme_count: Mapped[int] = mapped_column(Integer, nullable=False)
    built_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )
    refresh_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("search_refresh_runs.id", ondelete="SET NULL")
    )

    __table_args__ = (
        Index("ix_repository_search_documents_document", "document", postgresql_using="gin"),
    )


class SearchBenchmarkRun(Base):
    """One resumable benchmark (0006): configuration, environment, final summary."""

    __tablename__ = "search_benchmark_runs"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    environment: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(TZDateTime)


class SearchBenchmarkMeasurement(Base):
    """One completed measurement; the primary key makes resumption skip it."""

    __tablename__ = "search_benchmark_measurements"

    run_name: Mapped[str] = mapped_column(
        Text, ForeignKey("search_benchmark_runs.name", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    measured_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )


SEARCH_TABLES: tuple[str, ...] = ("search_refresh_runs", "repository_search_documents")
BENCHMARK_TABLES: tuple[str, ...] = ("search_benchmark_runs", "search_benchmark_measurements")
