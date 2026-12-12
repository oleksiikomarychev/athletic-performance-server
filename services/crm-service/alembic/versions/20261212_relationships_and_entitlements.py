"""coaching relationships state machine, 1:N cardinality, and entitlements

Revision ID: 20261212_rel_entitlements
Revises: 20260127_add_coach_reviews
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261212_rel_entitlements"
down_revision = "20260127_add_coach_reviews"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    link_columns = {c["name"] for c in inspector.get_columns("coach_athlete_links")}

    if "accepted_at" not in link_columns:
        op.add_column("coach_athlete_links", sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True))
    if "expires_at" not in link_columns:
        op.add_column("coach_athlete_links", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
        op.create_index("ix_coach_athlete_links_expires_at", "coach_athlete_links", ["expires_at"])

    # 1. Migrate legacy 'paused' links to 'ended'
    op.execute(
        sa.text(
            """
            UPDATE coach_athlete_links
            SET status = 'ended',
                ended_at = COALESCE(ended_at, NOW()),
                ended_reason = COALESCE(ended_reason, 'migrated_from_paused'),
                updated_at = NOW()
            WHERE status = 'paused'
            """
        )
    )

    # 2. Deduplicate athletes with >1 live link before creating partial unique index
    op.execute(
        sa.text(
            """
            WITH ranked AS (
                SELECT
                    id,
                    ROW_NUMBER() OVER (
                        PARTITION BY athlete_id
                        ORDER BY
                            CASE status
                                WHEN 'active' THEN 1
                                WHEN 'accepted' THEN 2
                                WHEN 'pending' THEN 3
                                ELSE 4
                            END,
                            updated_at DESC,
                            id DESC
                    ) AS rn
                FROM coach_athlete_links
                WHERE status IN ('pending', 'accepted', 'active')
            )
            UPDATE coach_athlete_links AS l
            SET status = 'ended',
                ended_at = COALESCE(l.ended_at, NOW()),
                ended_reason = COALESCE(l.ended_reason, 'migrated_cardinality_dedup'),
                updated_at = NOW()
            FROM ranked AS r
            WHERE l.id = r.id AND r.rn > 1
            """
        )
    )

    # 3. Replace rigid (coach_id, athlete_id) unique constraint with partial 1:N index
    existing_uqs = {uq["name"] for uq in inspector.get_unique_constraints("coach_athlete_links")}
    if "uq_coach_athlete_pair" in existing_uqs:
        op.drop_constraint("uq_coach_athlete_pair", "coach_athlete_links", type_="unique")

    existing_indexes = {idx["name"] for idx in inspector.get_indexes("coach_athlete_links")}
    if "ix_coach_athlete_pair" not in existing_indexes:
        op.create_index("ix_coach_athlete_pair", "coach_athlete_links", ["coach_id", "athlete_id"])
    if "uq_one_live_link_per_athlete" not in existing_indexes:
        op.create_index(
            "uq_one_live_link_per_athlete",
            "coach_athlete_links",
            ["athlete_id"],
            unique=True,
            postgresql_where=sa.text("status IN ('pending', 'accepted', 'active')"),
        )

    # 4. Create coaching_entitlements table
    existing_tables = set(inspector.get_table_names())
    if "coaching_entitlements" not in existing_tables:
        op.create_table(
            "coaching_entitlements",
            sa.Column("id", sa.Integer(), primary_key=True, index=True),
            sa.Column(
                "link_id",
                sa.Integer(),
                sa.ForeignKey("coach_athlete_links.id", ondelete="CASCADE"),
                nullable=False,
                index=True,
            ),
            sa.Column("coach_id", sa.String(length=255), nullable=False, index=True),
            sa.Column("athlete_id", sa.String(length=255), nullable=False, index=True),
            sa.Column("provider", sa.String(length=32), nullable=False, index=True),
            sa.Column("external_subscription_id", sa.String(length=255), nullable=True, index=True),
            sa.Column("external_checkout_id", sa.String(length=255), nullable=True, index=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="pending", index=True),
            sa.Column("amount_minor", sa.Integer(), nullable=False),
            sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
            sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=True),
            sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True, index=True),
            sa.Column("grace_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("last_provider_event_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("amount_minor > 0", name="ck_coaching_entitlements_amount_positive"),
            sa.CheckConstraint(
                "status IN ('pending', 'active', 'grace_period', 'canceled_at_period_end', 'expired', 'revoked')",
                name="ck_coaching_entitlements_status",
            ),
        )
        op.create_index(
            "uq_entitlement_provider_sub",
            "coaching_entitlements",
            ["provider", "external_subscription_id"],
            unique=True,
            postgresql_where=sa.text("external_subscription_id IS NOT NULL"),
        )
        op.create_index(
            "uq_entitlement_provider_checkout",
            "coaching_entitlements",
            ["provider", "external_checkout_id"],
            unique=True,
            postgresql_where=sa.text("external_checkout_id IS NOT NULL"),
        )
        op.create_index(
            "ix_coaching_entitlements_link_status",
            "coaching_entitlements",
            ["link_id", "status"],
        )

    # 5. Create billing_provider_events table
    if "billing_provider_events" not in existing_tables:
        op.create_table(
            "billing_provider_events",
            sa.Column("id", sa.Integer(), primary_key=True, index=True),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("external_event_id", sa.String(length=255), nullable=False),
            sa.Column("event_type", sa.String(length=128), nullable=False),
            sa.Column(
                "entitlement_id",
                sa.Integer(),
                sa.ForeignKey("coaching_entitlements.id", ondelete="SET NULL"),
                nullable=True,
                index=True,
            ),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="processed"),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("provider", "external_event_id", name="uq_billing_provider_event"),
        )

    # 6. Migrate active succeeded legacy payments into coaching_entitlements
    if "coach_athlete_payments" in existing_tables:
        op.execute(
            sa.text(
                """
                INSERT INTO coaching_entitlements (
                    link_id,
                    coach_id,
                    athlete_id,
                    provider,
                    external_checkout_id,
                    status,
                    amount_minor,
                    currency,
                    current_period_start,
                    current_period_end,
                    cancel_at_period_end,
                    created_at,
                    updated_at
                )
                SELECT
                    p.link_id,
                    p.coach_id,
                    p.athlete_id,
                    'stripe',
                    p.stripe_checkout_session_id,
                    'active',
                    p.amount_minor,
                    UPPER(p.currency),
                    p.created_at,
                    p.valid_until,
                    false,
                    p.created_at,
                    p.updated_at
                FROM coach_athlete_payments AS p
                JOIN coach_athlete_links AS l ON l.id = p.link_id
                WHERE p.status = 'succeeded'
                  AND p.valid_until IS NOT NULL
                  AND p.valid_until > NOW()
                  AND p.amount_minor > 0
                ON CONFLICT DO NOTHING
                """
            )
        )


def downgrade() -> None:
    op.drop_table("billing_provider_events")
    op.drop_index("ix_coaching_entitlements_link_status", table_name="coaching_entitlements")
    op.drop_index("uq_entitlement_provider_checkout", table_name="coaching_entitlements")
    op.drop_index("uq_entitlement_provider_sub", table_name="coaching_entitlements")
    op.drop_table("coaching_entitlements")

    op.drop_index("uq_one_live_link_per_athlete", table_name="coach_athlete_links")
    op.drop_index("ix_coach_athlete_pair", table_name="coach_athlete_links")
    op.drop_index("ix_coach_athlete_links_expires_at", table_name="coach_athlete_links")
    op.drop_column("coach_athlete_links", "expires_at")
    op.drop_column("coach_athlete_links", "accepted_at")
