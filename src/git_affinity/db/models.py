"""SQLAlchemy 2.x declarative models for the M1 schema (design section 4).

Alembic revision ``0001_initial`` is hand-written to match these models exactly; any
change here needs a new migration. No vector types, tables or indexes exist in M1.
The name indexes on `repositories` are added by ``0004_search_index`` (M3).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from git_affinity.schemas.domain import (
    EligibilityStatus,
    IngestionSource,
    ReadmeStatus,
    RejectionReason,
)
from git_affinity.schemas.runs import PartitionSource, PartitionStatus, RunStatus, RunType

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

TZDateTime = DateTime(timezone=True)


def enum_values_sql(enum: type[StrEnum]) -> str:
    """`'a', 'b', ...` for use in CHECK constraints (values are trusted constants)."""
    return ", ".join(f"'{member.value}'" for member in enum)


def _in_enum(column: str, enum: type[StrEnum]) -> str:
    return f"{column} IN ({enum_values_sql(enum)})"


def _non_negative(columns: Iterable[str]) -> list[CheckConstraint]:
    return [CheckConstraint(f"{c} IS NULL OR {c} >= 0", name=f"{c}_non_negative") for c in columns]


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Organization(Base):
    __tablename__ = "organizations"

    github_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    login: Mapped[str] = mapped_column(Text, nullable=False)
    html_url: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    github_created_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    first_seen_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    last_verified_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    details_verified_at: Mapped[datetime | None] = mapped_column(TZDateTime)

    __table_args__ = (
        # Not unique: GitHub logins can be released and reused by another account.
        Index("ix_organizations_login_lower", func.lower(text("login"))),
    )


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    run_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    started_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    search_request_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    core_request_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failed_request_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    discovered_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    accepted_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    inserted_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    stale_skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    readme_fetch_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    counters: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    failure_summary: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    __table_args__ = (
        CheckConstraint(_in_enum("run_type", RunType), name="run_type"),
        CheckConstraint(_in_enum("status", RunStatus), name="status"),
        Index("ix_ingestion_runs_started_at", "started_at"),
    )


# RunCounters field -> ingestion_runs column. The full RunCounters is also stored as JSONB.
RUN_COUNTER_COLUMNS: dict[str, str] = {
    "requests": "request_count",
    "search_requests": "search_request_count",
    "core_requests": "core_request_count",
    "retries": "retry_count",
    "failed_requests": "failed_request_count",
    "discovered": "discovered_count",
    "accepted": "accepted_count",
    "rejected": "rejected_count",
    "inserted": "inserted_count",
    "updated": "updated_count",
    "failed": "failed_count",
    "duplicates": "duplicate_count",
    "stale_skipped": "stale_skipped_count",
    "readme_fetches": "readme_fetch_count",
}


class Repository(Base):
    __tablename__ = "repositories"

    github_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.github_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    organization_login: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    readme_text: Mapped[str | None] = mapped_column(Text)
    readme_status: Mapped[str] = mapped_column(Text, nullable=False)
    readme_size_bytes: Mapped[int | None] = mapped_column(Integer)
    readme_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    primary_language: Mapped[str | None] = mapped_column(Text)
    license_spdx_id: Mapped[str | None] = mapped_column(Text)
    html_url: Mapped[str] = mapped_column(Text, nullable=False)
    default_branch: Mapped[str | None] = mapped_column(Text)
    stargazers_count: Mapped[int | None] = mapped_column(Integer)
    forks_count: Mapped[int | None] = mapped_column(Integer)
    open_issues_count: Mapped[int | None] = mapped_column(Integer)
    github_created_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    github_updated_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    github_pushed_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    visibility: Mapped[str] = mapped_column(Text, nullable=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_disabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_fork: Mapped[bool] = mapped_column(Boolean, nullable=False)
    eligibility_status: Mapped[str] = mapped_column(Text, nullable=False)
    rejection_reasons: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    ingestion_source: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str | None] = mapped_column(CHAR(64))
    first_seen_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    last_verified_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    last_ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_runs.id", ondelete="SET NULL")
    )

    __table_args__ = (
        CheckConstraint(_in_enum("readme_status", ReadmeStatus), name="readme_status"),
        CheckConstraint(
            _in_enum("eligibility_status", EligibilityStatus), name="eligibility_status"
        ),
        CheckConstraint(_in_enum("ingestion_source", IngestionSource), name="ingestion_source"),
        CheckConstraint(
            f"rejection_reasons <@ ARRAY[{enum_values_sql(RejectionReason)}]::text[]",
            name="rejection_reasons_known",
        ),
        CheckConstraint(
            "eligibility_status <> 'eligible' OR rejection_reasons = '{}'::text[]",
            name="eligible_has_no_rejections",
        ),
        *_non_negative(
            ("stargazers_count", "forks_count", "open_issues_count", "readme_size_bytes")
        ),
        # Not unique: a full name can be reused after a rename/transfer/deletion.
        Index("ix_repositories_full_name_lower", func.lower(text("full_name"))),
        Index("ix_repositories_eligibility_status", "eligibility_status"),
        # M3 (0004_search_index): name sources read `repositories` directly.
        Index("ix_repositories_name_lower", func.lower(text("name"))),
        Index(
            "ix_repositories_name_trgm",
            func.lower(text("name")).label("lower_name"),
            postgresql_using="gin",
            postgresql_ops={"lower_name": "gin_trgm_ops"},
        ),
        Index(
            "ix_repositories_full_name_trgm",
            func.lower(text("full_name")).label("lower_full_name"),
            postgresql_using="gin",
            postgresql_ops={"lower_full_name": "gin_trgm_ops"},
        ),
    )


class RepositoryTopic(Base):
    __tablename__ = "repository_topics"

    repository_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("repositories.github_id", ondelete="CASCADE"),
        primary_key=True,
    )
    topic: Mapped[str] = mapped_column(Text, primary_key=True)

    __table_args__ = (Index("ix_repository_topics_topic", "topic"),)


class SyncState(Base):
    __tablename__ = "sync_state"

    partition_key: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    last_attempted_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    last_successful_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_runs.id", ondelete="SET NULL")
    )
    lease_owner_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(_in_enum("source", PartitionSource), name="source"),
        CheckConstraint(_in_enum("status", PartitionStatus), name="status"),
        Index("ix_sync_state_status", "status"),
    )


WINDOW_TIERS: tuple[str, ...] = ("recent_90", "recent_365", "historical")


class RepositoryDiscovery(Base):
    """M1.1 discovery provenance: which partition of which run observed a repository."""

    __tablename__ = "repository_discoveries"

    repository_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("repositories.github_id", ondelete="CASCADE"), primary_key=True
    )
    partition_key: Mapped[str] = mapped_column(Text, primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_runs.id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(Text)
    window_tier: Mapped[str | None] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)

    __table_args__ = (
        CheckConstraint(_in_enum("source", IngestionSource), name="source"),
        CheckConstraint(
            "window_tier IS NULL OR window_tier IN ('recent_90', 'recent_365', 'historical')",
            name="window_tier",
        ),
        Index("ix_repository_discoveries_run_id", "run_id"),
    )


ALL_TABLES: tuple[str, ...] = (
    "organizations",
    "ingestion_runs",
    "repositories",
    "repository_topics",
    "sync_state",
    "repository_discoveries",
)
