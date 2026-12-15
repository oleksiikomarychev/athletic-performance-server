"""add settlement_mode and activated_at to coach_athlete_links

Revision ID: 20261215_settlement_activated
Revises: 20261212_reviews_sync
Create Date: 2026-12-15
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_settlement_activated"
down_revision = "20261212_reviews_sync"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("coach_athlete_links")}

    if "settlement_mode" not in cols:
        op.add_column(
            "coach_athlete_links",
            sa.Column(
                "settlement_mode",
                sa.String(length=32),
                nullable=False,
                server_default="off_platform",
            ),
        )

    if "activated_at" not in cols:
        op.add_column(
            "coach_athlete_links",
            sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.execute(
            sa.text(
                """
                UPDATE coach_athlete_links
                SET activated_at = COALESCE(accepted_at, created_at)
                WHERE status IN ('active', 'ended') AND activated_at IS NULL
                """
            )
        )

    # Relax positive amount constraint so off_platform entitlements may record amount_minor >= 0
    if bind.dialect.name == "postgresql":
        op.execute(
            sa.text(
                "ALTER TABLE coaching_entitlements DROP CONSTRAINT IF EXISTS ck_coaching_entitlements_amount_positive"
            )
        )
        op.create_check_constraint(
            "ck_coaching_entitlements_amount_positive",
            "coaching_entitlements",
            "(provider = 'off_platform' AND amount_minor >= 0) OR amount_minor > 0",
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("coach_athlete_links")}

    if "activated_at" in cols:
        op.drop_column("coach_athlete_links", "activated_at")
    if "settlement_mode" in cols:
        op.drop_column("coach_athlete_links", "settlement_mode")
