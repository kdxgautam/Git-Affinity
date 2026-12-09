"""M4.1 relevance judging (additive; M2 rows keep their meaning).

- `eval_query_sets.kind` also allows 'relevance'.
- `eval_judgments`: judge provenance (config, prompt and rubric version, evidence hash,
  cache key, evidence flags), uncertainty/interpretation, and human-review state
  (`skipped`, `first_grade` = the independent first grade, `revised_after_model`,
  `history`). `grade` may be NULL only when `skipped`.
- `judge_spend_ledger` + `judge_requests`: a judging budget separate from embedding
  spend, and a log of every provider attempt.

Revision ID: 0007_relevance_judging
Revises: 0006_search_benchmarks
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_relevance_judging"
down_revision: str | None = "0006_search_benchmarks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LEDGER_STATUSES = ("reserved", "committed", "released", "unknown")


def upgrade() -> None:
    # 0002 named it through the naming convention, hence the doubled prefix.
    op.drop_constraint(
        op.f("ck_eval_query_sets_ck_eval_query_sets_kind"), "eval_query_sets", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_eval_query_sets_kind"),
        "eval_query_sets",
        "kind IN ('known_item', 'discovery', 'relevance')",
    )
    op.alter_column("eval_judgments", "grade", existing_type=sa.SmallInteger(), nullable=True)
    add = lambda col: op.add_column("eval_judgments", col)  # noqa: E731
    add(sa.Column("uncertainty", sa.Text(), nullable=True))
    add(sa.Column("interpretation", sa.Text(), nullable=True))
    add(sa.Column("skipped", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    add(sa.Column("first_grade", sa.SmallInteger(), nullable=True))
    add(
        sa.Column(
            "revised_after_model", sa.Boolean(), server_default=sa.text("false"), nullable=False
        )
    )
    add(
        sa.Column(
            "history", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        )
    )
    add(sa.Column("judge_config", postgresql.JSONB(), nullable=True))
    add(sa.Column("prompt_version", sa.Text(), nullable=True))
    add(sa.Column("rubric_sha256", sa.CHAR(64), nullable=True))
    add(sa.Column("evidence_sha256", sa.CHAR(64), nullable=True))
    add(sa.Column("cache_key", sa.CHAR(64), nullable=True))
    add(
        sa.Column(
            "evidence_flags",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        )
    )
    op.create_check_constraint(
        op.f("ck_eval_judgments_grade_or_skipped"), "eval_judgments", "skipped OR grade IS NOT NULL"
    )
    op.create_check_constraint(
        op.f("ck_eval_judgments_uncertainty"),
        "eval_judgments",
        "uncertainty IS NULL OR uncertainty IN ('low', 'medium', 'high')",
    )
    op.create_index("ix_eval_judgments_cache_key", "eval_judgments", ["cache_key"])

    statuses = ", ".join(f"'{s}'" for s in LEDGER_STATUSES)
    op.create_table(
        "judge_spend_ledger",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_name", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("estimated_usd", sa.Numeric(14, 8), nullable=False),
        sa.Column("actual_usd", sa.Numeric(14, 8), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"status IN ({statuses})", name=op.f("ck_judge_spend_ledger_status")),
        sa.CheckConstraint(
            "estimated_usd >= 0", name=op.f("ck_judge_spend_ledger_estimated_non_negative")
        ),
        sa.CheckConstraint(
            "actual_usd IS NULL OR actual_usd >= 0",
            name=op.f("ck_judge_spend_ledger_actual_non_negative"),
        ),
        sa.CheckConstraint(
            "status <> 'committed' OR actual_usd IS NOT NULL",
            name=op.f("ck_judge_spend_ledger_committed_has_actual"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_judge_spend_ledger")),
    )
    op.create_index("ix_judge_spend_ledger_run_name", "judge_spend_ledger", ["run_name"])
    op.create_index("ix_judge_spend_ledger_status", "judge_spend_ledger", ["status"])
    op.create_table(
        "judge_requests",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_name", sa.Text(), nullable=False),
        sa.Column("query_id", sa.BigInteger(), nullable=False),
        sa.Column("repository_id", sa.BigInteger(), nullable=False),
        sa.Column("judge", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_type", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("thinking_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(14, 8), nullable=True),
        sa.Column("model_version", sa.Text(), nullable=True),
        sa.Column("raw_response", sa.Text(), nullable=True),
        sa.Column("ledger_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('ok', 'invalid_output', 'provider_error', 'rejected', 'cancelled')",
            name=op.f("ck_judge_requests_status"),
        ),
        sa.ForeignKeyConstraint(
            ["ledger_id"],
            ["judge_spend_ledger.id"],
            ondelete="SET NULL",
            name=op.f("fk_judge_requests_ledger_id_judge_spend_ledger"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_judge_requests")),
    )
    op.create_index("ix_judge_requests_run_name", "judge_requests", ["run_name"])


def downgrade() -> None:
    op.drop_table("judge_requests")
    op.drop_table("judge_spend_ledger")
    op.drop_index("ix_eval_judgments_cache_key", table_name="eval_judgments")
    op.drop_constraint(op.f("ck_eval_judgments_uncertainty"), "eval_judgments", type_="check")
    op.drop_constraint(op.f("ck_eval_judgments_grade_or_skipped"), "eval_judgments", type_="check")
    for col in (
        "evidence_flags",
        "cache_key",
        "evidence_sha256",
        "rubric_sha256",
        "prompt_version",
        "judge_config",
        "history",
        "revised_after_model",
        "first_grade",
        "skipped",
        "interpretation",
        "uncertainty",
    ):
        op.drop_column("eval_judgments", col)
    op.execute("DELETE FROM eval_judgments WHERE grade IS NULL")
    op.alter_column("eval_judgments", "grade", existing_type=sa.SmallInteger(), nullable=False)
    op.drop_constraint(op.f("ck_eval_query_sets_kind"), "eval_query_sets", type_="check")
    op.create_check_constraint(
        op.f("ck_eval_query_sets_ck_eval_query_sets_kind"),
        "eval_query_sets",
        "kind IN ('known_item', 'discovery')",
    )
