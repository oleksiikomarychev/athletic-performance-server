"""Add owner_id to webhook_subscriptions

Revision ID: 005_add_webhook_owner_id
Revises: 004, 96fd93b36bc8
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "005_add_webhook_owner_id"
down_revision: tuple[str, str] | str | None = ("004", "96fd93b36bc8")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("webhook_subscriptions")}
    if "owner_id" not in cols:
        op.add_column("webhook_subscriptions", sa.Column("owner_id", sa.String(length=255), nullable=True))

    existing_indexes = {idx["name"] for idx in inspector.get_indexes("webhook_subscriptions")}
    if "idx_webhook_subscriptions_owner_id" not in existing_indexes:
        op.create_index("idx_webhook_subscriptions_owner_id", "webhook_subscriptions", ["owner_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("webhook_subscriptions")}
    if "idx_webhook_subscriptions_owner_id" in existing_indexes:
        op.drop_index("idx_webhook_subscriptions_owner_id", table_name="webhook_subscriptions")
    cols = {c["name"] for c in inspector.get_columns("webhook_subscriptions")}
    if "owner_id" in cols:
        op.drop_column("webhook_subscriptions", "owner_id")
