"""Recommendation cache tables (Alembic `0009_user_profiles`)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from git_affinity.db.models import Base, TZDateTime


class GitHubUserProfile(Base):
    __tablename__ = "github_user_profiles"

    login: Mapped[str] = mapped_column(Text, primary_key=True)
    fetched_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


RECOMMEND_TABLES: tuple[str, ...] = ("github_user_profiles",)
