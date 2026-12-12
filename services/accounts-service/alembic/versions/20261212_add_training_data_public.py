"""add training_data_public to user_settings

Revision ID: 20261212_training_public
Revises: 20260427_rm_exp_tz
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261212_training_public"
down_revision = "20260427_rm_exp_tz"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("user_settings")}
    if "training_data_public" not in cols:
        op.add_column(
            "user_settings",
            sa.Column(
                "training_data_public",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("user_settings")}
    if "training_data_public" in cols:
        op.drop_column("user_settings", "training_data_public")
