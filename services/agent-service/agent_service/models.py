"""SQLAlchemy models for agent-service."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, Column, DateTime, Integer, LargeBinary, String, UniqueConstraint

from .database import Base


def _utcnow() -> datetime:
    """Return current naive UTC datetime for database column compatibility."""
    return datetime.now(UTC).replace(tzinfo=None)


class GeneratedPlan(Base):
    """Stores full plan generation output associated with a user."""

    __tablename__ = "generated_plans"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String(255), nullable=False, index=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    plan_data = Column(JSON, nullable=True)


class Avatar(Base):
    """Stores user avatar images generated or uploaded by users."""

    __tablename__ = "user_avatars"

    user_id = Column(String(255), primary_key=True, index=True)
    content_type = Column(String(64), default="image/png", nullable=False)
    image = Column(LargeBinary, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)


class AiUsageCounter(Base):
    """Tracks per-user monthly AI inference consumption by feature category."""

    __tablename__ = "ai_usage_counters"
    __table_args__ = (
        UniqueConstraint("user_id", "feature", "period_month", name="uq_ai_usage_counters_user_feature_month"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(255), nullable=False, index=True)
    feature = Column(String(64), nullable=False)  # chat | plan_generation | mass_edit | avatar_generation
    period_month = Column(String(7), nullable=False)  # YYYY-MM in UTC
    used_count = Column(Integer, nullable=False, default=0, server_default="0")
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)
