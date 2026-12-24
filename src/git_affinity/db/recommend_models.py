"""Recommendation tables (0009 profiles, 0010 prefs, 0011 jobs, 0014 M23 tables)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, ForeignKey, Index, Integer, Text, func
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from git_affinity.db.abuse import RateBucket, WorkLease
from git_affinity.db.launch_models import LAUNCH_TABLES
from git_affinity.db.models import Base, TZDateTime


class GitHubUserProfile(Base):
    __tablename__ = "github_user_profiles"

    login: Mapped[str] = mapped_column(Text, primary_key=True)
    fetched_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class UserPreferences(Base):
    """Saved preferences and profile corrections keyed by numeric GitHub ID."""

    __tablename__ = "user_preferences"

    github_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    login: Mapped[str] = mapped_column(Text, nullable=False)
    interests: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    languages: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )
    topics: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )
    added_interests: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )
    learning_goals: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )
    declared_skills: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )
    dismissed_topics: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]")
    )
    corrections_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sql_text("0")
    )
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )


class DeveloperProfileRow(Base):
    """Persistent versioned developer profile cache (Alembic 0014)."""

    __tablename__ = "developer_profiles"

    github_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    login: Mapped[str] = mapped_column(Text, nullable=False)
    schema_version: Mapped[str] = mapped_column(Text, nullable=False)
    cache_key: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    corrections_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sql_text("0")
    )
    source_mode: Mapped[str] = mapped_column(Text, nullable=False)
    history_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sql_text("true")
    )
    evidence_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    profile_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    llm_draft_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "source_mode IN ('deterministic', 'gemini_opt_in')",
            name="ck_developer_profiles_source_mode",
        ),
        Index("ix_developer_profiles_login_lower", sql_text("lower(login)")),
        Index("ix_developer_profiles_expires_at", "expires_at"),
    )


class RepositoryContributionPolicy(Base):
    """Separate contribution-policy sidecar; never mutates V1 embeddings."""

    __tablename__ = "repository_contribution_policy"

    repository_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("repositories.github_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    policy_version: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    has_contributing_heading: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sql_text("false")
    )
    external_merged_prs_90d: Mapped[int | None] = mapped_column(Integer)
    distinct_external_authors_90d: Mapped[int | None] = mapped_column(Integer)
    maintainer_last_active_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    observed_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )
    verified_at: Mapped[datetime | None] = mapped_column(TZDateTime)

    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'restricted', 'closed', 'unknown')",
            name="ck_repository_contribution_policy_status",
        ),
        Index("ix_repo_contrib_policy_version_status", "policy_version", "status"),
    )


class RecommendJob(Base):
    """Profile enrichment job (Alembic `0011_recommend_jobs`)."""

    __tablename__ = "recommend_jobs"

    login: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    done: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    failed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    pending: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("state IN ('queued', 'running', 'done', 'failed')", name="state"),
        Index("ix_recommend_jobs_state", "state"),
    )


RECOMMEND_TABLES: tuple[str, ...] = (
    "github_user_profiles",
    "user_preferences",
    "developer_profiles",
    "repository_contribution_policy",
    "recommend_jobs",
    *LAUNCH_TABLES,
    RateBucket.__tablename__,
    WorkLease.__tablename__,
)
