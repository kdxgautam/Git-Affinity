"""Durable profile-enrichment jobs for recommendations (M7). Additive.

One row per GitHub login: the external repositories still to embed (newest-weighted
first), progress counters and state. Work is done in bounded batches by whoever holds
the per-login advisory lock (status polls, or `git-affinity recommend drain`).

Revision ID: 0011_recommend_jobs
Revises: 0010_user_preferences
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_recommend_jobs"
down_revision: str | None = "0010_user_preferences"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = "('queued', 'running', 'done', 'failed')"


def upgrade() -> None:
    op.create_table(
        "recommend_jobs",
        sa.Column("login", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("done", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("pending", postgresql.JSONB(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(f"state IN {STATES}", name=op.f("ck_recommend_jobs_state")),
        sa.PrimaryKeyConstraint("login", name=op.f("pk_recommend_jobs")),
    )
    op.create_index("ix_recommend_jobs_state", "recommend_jobs", ["state"])


def downgrade() -> None:
    op.drop_index("ix_recommend_jobs_state", table_name="recommend_jobs")
    op.drop_table("recommend_jobs")
