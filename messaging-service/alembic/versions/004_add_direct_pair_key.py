"""Add direct_pair_key for idempotent direct channels

Revision ID: 004_add_direct_pair_key
Revises: 003_create_outbox_events
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "004_add_direct_pair_key"
down_revision: str | None = "003_create_outbox_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("channels")}
    if "direct_pair_key" not in cols:
        op.add_column("channels", sa.Column("direct_pair_key", sa.String(length=128), nullable=True))

    # Backfill direct_pair_key on the most recent direct channel per 2-user pair
    op.execute(
        sa.text(
            """
            WITH direct_pairs AS (
                SELECT
                    c.id AS channel_id,
                    MIN(cm.user_id::text) || ':' || MAX(cm.user_id::text) AS pair_key,
                    c.updated_at,
                    c.created_at
                FROM channels AS c
                JOIN channel_members AS cm ON cm.channel_id = c.id
                WHERE c.type = 'direct' AND cm.left_at IS NULL
                GROUP BY c.id, c.updated_at, c.created_at
                HAVING COUNT(DISTINCT cm.user_id) = 2
            ),
            ranked AS (
                SELECT
                    channel_id,
                    pair_key,
                    ROW_NUMBER() OVER (
                        PARTITION BY pair_key
                        ORDER BY updated_at DESC, created_at DESC, channel_id DESC
                    ) AS rn
                FROM direct_pairs
            )
            UPDATE channels AS c
            SET direct_pair_key = r.pair_key
            FROM ranked AS r
            WHERE c.id = r.channel_id AND r.rn = 1
            """
        )
    )

    existing_indexes = {idx["name"] for idx in inspector.get_indexes("channels")}
    if "uq_channels_direct_pair_key" not in existing_indexes:
        op.create_index(
            "uq_channels_direct_pair_key",
            "channels",
            ["direct_pair_key"],
            unique=True,
            postgresql_where=sa.text("type = 'direct' AND direct_pair_key IS NOT NULL"),
        )


def downgrade() -> None:
    op.drop_index("uq_channels_direct_pair_key", table_name="channels")
    op.drop_column("channels", "direct_pair_key")
