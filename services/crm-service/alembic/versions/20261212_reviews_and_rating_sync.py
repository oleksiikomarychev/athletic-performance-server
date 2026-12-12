"""enforce one editable review per coach-athlete pair and add durable rating sync state

Revision ID: 20261212_reviews_sync
Revises: 20261212_rel_entitlements
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261212_reviews_sync"
down_revision = "20261212_rel_entitlements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # 1. Deduplicate legacy coach_reviews by (coach_id, reviewer_id), keeping the newest row
    op.execute(
        sa.text(
            """
            WITH ranked AS (
                SELECT
                    id,
                    ROW_NUMBER() OVER (
                        PARTITION BY coach_id, reviewer_id
                        ORDER BY updated_at DESC, id DESC
                    ) AS rn
                FROM coach_reviews
            )
            DELETE FROM coach_reviews
            WHERE id IN (SELECT id FROM ranked WHERE rn > 1)
            """
        )
    )

    existing_uqs = {uq["name"] for uq in inspector.get_unique_constraints("coach_reviews")}
    if "uq_link_reviewer" in existing_uqs:
        op.drop_constraint("uq_link_reviewer", "coach_reviews", type_="unique")
    if "uq_coach_reviewer" not in existing_uqs:
        op.create_unique_constraint("uq_coach_reviewer", "coach_reviews", ["coach_id", "reviewer_id"])

    existing_tables = set(inspector.get_table_names())
    if "coach_rating_sync_state" not in existing_tables:
        op.create_table(
            "coach_rating_sync_state",
            sa.Column("coach_id", sa.String(length=255), primary_key=True),
            sa.Column("average_rating", sa.Float(), nullable=True),
            sa.Column("review_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("pending_sync", sa.Boolean(), nullable=False, server_default=sa.text("true"), index=True),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )


def downgrade() -> None:
    op.drop_table("coach_rating_sync_state")
    op.drop_constraint("uq_coach_reviewer", "coach_reviews", type_="unique")
    op.create_unique_constraint("uq_link_reviewer", "coach_reviews", ["link_id", "reviewer_id"])
