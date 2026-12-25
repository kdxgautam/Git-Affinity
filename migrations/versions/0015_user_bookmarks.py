"""Add user_bookmarks table for saved repositories (max 20 per signed-in user)."""

import sqlalchemy as sa
from alembic import op

revision = "0015_user_bookmarks"
down_revision = "0014_m23_profiles_and_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_bookmarks",
        sa.Column(
            "github_id",
            sa.BigInteger(),
            sa.ForeignKey("launch_accounts.github_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            sa.BigInteger(),
            sa.ForeignKey("repositories.github_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("github_id", "repository_id", name="pk_user_bookmarks"),
    )
    op.create_index(
        "ix_user_bookmarks_github_created",
        "user_bookmarks",
        ["github_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_user_bookmarks_github_created", table_name="user_bookmarks")
    op.drop_table("user_bookmarks")
