"""Initial M1 schema: organizations, repositories, repository_topics, ingestion_runs,
sync_state. No vector extension, tables or indexes.

Enum values are frozen here on purpose (a migration must not change meaning when
application enums evolve); tests assert they match the current StrEnums.

Revision ID: 0001_initial
Revises:
Create Date: 2025-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)

RUN_TYPES = ("discover", "organization")
RUN_STATUSES = ("pending", "running", "completed", "partial", "failed", "cancelled")
README_STATUSES = ("present", "truncated", "missing", "not_fetched")
ELIGIBILITY_STATUSES = ("eligible", "rejected")
INGESTION_SOURCES = ("search", "org_repos", "repo_detail")
REJECTION_REASONS = (
    "not_public",
    "not_organization_owned",
    "archived",
    "disabled",
    "fork",
    "license_missing",
    "license_unverified",
    "license_not_open_source",
    "metadata_incomplete",
    "insufficient_content",
)
PARTITION_SOURCES = ("search", "org")
PARTITION_STATUSES = ("pending", "in_progress", "completed", "split", "failed")

RUN_COUNTER_COLUMNS = (
    "request_count",
    "search_request_count",
    "core_request_count",
    "retry_count",
    "failed_request_count",
    "discovered_count",
    "accepted_count",
    "rejected_count",
    "inserted_count",
    "updated_count",
    "failed_count",
    "duplicate_count",
    "stale_skipped_count",
    "readme_fetch_count",
)


def _values(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({_values(values)})"


def _non_negative(column: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        f"{column} IS NULL OR {column} >= 0",
        name=f"ck_repositories_{column}_non_negative",
    )


def upgrade() -> None:
    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("run_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        sa.Column("started_at", TZ, nullable=False),
        sa.Column("completed_at", TZ, nullable=True),
        sa.Column("heartbeat_at", TZ, nullable=True),
        *(
            sa.Column(name, sa.Integer(), server_default="0", nullable=False)
            for name in RUN_COUNTER_COLUMNS
        ),
        sa.Column(
            "counters", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "failure_summary",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ingestion_runs"),
        sa.CheckConstraint(_in("run_type", RUN_TYPES), name="ck_ingestion_runs_run_type"),
        sa.CheckConstraint(_in("status", RUN_STATUSES), name="ck_ingestion_runs_status"),
    )
    op.create_index("ix_ingestion_runs_started_at", "ingestion_runs", ["started_at"])

    op.create_table(
        "organizations",
        sa.Column("github_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("login", sa.Text(), nullable=False),
        sa.Column("html_url", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("github_created_at", TZ, nullable=True),
        sa.Column("first_seen_at", TZ, nullable=False),
        sa.Column("last_seen_at", TZ, nullable=False),
        sa.Column("last_verified_at", TZ, nullable=False),
        sa.Column("details_verified_at", TZ, nullable=True),
        sa.PrimaryKeyConstraint("github_id", name="pk_organizations"),
    )
    op.create_index("ix_organizations_login_lower", "organizations", [sa.text("lower(login)")])

    op.create_table(
        "repositories",
        sa.Column("github_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("organization_login", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("readme_text", sa.Text(), nullable=True),
        sa.Column("readme_status", sa.Text(), nullable=False),
        sa.Column("readme_size_bytes", sa.Integer(), nullable=True),
        sa.Column("readme_truncated", sa.Boolean(), nullable=False),
        sa.Column("primary_language", sa.Text(), nullable=True),
        sa.Column("license_spdx_id", sa.Text(), nullable=True),
        sa.Column("html_url", sa.Text(), nullable=False),
        sa.Column("default_branch", sa.Text(), nullable=True),
        sa.Column("stargazers_count", sa.Integer(), nullable=True),
        sa.Column("forks_count", sa.Integer(), nullable=True),
        sa.Column("open_issues_count", sa.Integer(), nullable=True),
        sa.Column("github_created_at", TZ, nullable=True),
        sa.Column("github_updated_at", TZ, nullable=True),
        sa.Column("github_pushed_at", TZ, nullable=True),
        sa.Column("visibility", sa.Text(), nullable=False),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("is_disabled", sa.Boolean(), nullable=False),
        sa.Column("is_fork", sa.Boolean(), nullable=False),
        sa.Column("eligibility_status", sa.Text(), nullable=False),
        sa.Column(
            "rejection_reasons",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("ingestion_source", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.CHAR(64), nullable=True),
        sa.Column("first_seen_at", TZ, nullable=False),
        sa.Column("last_seen_at", TZ, nullable=False),
        sa.Column("last_verified_at", TZ, nullable=False),
        sa.Column("last_ingestion_run_id", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("github_id", name="pk_repositories"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.github_id"],
            name="fk_repositories_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["last_ingestion_run_id"],
            ["ingestion_runs.id"],
            name="fk_repositories_last_ingestion_run_id_ingestion_runs",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            _in("readme_status", README_STATUSES), name="ck_repositories_readme_status"
        ),
        sa.CheckConstraint(
            _in("eligibility_status", ELIGIBILITY_STATUSES),
            name="ck_repositories_eligibility_status",
        ),
        sa.CheckConstraint(
            _in("ingestion_source", INGESTION_SOURCES), name="ck_repositories_ingestion_source"
        ),
        sa.CheckConstraint(
            f"rejection_reasons <@ ARRAY[{_values(REJECTION_REASONS)}]::text[]",
            name="ck_repositories_rejection_reasons_known",
        ),
        sa.CheckConstraint(
            "eligibility_status <> 'eligible' OR rejection_reasons = '{}'::text[]",
            name="ck_repositories_eligible_has_no_rejections",
        ),
        _non_negative("stargazers_count"),
        _non_negative("forks_count"),
        _non_negative("open_issues_count"),
        _non_negative("readme_size_bytes"),
    )
    op.create_index(
        "ix_repositories_full_name_lower", "repositories", [sa.text("lower(full_name)")]
    )
    op.create_index("ix_repositories_organization_id", "repositories", ["organization_id"])
    op.create_index("ix_repositories_eligibility_status", "repositories", ["eligibility_status"])

    op.create_table(
        "repository_topics",
        sa.Column("repository_id", sa.BigInteger(), nullable=False),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("repository_id", "topic", name="pk_repository_topics"),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.github_id"],
            name="fk_repository_topics_repository_id_repositories",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_repository_topics_topic", "repository_topics", ["topic"])

    op.create_table(
        "sync_state",
        sa.Column("partition_key", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("checkpoint", postgresql.JSONB(), nullable=False),
        sa.Column("last_attempted_at", TZ, nullable=True),
        sa.Column("last_successful_at", TZ, nullable=True),
        sa.Column("run_id", sa.UUID(), nullable=True),
        sa.Column("lease_owner_run_id", sa.UUID(), nullable=True),
        sa.Column("lease_expires_at", TZ, nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("partition_key", name="pk_sync_state"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["ingestion_runs.id"],
            name="fk_sync_state_run_id_ingestion_runs",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(_in("source", PARTITION_SOURCES), name="ck_sync_state_source"),
        sa.CheckConstraint(_in("status", PARTITION_STATUSES), name="ck_sync_state_status"),
    )
    op.create_index("ix_sync_state_status", "sync_state", ["status"])


def downgrade() -> None:
    # Exists for completeness only; GitAffinity tooling never runs downgrades.
    op.drop_table("sync_state")
    op.drop_table("repository_topics")
    op.drop_table("repositories")
    op.drop_table("organizations")
    op.drop_table("ingestion_runs")
