"""M3 search index (additive): pg_trgm, lexical search documents, refresh runs and
name indexes on `repositories`.

- `search_refresh_runs`: one row per lexical refresh run (versions, counters, heartbeat).
- `repository_search_documents`: one weighted tsvector per repository, labelled with the
  lexical version, token map version/hash and the freshness key of the data it was
  built from; GIN index on the tsvector.
- `repositories`: `lower(name)` btree and trigram GIN indexes on `lower(name)` and
  `lower(full_name)` (`ix_repositories_full_name_lower` already exists from 0001).

No existing table, column or constraint is altered; M2 tables are untouched. Plain
`CREATE INDEX` (not CONCURRENTLY): apply only while no ingestion run is writing (the
indexes on `repositories` take a SHARE lock while they build). Downgrade drops the
indexes and both tables but keeps the `pg_trgm` extension (harmless; other objects may
depend on it).

Revision ID: 0004_search_index
Revises: 0003_discovery_provenance
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_search_index"
down_revision: str | None = "0003_discovery_provenance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
M3_TABLES = ("search_refresh_runs", "repository_search_documents")
REFRESH_STATUSES = ("running", "completed", "failed")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "search_refresh_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("lexical_version", sa.Text(), nullable=False),
        sa.Column("tokenmap_version", sa.Text(), nullable=False),
        sa.Column("tokenmap_sha256", sa.CHAR(64), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "counters",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("git_commit", sa.Text(), nullable=True),
        sa.Column("started_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("heartbeat_at", TZ, nullable=True),
        sa.Column("completed_at", TZ, nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name=op.f("ck_search_refresh_runs_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_search_refresh_runs")),
    )

    op.create_table(
        "repository_search_documents",
        sa.Column("repository_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("lexical_version", sa.Text(), nullable=False),
        sa.Column("tokenmap_version", sa.Text(), nullable=False),
        sa.Column("tokenmap_sha256", sa.CHAR(64), nullable=False),
        sa.Column("source_content_hash", sa.CHAR(64), nullable=True),
        sa.Column("source_key", sa.CHAR(64), nullable=False),
        sa.Column("input_sha256", sa.CHAR(64), nullable=False),
        sa.Column("document", postgresql.TSVECTOR(), nullable=False),
        sa.Column("lexeme_count", sa.Integer(), nullable=False),
        sa.Column("built_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("refresh_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.github_id"],
            ondelete="CASCADE",
            name=op.f("fk_repository_search_documents_repository_id_repositories"),
        ),
        sa.ForeignKeyConstraint(
            ["refresh_run_id"],
            ["search_refresh_runs.id"],
            ondelete="SET NULL",
            name=op.f("fk_repository_search_documents_refresh_run_id_search_refresh_runs"),
        ),
        sa.PrimaryKeyConstraint("repository_id", name=op.f("pk_repository_search_documents")),
    )
    op.create_index(
        "ix_repository_search_documents_document",
        "repository_search_documents",
        ["document"],
        postgresql_using="gin",
    )

    op.create_index("ix_repositories_name_lower", "repositories", [sa.text("lower(name)")])
    op.create_index(
        "ix_repositories_name_trgm",
        "repositories",
        [sa.func.lower(sa.text("name")).label("lower_name")],
        postgresql_using="gin",
        postgresql_ops={"lower_name": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_repositories_full_name_trgm",
        "repositories",
        [sa.func.lower(sa.text("full_name")).label("lower_full_name")],
        postgresql_using="gin",
        postgresql_ops={"lower_full_name": "gin_trgm_ops"},
    )


def downgrade() -> None:
    op.drop_index("ix_repositories_full_name_trgm", table_name="repositories")
    op.drop_index("ix_repositories_name_trgm", table_name="repositories")
    op.drop_index("ix_repositories_name_lower", table_name="repositories")
    op.drop_index(
        "ix_repository_search_documents_document", table_name="repository_search_documents"
    )
    op.drop_table("repository_search_documents")
    op.drop_table("search_refresh_runs")
