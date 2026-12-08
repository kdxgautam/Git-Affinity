"""Durable token-count cache for embedding input preparation (additive).

Exact provider token counts (e.g. Vertex `count_tokens`) and conservative fallbacks are
stored per (counter, sha256 of the exact text), so an interrupted run does not repeat
slow counting on restart.

Revision ID: 0005_token_count_cache
Revises: 0004_search_index
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_token_count_cache"
down_revision: str | None = "0004_search_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "embedding_token_counts",
        sa.Column("counter_key", sa.Text(), nullable=False),
        sa.Column("text_sha256", sa.CHAR(64), nullable=False),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("exact", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("tokens >= 0", name=op.f("ck_embedding_token_counts_tokens")),
        sa.PrimaryKeyConstraint(
            "counter_key", "text_sha256", name=op.f("pk_embedding_token_counts")
        ),
    )


def downgrade() -> None:
    op.drop_table("embedding_token_counts")
