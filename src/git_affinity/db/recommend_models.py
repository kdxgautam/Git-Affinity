"""Recommendation tables (Alembic 0009 user profiles, 0010 preferences, 0011 jobs)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Index, Integer, Text, func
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
    """Saved preferences of a signed-in user, keyed by the numeric GitHub id."""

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
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, server_default=func.now()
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
    "recommend_jobs",
    *LAUNCH_TABLES,
    RateBucket.__tablename__,
    WorkLease.__tablename__,
)
