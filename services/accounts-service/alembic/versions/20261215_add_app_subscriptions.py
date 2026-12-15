"""add user_app_subscriptions and app_subscription_events tables

Revision ID: 20261215_app_subscriptions
Revises: 20261212_training_public
Create Date: 2026-12-15
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261215_app_subscriptions"
down_revision = "20261212_training_public"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "user_app_subscriptions" not in tables:
        op.create_table(
            "user_app_subscriptions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("product_tier", sa.String(length=32), nullable=False),
            sa.Column("provider", sa.String(length=64), nullable=False),
            sa.Column("external_subscription_id", sa.String(length=255), nullable=True),
            sa.Column("external_app_user_id", sa.String(length=255), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=True),
            sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
            sa.Column("grace_period_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_event_timestamp_ms", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("user_id", "product_tier", name="uq_user_app_subscriptions_user_tier"),
        )
        op.create_index("ix_user_app_subscriptions_user_id", "user_app_subscriptions", ["user_id"])

    if "app_subscription_events" not in tables:
        op.create_table(
            "app_subscription_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("provider", sa.String(length=64), nullable=False),
            sa.Column("provider_event_id", sa.String(length=255), nullable=False),
            sa.Column("user_id", sa.String(), nullable=True),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("event_timestamp_ms", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("outcome", sa.String(length=32), nullable=False),
            sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("provider", "provider_event_id", name="uq_app_subscription_events_provider_event"),
        )
        op.create_index("ix_app_subscription_events_user_id", "app_subscription_events", ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "app_subscription_events" in tables:
        op.drop_table("app_subscription_events")
    if "user_app_subscriptions" in tables:
        op.drop_table("user_app_subscriptions")
