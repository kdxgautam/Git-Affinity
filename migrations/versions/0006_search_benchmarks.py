"""Resumable search benchmarks (additive).

`search_benchmark_runs` records configuration, query-set version, manifest and execution
environment; `search_benchmark_measurements` stores one row per completed measurement,
so an interrupted benchmark resumes without discarding finished work.

Revision ID: 0006_search_benchmarks
Revises: 0005_token_count_cache
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_search_benchmarks"
down_revision: str | None = "0005_token_count_cache"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "search_benchmark_runs",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("config", postgresql.JSONB(), nullable=False),
        sa.Column("environment", postgresql.JSONB(), nullable=False),
        sa.Column("summary", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_search_benchmark_runs")),
    )
    op.create_table(
        "search_benchmark_measurements",
        sa.Column("run_name", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "measured_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["run_name"],
            ["search_benchmark_runs.name"],
            ondelete="CASCADE",
            name=op.f("fk_search_benchmark_measurements_run_name_search_benchmark_runs"),
        ),
        sa.PrimaryKeyConstraint("run_name", "key", name=op.f("pk_search_benchmark_measurements")),
    )


def downgrade() -> None:
    op.drop_table("search_benchmark_measurements")
    op.drop_table("search_benchmark_runs")
