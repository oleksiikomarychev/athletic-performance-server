from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)

from ..database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class CoachingEntitlement(Base):
    """Payment-provider-agnostic monthly coaching subscription entitlement."""

    __tablename__ = "coaching_entitlements"

    id = Column(Integer, primary_key=True, index=True)
    link_id = Column(
        Integer,
        ForeignKey("coach_athlete_links.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    coach_id = Column(String(255), nullable=False, index=True)
    athlete_id = Column(String(255), nullable=False, index=True)

    provider = Column(String(32), nullable=False, index=True)
    external_subscription_id = Column(String(255), nullable=True, index=True)
    external_checkout_id = Column(String(255), nullable=True, index=True)

    status = Column(String(32), nullable=False, default="pending", index=True)
    amount_minor = Column(Integer, nullable=False)
    currency = Column(String(3), nullable=False, default="USD")

    current_period_start = Column(DateTime(timezone=True), nullable=True)
    current_period_end = Column(DateTime(timezone=True), nullable=True, index=True)
    grace_until = Column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end = Column(Boolean, nullable=False, default=False)
    last_provider_event_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        CheckConstraint(
            "(provider = 'off_platform' AND amount_minor >= 0) OR amount_minor > 0",
            name="ck_coaching_entitlements_amount_positive",
        ),
        CheckConstraint(
            "status IN ('pending', 'active', 'grace_period', 'canceled_at_period_end', 'expired', 'revoked')",
            name="ck_coaching_entitlements_status",
        ),
        Index(
            "uq_entitlement_provider_sub",
            "provider",
            "external_subscription_id",
            unique=True,
            postgresql_where=text("external_subscription_id IS NOT NULL"),
        ),
        Index(
            "uq_entitlement_provider_checkout",
            "provider",
            "external_checkout_id",
            unique=True,
            postgresql_where=text("external_checkout_id IS NOT NULL"),
        ),
        Index("ix_coaching_entitlements_link_status", "link_id", "status"),
    )


class BillingProviderEvent(Base):
    """Deduplication and audit log for billing provider events."""

    __tablename__ = "billing_provider_events"

    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String(32), nullable=False)
    external_event_id = Column(String(255), nullable=False)
    event_type = Column(String(128), nullable=False)
    entitlement_id = Column(
        Integer,
        ForeignKey("coaching_entitlements.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status = Column(String(32), nullable=False, default="processed")
    occurred_at = Column(DateTime(timezone=True), nullable=True)
    processed_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (UniqueConstraint("provider", "external_event_id", name="uq_billing_provider_event"),)
