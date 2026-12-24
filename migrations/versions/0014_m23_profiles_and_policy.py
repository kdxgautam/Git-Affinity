"""M23 additive schema: developer_profiles, repository_contribution_policy,
extended user_preferences, and launch_events attribution columns."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_m23_profiles_and_policy"
down_revision = "0013_abuse"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Extend user_preferences with explicit user-editable profile corrections.
    op.add_column(
        "user_preferences",
        sa.Column(
            "added_interests",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )
    op.add_column(
        "user_preferences",
        sa.Column(
            "learning_goals",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )
    op.add_column(
        "user_preferences",
        sa.Column(
            "declared_skills",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )
    op.add_column(
        "user_preferences",
        sa.Column(
            "dismissed_topics",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )
    op.add_column(
        "user_preferences",
        sa.Column(
            "corrections_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )

    # 2. Persistent, versioned developer profiles keyed by numeric GitHub ID.
    op.create_table(
        "developer_profiles",
        sa.Column("github_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("login", sa.Text(), nullable=False),
        sa.Column("schema_version", sa.Text(), nullable=False),
        sa.Column("cache_key", sa.Text(), nullable=False),
        sa.Column("evidence_sha256", sa.Text(), nullable=False),
        sa.Column(
            "corrections_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("source_mode", sa.Text(), nullable=False),
        sa.Column(
            "history_complete",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("evidence_payload", postgresql.JSONB(), nullable=False),
        sa.Column("profile_payload", postgresql.JSONB(), nullable=False),
        sa.Column("llm_draft_payload", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "source_mode IN ('deterministic', 'gemini_opt_in')",
            name="ck_developer_profiles_source_mode",
        ),
    )
    op.create_index(
        "ix_developer_profiles_login_lower",
        "developer_profiles",
        [sa.text("lower(login)")],
    )
    op.create_index(
        "ix_developer_profiles_expires_at",
        "developer_profiles",
        ["expires_at"],
    )

    # 3. Separate contribution-policy sidecar (unknown != closed; never mutates vectors).
    op.create_table(
        "repository_contribution_policy",
        sa.Column(
            "repository_id",
            sa.BigInteger(),
            sa.ForeignKey("repositories.github_id", ondelete="CASCADE"),
            primary_key=True,
            autoincrement=False,
        ),
        sa.Column("policy_version", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "has_contributing_heading",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("external_merged_prs_90d", sa.Integer(), nullable=True),
        sa.Column("distinct_external_authors_90d", sa.Integer(), nullable=True),
        sa.Column("maintainer_last_active_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('open', 'restricted', 'closed', 'unknown')",
            name="ck_repository_contribution_policy_status",
        ),
    )
    op.create_index(
        "ix_repo_contrib_policy_version_status",
        "repository_contribution_policy",
        ["policy_version", "status"],
    )

    # 4. Ranking variant & section attribution on launch_events (all nullable).
    op.add_column("launch_events", sa.Column("variant", sa.Text(), nullable=True))
    op.add_column("launch_events", sa.Column("feature_snapshot", sa.Text(), nullable=True))
    op.add_column("launch_events", sa.Column("section", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("launch_events", "section")
    op.drop_column("launch_events", "feature_snapshot")
    op.drop_column("launch_events", "variant")

    op.drop_index(
        "ix_repo_contrib_policy_version_status",
        table_name="repository_contribution_policy",
    )
    op.drop_table("repository_contribution_policy")

    op.drop_index("ix_developer_profiles_expires_at", table_name="developer_profiles")
    op.drop_index("ix_developer_profiles_login_lower", table_name="developer_profiles")
    op.drop_table("developer_profiles")

    op.drop_column("user_preferences", "corrections_version")
    op.drop_column("user_preferences", "dismissed_topics")
    op.drop_column("user_preferences", "declared_skills")
    op.drop_column("user_preferences", "learning_goals")
    op.drop_column("user_preferences", "added_interests")
