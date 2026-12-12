from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from ..database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class CoachReview(Base):
    __tablename__ = "coach_reviews"

    id = Column(Integer, primary_key=True, index=True)
    link_id = Column(Integer, ForeignKey("coach_athlete_links.id", ondelete="CASCADE"), nullable=False, index=True)
    reviewer_id = Column(String(255), nullable=False, index=True)
    coach_id = Column(String(255), nullable=False, index=True)
    rating = Column(Integer, nullable=False)
    comment = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("coach_id", "reviewer_id", name="uq_coach_reviewer"),
        Index("ix_coach_reviews_coach_created", "coach_id", "created_at"),
        Index("ix_coach_reviews_link_reviewer", "link_id", "reviewer_id"),
    )


class CoachRatingSyncState(Base):
    """Durable projection sync state for coach rating aggregates pushed to accounts-service."""

    __tablename__ = "coach_rating_sync_state"

    coach_id = Column(String(255), primary_key=True)
    average_rating = Column(Float, nullable=True)
    review_count = Column(Integer, nullable=False, default=0)
    pending_sync = Column(Boolean, nullable=False, default=True, index=True)
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)
    synced_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)
