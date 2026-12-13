"""Shared short-lived rate buckets and expensive work leases."""

import sqlalchemy as sa
from alembic import op

revision = "0013_abuse"
down_revision = "0012_launch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rate_buckets",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("used", sa.Integer(), nullable=False),
    )
    op.create_table(
        "work_leases",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("token", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
    )


def downgrade() -> None:
    op.drop_table("work_leases")
    op.drop_table("rate_buckets")
