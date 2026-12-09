"""LLM-judge accounting (Alembic `0007_relevance_judging`).

`judge_spend_ledger` mirrors `spend_ledger` (same statuses and reserve-then-settle
protocol) with its own budget: judging never draws on the embedding spend cap.
`judge_requests` logs every provider attempt, including failed and ambiguous ones.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from git_affinity.db.embedding_models import UsdNumeric, _in_enum, _now
from git_affinity.db.models import Base, TZDateTime
from git_affinity.schemas.embeddings import LedgerStatus


class JudgeSpendLedger(Base):
    __tablename__ = "judge_spend_ledger"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_name: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_usd: Mapped[Decimal] = mapped_column(UsdNumeric, nullable=False)
    actual_usd: Mapped[Decimal | None] = mapped_column(UsdNumeric)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())
    settled_at: Mapped[datetime | None] = mapped_column(TZDateTime)

    __table_args__ = (
        CheckConstraint(_in_enum("status", LedgerStatus), name="status"),
        CheckConstraint("estimated_usd >= 0", name="estimated_non_negative"),
        CheckConstraint("actual_usd IS NULL OR actual_usd >= 0", name="actual_non_negative"),
        CheckConstraint(
            "status <> 'committed' OR actual_usd IS NOT NULL", name="committed_has_actual"
        ),
        Index("ix_judge_spend_ledger_run_name", "run_name"),
        Index("ix_judge_spend_ledger_status", "status"),
    )


class JudgeRequest(Base):
    __tablename__ = "judge_requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_name: Mapped[str] = mapped_column(Text, nullable=False)
    query_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    repository_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    judge: Mapped[str] = mapped_column(Text, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_type: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[float | None] = mapped_column(Float)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    thinking_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(UsdNumeric)
    model_version: Mapped[str | None] = mapped_column(Text)
    raw_response: Mapped[str | None] = mapped_column(Text)
    ledger_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("judge_spend_ledger.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())

    __table_args__ = (
        CheckConstraint(
            "status IN ('ok', 'invalid_output', 'provider_error', 'rejected', 'cancelled')",
            name="status",
        ),
        Index("ix_judge_requests_run_name", "run_name"),
    )


class JudgeSpendAdjustment(Base):
    """Append-only correction of one ledger entry (Alembic `0008`)."""

    __tablename__ = "judge_spend_adjustments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ledger_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("judge_spend_ledger.id", ondelete="RESTRICT"), nullable=False
    )
    batch: Mapped[str] = mapped_column(Text, nullable=False)
    previous_status: Mapped[str] = mapped_column(Text, nullable=False)
    previous_counted_usd: Mapped[Decimal] = mapped_column(UsdNumeric, nullable=False)
    adjusted_counted_usd: Mapped[Decimal] = mapped_column(UsdNumeric, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    approved_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, server_default=_now())

    __table_args__ = (
        CheckConstraint("adjusted_counted_usd >= 0", name="adjusted_non_negative"),
        UniqueConstraint("ledger_id"),
        Index("ix_judge_spend_adjustments_batch", "batch"),
    )


JUDGE_TABLES: tuple[str, ...] = ("judge_spend_ledger", "judge_requests", "judge_spend_adjustments")
