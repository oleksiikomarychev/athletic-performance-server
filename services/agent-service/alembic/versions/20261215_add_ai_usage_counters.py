"""add ai_usage_counters table for per-user monthly AI quotas

Revision ID: 20261215_ai_usage_counters
Revises: 2025_10_28_add_user_avatars
Create Date: 2026-12-15
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_ai_usage_counters"
down_revision = "2025_10_28_add_user_avatars"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "ai_usage_counters" not in tables:
        op.create_table(
            "ai_usage_counters",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.String(length=255), nullable=False),
            sa.Column("feature", sa.String(length=64), nullable=False),
            sa.Column("period_month", sa.String(length=7), nullable=False),
            sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("user_id", "feature", "period_month", name="uq_ai_usage_counters_user_feature_month"),
        )
        op.create_index("ix_ai_usage_counters_user_id", "ai_usage_counters", ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "ai_usage_counters" in tables:
        op.drop_table("ai_usage_counters")
