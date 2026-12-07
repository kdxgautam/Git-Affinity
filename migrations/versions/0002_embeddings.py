"""M2 embeddings schema (additive): pgvector extension, embedding spaces, documents,
content-addressed cache, index entries, budget ledger, request log, query cache,
subsets, quality features and evaluation tables.

Vectors are fixed at 768 dimensions; `embedding_spaces.dimensions` is CHECKed to 768.
Per-space partial HNSW indexes are created at runtime by
`PostgresEmbeddingStore.ensure_space` (space keys are data, not schema).

Enum values are frozen here on purpose (see 0001_initial); tests compare them with the
current StrEnums.

Revision ID: 0002_embeddings
Revises: 0001_initial
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0002_embeddings"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
DIMENSIONS = 768
USD = sa.Numeric(14, 8)

PROVIDERS = ("gemini", "openai")
REPRESENTATIONS = ("profile", "chunk")
SUBJECT_KINDS = ("catalog", "external")
LEDGER_STATUSES = ("reserved", "committed", "released", "unknown")
EMBEDDING_RUN_STATUSES = ("running", "completed", "partial", "failed", "cancelled")

M2_TABLES = (
    "embedding_spaces",
    "external_repositories",
    "embedding_runs",
    "embedding_documents",
    "embedding_cache",
    "embedding_index_entries",
    "spend_ledger",
    "embedding_requests",
    "query_cache",
    "embedding_subsets",
    "repository_quality_features",
    "eval_query_sets",
    "eval_queries",
    "eval_judgments",
    "eval_runs",
    "eval_results",
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _now() -> sa.TextClause:
    return sa.text("now()")


def _empty_jsonb() -> sa.TextClause:
    return sa.text("'{}'::jsonb")


def _empty_text_array() -> sa.TextClause:
    return sa.text("'{}'::text[]")


def _fk(
    table: str,
    column: str,
    target: str,
    target_column: str,
    ondelete: str,
    *,
    name: str | None = None,
) -> sa.ForeignKeyConstraint:
    # Default name follows the models' naming convention; long ones are explicit
    # (PostgreSQL identifiers are limited to 63 bytes).
    return sa.ForeignKeyConstraint(
        [column],
        [f"{target}.{target_column}"],
        name=name or f"fk_{table}_{column}_{target}",
        ondelete=ondelete,
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "embedding_spaces",
        sa.Column("space_key", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("format_version", sa.Text(), nullable=False),
        sa.Column("distance", sa.Text(), server_default="cosine", nullable=False),
        sa.Column("max_input_tokens", sa.Integer(), nullable=False),
        sa.Column("price_per_mtok_usd", sa.Numeric(10, 4), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", TZ, server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("space_key", name="pk_embedding_spaces"),
        sa.CheckConstraint(_in("provider", PROVIDERS), name="ck_embedding_spaces_provider"),
        sa.CheckConstraint(f"dimensions = {DIMENSIONS}", name="ck_embedding_spaces_dimensions"),
        sa.CheckConstraint("distance = 'cosine'", name="ck_embedding_spaces_distance"),
        sa.CheckConstraint(
            "max_input_tokens > 0", name="ck_embedding_spaces_max_input_tokens_positive"
        ),
        sa.CheckConstraint(
            "price_per_mtok_usd >= 0", name="ck_embedding_spaces_price_non_negative"
        ),
    )

    op.create_table(
        "external_repositories",
        sa.Column("github_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("owner_login", sa.Text(), nullable=True),
        sa.Column("owner_type", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "topics",
            postgresql.ARRAY(sa.Text()),
            server_default=_empty_text_array(),
            nullable=False,
        ),
        sa.Column("primary_language", sa.Text(), nullable=True),
        sa.Column("license_spdx_id", sa.Text(), nullable=True),
        sa.Column("readme_text", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.CHAR(64), nullable=True),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("last_verified_at", TZ, nullable=True),
        sa.PrimaryKeyConstraint("github_id", name="pk_external_repositories"),
    )

    op.create_table(
        "embedding_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("space_key", sa.Text(), nullable=False),
        sa.Column("builder_version", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("params", postgresql.JSONB(), server_default=_empty_jsonb(), nullable=False),
        sa.Column("counters", postgresql.JSONB(), server_default=_empty_jsonb(), nullable=False),
        sa.Column("cost_usd", USD, server_default="0", nullable=False),
        sa.Column("latency_p50_ms", sa.Float(), nullable=True),
        sa.Column("latency_p95_ms", sa.Float(), nullable=True),
        sa.Column(
            "failure_summary",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("git_commit", sa.Text(), nullable=True),
        sa.Column("started_at", TZ, nullable=False),
        sa.Column("completed_at", TZ, nullable=True),
        sa.Column("heartbeat_at", TZ, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_embedding_runs"),
        _fk("embedding_runs", "space_key", "embedding_spaces", "space_key", "RESTRICT"),
        sa.CheckConstraint(_in("status", EMBEDDING_RUN_STATUSES), name="ck_embedding_runs_status"),
    )
    op.create_index(
        "ix_embedding_runs_space_key_started_at", "embedding_runs", ["space_key", "started_at"]
    )

    op.create_table(
        "embedding_documents",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("subject_kind", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.BigInteger(), nullable=True),
        sa.Column("external_repository_id", sa.BigInteger(), nullable=True),
        sa.Column("builder_version", sa.Text(), nullable=False),
        sa.Column("representation", sa.Text(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("section_kind", sa.Text(), nullable=True),
        sa.Column("section_title", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("text_sha256", sa.CHAR(64), nullable=False),
        sa.Column("source_content_hash", sa.CHAR(64), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", TZ, server_default=_now(), nullable=False),
        sa.Column("superseded_at", TZ, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_embedding_documents"),
        _fk("embedding_documents", "repository_id", "repositories", "github_id", "CASCADE"),
        _fk(
            "embedding_documents",
            "external_repository_id",
            "external_repositories",
            "github_id",
            "CASCADE",
            name="fk_embedding_documents_external_repository_id",
        ),
        sa.CheckConstraint(
            _in("subject_kind", SUBJECT_KINDS), name="ck_embedding_documents_subject_kind"
        ),
        sa.CheckConstraint(
            _in("representation", REPRESENTATIONS),
            name="ck_embedding_documents_representation",
        ),
        sa.CheckConstraint(
            "(subject_kind = 'catalog' AND repository_id IS NOT NULL"
            " AND external_repository_id IS NULL)"
            " OR (subject_kind = 'external' AND external_repository_id IS NOT NULL"
            " AND repository_id IS NULL)",
            name="ck_embedding_documents_exactly_one_subject",
        ),
        sa.CheckConstraint(
            "chunk_index >= 0", name="ck_embedding_documents_chunk_index_non_negative"
        ),
        sa.CheckConstraint(
            "representation <> 'profile' OR chunk_index = 0",
            name="ck_embedding_documents_profile_chunk_index",
        ),
    )
    op.create_index(
        "uq_embedding_documents_current",
        "embedding_documents",
        [
            "subject_kind",
            sa.text("coalesce(repository_id, external_repository_id)"),
            "builder_version",
            "representation",
            "chunk_index",
        ],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_index(
        "ix_embedding_documents_repository_id", "embedding_documents", ["repository_id"]
    )
    op.create_index(
        "ix_embedding_documents_external_repository_id",
        "embedding_documents",
        ["external_repository_id"],
    )

    op.create_table(
        "embedding_cache",
        sa.Column("space_key", sa.Text(), nullable=False),
        sa.Column("input_sha256", sa.CHAR(64), nullable=False),
        sa.Column("embedding", Vector(DIMENSIONS), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("tokens_estimated", sa.Boolean(), nullable=False),
        sa.Column("original_tokens", sa.Integer(), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.Column(
            "provider_truncated", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("model_version", sa.Text(), nullable=True),
        sa.Column("run_id", sa.UUID(), nullable=True),
        sa.Column("created_at", TZ, server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("space_key", "input_sha256", name="pk_embedding_cache"),
        _fk("embedding_cache", "space_key", "embedding_spaces", "space_key", "RESTRICT"),
        _fk("embedding_cache", "run_id", "embedding_runs", "id", "SET NULL"),
    )

    op.create_table(
        "embedding_index_entries",
        sa.Column("space_key", sa.Text(), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("representation", sa.Text(), nullable=False),
        sa.Column("builder_version", sa.Text(), nullable=False),
        sa.Column("subject_kind", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.BigInteger(), nullable=True),
        sa.Column("external_repository_id", sa.BigInteger(), nullable=True),
        sa.Column("input_sha256", sa.CHAR(64), nullable=False),
        sa.Column("embedding", Vector(DIMENSIONS), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=True),
        sa.Column("created_at", TZ, server_default=_now(), nullable=False),
        sa.Column("deactivated_at", TZ, nullable=True),
        sa.PrimaryKeyConstraint("space_key", "document_id", name="pk_embedding_index_entries"),
        _fk("embedding_index_entries", "space_key", "embedding_spaces", "space_key", "RESTRICT"),
        _fk("embedding_index_entries", "document_id", "embedding_documents", "id", "CASCADE"),
        _fk("embedding_index_entries", "repository_id", "repositories", "github_id", "CASCADE"),
        _fk(
            "embedding_index_entries",
            "external_repository_id",
            "external_repositories",
            "github_id",
            "CASCADE",
            name="fk_embedding_index_entries_external_repository_id",
        ),
        _fk("embedding_index_entries", "run_id", "embedding_runs", "id", "SET NULL"),
        sa.ForeignKeyConstraint(
            ["space_key", "input_sha256"],
            ["embedding_cache.space_key", "embedding_cache.input_sha256"],
            name="fk_embedding_index_entries_cache",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            _in("subject_kind", SUBJECT_KINDS), name="ck_embedding_index_entries_subject_kind"
        ),
        sa.CheckConstraint(
            _in("representation", REPRESENTATIONS),
            name="ck_embedding_index_entries_representation",
        ),
    )
    op.create_index(
        "ix_embedding_index_entries_document_id", "embedding_index_entries", ["document_id"]
    )
    op.create_index(
        "ix_embedding_index_entries_repository_id", "embedding_index_entries", ["repository_id"]
    )

    op.create_table(
        "spend_ledger",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("space_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("estimated_usd", USD, nullable=False),
        sa.Column("actual_usd", USD, nullable=True),
        sa.Column("tokens", sa.Integer(), nullable=True),
        sa.Column("created_at", TZ, server_default=_now(), nullable=False),
        sa.Column("settled_at", TZ, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_spend_ledger"),
        _fk("spend_ledger", "run_id", "embedding_runs", "id", "RESTRICT"),
        _fk("spend_ledger", "space_key", "embedding_spaces", "space_key", "RESTRICT"),
        sa.CheckConstraint(_in("status", LEDGER_STATUSES), name="ck_spend_ledger_status"),
        sa.CheckConstraint("estimated_usd >= 0", name="ck_spend_ledger_estimated_non_negative"),
        sa.CheckConstraint(
            "actual_usd IS NULL OR actual_usd >= 0", name="ck_spend_ledger_actual_non_negative"
        ),
        sa.CheckConstraint(
            "status <> 'committed' OR actual_usd IS NOT NULL",
            name="ck_spend_ledger_committed_has_actual",
        ),
    )
    op.create_index("ix_spend_ledger_run_id", "spend_ledger", ["run_id"])
    op.create_index("ix_spend_ledger_status", "spend_ledger", ["status"])

    op.create_table(
        "embedding_requests",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("space_key", sa.Text(), nullable=False),
        sa.Column("n_inputs", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("tokens_estimated", sa.Boolean(), nullable=False),
        sa.Column("cost_usd", USD, nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_type", sa.Text(), nullable=True),
        sa.Column("sdk_version", sa.Text(), nullable=False),
        sa.Column("model_version", sa.Text(), nullable=True),
        sa.Column("ledger_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", TZ, server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_embedding_requests"),
        _fk("embedding_requests", "run_id", "embedding_runs", "id", "CASCADE"),
        _fk("embedding_requests", "ledger_id", "spend_ledger", "id", "SET NULL"),
    )
    op.create_index("ix_embedding_requests_run_id", "embedding_requests", ["run_id"])

    op.create_table(
        "query_cache",
        sa.Column("space_key", sa.Text(), nullable=False),
        sa.Column("query_sha256", sa.CHAR(64), nullable=False),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(DIMENSIONS), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("created_at", TZ, server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("space_key", "query_sha256", name="pk_query_cache"),
        _fk("query_cache", "space_key", "embedding_spaces", "space_key", "RESTRICT"),
    )

    op.create_table(
        "embedding_subsets",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.BigInteger(), nullable=False),
        sa.Column("stratum", postgresql.JSONB(), server_default=_empty_jsonb(), nullable=False),
        sa.PrimaryKeyConstraint("name", "repository_id", name="pk_embedding_subsets"),
        _fk("embedding_subsets", "repository_id", "repositories", "github_id", "CASCADE"),
    )

    op.create_table(
        "repository_quality_features",
        sa.Column("repository_id", sa.BigInteger(), nullable=False),
        sa.Column("feature_version", sa.Text(), nullable=False),
        sa.Column("computed_at", TZ, nullable=False),
        sa.Column("bulk_created_burst", sa.Boolean(), nullable=True),
        sa.Column("burst_size", sa.Integer(), nullable=True),
        sa.Column("shared_content_count", sa.Integer(), nullable=True),
        sa.Column("pushed_within_1d_of_creation", sa.Boolean(), nullable=True),
        sa.Column("star_bucket", sa.Text(), nullable=True),
        sa.Column("age_bucket", sa.Text(), nullable=True),
        sa.Column("activity_bucket", sa.Text(), nullable=True),
        sa.Column("readme_chars", sa.Integer(), nullable=True),
        sa.Column("has_description", sa.Boolean(), nullable=True),
        sa.Column("topic_count", sa.Integer(), nullable=True),
        sa.Column("org_eligible_count", sa.Integer(), nullable=True),
        sa.Column("org_share", sa.REAL(), nullable=True),
        sa.Column("ingestion_source", sa.Text(), nullable=True),
        sa.Column("org_expanded", sa.Boolean(), nullable=True),
        sa.Column(
            "inferred_domains",
            postgresql.ARRAY(sa.Text()),
            server_default=_empty_text_array(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("repository_id", name="pk_repository_quality_features"),
        _fk("repository_quality_features", "repository_id", "repositories", "github_id", "CASCADE"),
    )

    op.create_table(
        "eval_query_sets",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.CHAR(64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", TZ, server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("name", name="pk_eval_query_sets"),
        sa.CheckConstraint("kind IN ('known_item', 'discovery')", name="ck_eval_query_sets_kind"),
    )

    op.create_table(
        "eval_queries",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("query_set", sa.Text(), nullable=False),
        sa.Column("query_key", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("intent", sa.Text(), nullable=True),
        sa.Column("target_repository_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "tags", postgresql.ARRAY(sa.Text()), server_default=_empty_text_array(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_eval_queries"),
        _fk("eval_queries", "query_set", "eval_query_sets", "name", "CASCADE"),
        _fk("eval_queries", "target_repository_id", "repositories", "github_id", "SET NULL"),
        sa.UniqueConstraint("query_set", "query_key", name="uq_eval_queries_query_set_query_key"),
    )

    op.create_table(
        "eval_judgments",
        sa.Column("query_id", sa.BigInteger(), nullable=False),
        sa.Column("repository_id", sa.BigInteger(), nullable=False),
        sa.Column("judge", sa.Text(), nullable=False),
        sa.Column("grade", sa.SmallInteger(), nullable=False),
        sa.Column("hard_negative", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("provisional", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("labeled_at", TZ, server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("query_id", "repository_id", "judge", name="pk_eval_judgments"),
        _fk("eval_judgments", "query_id", "eval_queries", "id", "CASCADE"),
        _fk("eval_judgments", "repository_id", "repositories", "github_id", "CASCADE"),
        sa.CheckConstraint("grade BETWEEN 0 AND 3", name="ck_eval_judgments_grade"),
    )

    op.create_table(
        "eval_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("query_set", sa.Text(), nullable=False),
        sa.Column("space_key", sa.Text(), nullable=False),
        sa.Column("builder_version", sa.Text(), nullable=False),
        sa.Column("strategy", sa.Text(), nullable=False),
        sa.Column("index_kind", sa.Text(), nullable=False),
        sa.Column(
            "index_params", postgresql.JSONB(), server_default=_empty_jsonb(), nullable=False
        ),
        sa.Column("subset_name", sa.Text(), nullable=True),
        sa.Column("subset_sha256", sa.CHAR(64), nullable=True),
        sa.Column("query_set_sha256", sa.CHAR(64), nullable=True),
        sa.Column("judgments_sha256", sa.CHAR(64), nullable=True),
        sa.Column("git_commit", sa.Text(), nullable=True),
        sa.Column("metrics", postgresql.JSONB(), server_default=_empty_jsonb(), nullable=False),
        sa.Column("created_at", TZ, server_default=_now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_eval_runs"),
        _fk("eval_runs", "query_set", "eval_query_sets", "name", "RESTRICT"),
        _fk("eval_runs", "space_key", "embedding_spaces", "space_key", "RESTRICT"),
        sa.CheckConstraint("index_kind IN ('exact', 'hnsw')", name="ck_eval_runs_index_kind"),
    )

    op.create_table(
        "eval_results",
        sa.Column("eval_run_id", sa.UUID(), nullable=False),
        sa.Column("query_id", sa.BigInteger(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("repository_id", sa.BigInteger(), nullable=False),
        sa.Column("score", sa.REAL(), nullable=True),
        sa.PrimaryKeyConstraint("eval_run_id", "query_id", "rank", name="pk_eval_results"),
        _fk("eval_results", "eval_run_id", "eval_runs", "id", "CASCADE"),
        _fk("eval_results", "query_id", "eval_queries", "id", "CASCADE"),
        sa.CheckConstraint("rank >= 1", name="ck_eval_results_rank_positive"),
    )


def downgrade() -> None:
    # Exists for completeness only; GitAffinity tooling never runs downgrades. The
    # `vector` extension is left installed (other objects may depend on it). Runtime
    # HNSW indexes are dropped with embedding_index_entries.
    for table in reversed(M2_TABLES):
        op.drop_table(table)
