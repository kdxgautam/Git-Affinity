"""Cached public GitHub user activity for recommendations (M6). Additive.

One row per login: the fetched starred/owned repositories (ids, timestamps, metadata
needed for explanations) as JSON. Vectors are not stored here: catalogue vectors come
from the index, external ones from `embedding_index_entries` (subject_kind external).

Revision ID: 0009_user_profiles
Revises: 0008_judge_spend_adjustments
Create Date: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_user_profiles"
down_revision: str | None = "0008_judge_spend_adjustments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "github_user_profiles",
        sa.Column("login", sa.Text(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("login", name=op.f("pk_github_user_profiles")),
    )


def downgrade() -> None:
    op.drop_table("github_user_profiles")
