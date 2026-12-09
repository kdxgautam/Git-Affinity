"""Auditable judging-spend adjustments (append-only; ledger rows are never edited).

One row per adjusted `judge_spend_ledger` entry records the amount the ledger counted
before, the amount to count instead, the reason, the evidence and who approved it.
Budget checks and spend reports count `adjusted_counted_usd` for adjusted entries.

Revision ID: 0008_judge_spend_adjustments
Revises: 0007_relevance_judging
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_judge_spend_adjustments"
down_revision: str | None = "0007_relevance_judging"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "judge_spend_adjustments",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ledger_id", sa.BigInteger(), nullable=False),
        sa.Column("batch", sa.Text(), nullable=False),
        sa.Column("previous_status", sa.Text(), nullable=False),
        sa.Column("previous_counted_usd", sa.Numeric(14, 8), nullable=False),
        sa.Column("adjusted_counted_usd", sa.Numeric(14, 8), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), nullable=False),
        sa.Column("approved_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "adjusted_counted_usd >= 0",
            name=op.f("ck_judge_spend_adjustments_adjusted_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["ledger_id"],
            ["judge_spend_ledger.id"],
            name=op.f("fk_judge_spend_adjustments_ledger_id_judge_spend_ledger"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_judge_spend_adjustments")),
        sa.UniqueConstraint("ledger_id", name=op.f("uq_judge_spend_adjustments_ledger_id")),
    )
    op.create_index("ix_judge_spend_adjustments_batch", "judge_spend_adjustments", ["batch"])


def downgrade() -> None:
    op.drop_index("ix_judge_spend_adjustments_batch", table_name="judge_spend_adjustments")
    op.drop_table("judge_spend_adjustments")
