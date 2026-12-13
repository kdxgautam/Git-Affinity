"""Revocable sessions and minimal first-party beta data."""

import sqlalchemy as sa
from alembic import op

revision = "0012_launch"
down_revision = "0011_recommend_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "launch_accounts",
        sa.Column("github_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("login", sa.Text(), unique=True),
        sa.Column("actor", sa.Text(), nullable=False, unique=True),
    )
    op.create_table(
        "launch_sessions",
        sa.Column("digest", sa.Text(), primary_key=True),
        sa.Column(
            "github_id",
            sa.BigInteger(),
            sa.ForeignKey("launch_accounts.github_id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
    )
    op.create_table(
        "launch_events",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("actor", sa.Text(), nullable=False, index=True),
        sa.Column("authenticated", sa.Boolean(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.BigInteger()),
        sa.Column("position", sa.Integer()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
            index=True,
        ),
    )
    op.create_table(
        "launch_feedback",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("actor", sa.Text(), nullable=False, index=True),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
            index=True,
        ),
    )
    op.create_table(
        "recommendation_feedback",
        sa.Column(
            "github_id",
            sa.BigInteger(),
            sa.ForeignKey("launch_accounts.github_id", ondelete="CASCADE"),
            primary_key=True,
            autoincrement=False,
        ),
        sa.Column(
            "repository_id",
            sa.BigInteger(),
            sa.ForeignKey("repositories.github_id", ondelete="CASCADE"),
            primary_key=True,
            autoincrement=False,
        ),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("strategy", sa.Text()),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    for table in (
        "recommendation_feedback",
        "launch_feedback",
        "launch_events",
        "launch_sessions",
        "launch_accounts",
    ):
        op.drop_table(table)
