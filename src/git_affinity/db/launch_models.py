"""M17 first-party usage and account records."""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from git_affinity.db.models import Base, TZDateTime


class Account(Base):
    __tablename__ = "launch_accounts"
    github_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    login: Mapped[str | None] = mapped_column(Text, unique=True)
    actor: Mapped[str] = mapped_column(Text, unique=True)


class Session(Base):
    __tablename__ = "launch_sessions"
    digest: Mapped[str] = mapped_column(Text, primary_key=True)
    github_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("launch_accounts.github_id", ondelete="CASCADE"), index=True
    )
    expires_at: Mapped[datetime] = mapped_column(TZDateTime, index=True)


class Event(Base):
    __tablename__ = "launch_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    actor: Mapped[str] = mapped_column(Text, index=True)
    authenticated: Mapped[bool] = mapped_column(Boolean)
    event: Mapped[str] = mapped_column(Text)
    repository_id: Mapped[int | None] = mapped_column(BigInteger)
    position: Mapped[int | None] = mapped_column(Integer)
    variant: Mapped[str | None] = mapped_column(Text)
    feature_snapshot: Mapped[str | None] = mapped_column(Text)
    section: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, server_default=func.now(), index=True)


class Feedback(Base):
    __tablename__ = "launch_feedback"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    actor: Mapped[str] = mapped_column(Text, index=True)
    category: Mapped[str] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, server_default=func.now(), index=True)


class RecommendationFeedback(Base):
    __tablename__ = "recommendation_feedback"
    github_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("launch_accounts.github_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    repository_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("repositories.github_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    action: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)
    mode: Mapped[str] = mapped_column(Text)
    strategy: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime, server_default=func.now())


class Bookmark(Base):
    __tablename__ = "user_bookmarks"
    __table_args__ = (Index("ix_user_bookmarks_github_created", "github_id", "created_at"),)
    github_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("launch_accounts.github_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    repository_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("repositories.github_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime, server_default=func.now())


LAUNCH_TABLES = (
    Account.__tablename__,
    Session.__tablename__,
    Event.__tablename__,
    Feedback.__tablename__,
    RecommendationFeedback.__tablename__,
    Bookmark.__tablename__,
)
