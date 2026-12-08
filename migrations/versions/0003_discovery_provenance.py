"""M1.1 discovery provenance (additive): repository_discoveries.

One row per (repository, partition, run) observation, written in the same transaction
as the repository upsert, so domain / creation-window tier / source attribution is exact.

Revision ID: 0003_discovery_provenance
Revises: 0002_embeddings
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_discovery_provenance"
down_revision: str | None = "0002_embeddings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repository_discoveries",
        sa.Column("repository_id", sa.BigInteger(), nullable=False),
        sa.Column("partition_key", sa.Text(), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("domain", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("window_tier", sa.Text(), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "source IN ('search', 'org_repos', 'repo_detail')",
            name=op.f("ck_repository_discoveries_source"),
        ),
        sa.CheckConstraint(
            "window_tier IS NULL OR window_tier IN ('recent_90', 'recent_365', 'historical')",
            name=op.f("ck_repository_discoveries_window_tier"),
        ),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.github_id"],
            ondelete="CASCADE",
            name=op.f("fk_repository_discoveries_repository_id_repositories"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["ingestion_runs.id"],
            ondelete="CASCADE",
            name=op.f("fk_repository_discoveries_run_id_ingestion_runs"),
        ),
        sa.PrimaryKeyConstraint(
            "repository_id", "partition_key", "run_id", name=op.f("pk_repository_discoveries")
        ),
    )
    op.create_index(op.f("ix_repository_discoveries_run_id"), "repository_discoveries", ["run_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_repository_discoveries_run_id"), table_name="repository_discoveries")
    op.drop_table("repository_discoveries")
