from __future__ import annotations

import os
from datetime import datetime

import structlog
from sqlalchemy import JSON, DateTime, Engine, Float, Integer, String, Text, create_engine, func
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from ..config import settings
from .schemas import UnitType

logger = structlog.get_logger(__name__)

_UNSET = object()


class SupplementsBase(DeclarativeBase):
    pass


class TimestampMixin:
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    name: Mapped[str] = mapped_column(String(100))


class FoodModel(TimestampMixin, SupplementsBase):
    __tablename__ = "food"

    dosage: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(SQLEnum(UnitType))
    calories: Mapped[float] = mapped_column(Float, default=0)
    proteins: Mapped[float] = mapped_column(Float, default=0)
    fats: Mapped[float] = mapped_column(Float, default=0)
    carbs: Mapped[float] = mapped_column(Float, default=0)
    weight_g: Mapped[float] = mapped_column(Float)


class SupplementModel(TimestampMixin, SupplementsBase):
    __tablename__ = "supplements"

    dosage: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(SQLEnum(UnitType))


class MedicationModel(TimestampMixin, SupplementsBase):
    __tablename__ = "medications"

    dosage: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(SQLEnum(UnitType))
    half_life_hours: Mapped[float | None] = mapped_column(Float)
    concentration: Mapped[float | None] = mapped_column(Float)

    def __repr__(self) -> str:
        return f"<Medication(name={self.name!r}, dosage={self.dosage}{self.unit.value})>"


class SessionDataModel(SupplementsBase):
    __tablename__ = "session_data"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    session_id: Mapped[str] = mapped_column(String(100))
    entries: Mapped[list[dict]] = mapped_column(JSON)
    workout_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applied_plan_workout_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    date: Mapped[datetime] = mapped_column(DateTime)


class NutritionTargetModel(SupplementsBase):
    __tablename__ = "nutrition_targets"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    daily_calories: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    daily_proteins_g: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    daily_fats_g: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    daily_carbs_g: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    source_plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=func.now(),
        server_default=func.now(),
        onupdate=func.now(),
    )


engine: Engine | None = None
SessionLocal: sessionmaker[Session] | None = None
_db_unavailable_reason: str | None = None


def _resolve_supplements_postgres_url(url: str | None | object = _UNSET) -> tuple[str | None, str | None]:
    """Resolve and validate a PostgreSQL URL for supplements storage without SQLite fallback."""
    if url is _UNSET:
        raw_url = (
            os.getenv("SUPPLEMENTS_DATABASE_URL")
            or settings.SUPPLEMENTS_DATABASE_URL
            or os.getenv("WORKOUTS_DATABASE_URL")
            or settings.WORKOUTS_DATABASE_URL
            or os.getenv("DATABASE_URL")
        )
    else:
        raw_url = url if isinstance(url, str) else None

    if not raw_url or not raw_url.strip():
        return None, "Supplements PostgreSQL database URL is not configured"

    normalized = raw_url.strip()
    lower = normalized.lower()

    if lower.startswith("sqlite"):
        return None, "SQLite is not permitted for supplements storage; PostgreSQL is required"

    if lower.startswith("postgresql+asyncpg://"):
        normalized = "postgresql://" + normalized[len("postgresql+asyncpg://") :]
    elif lower.startswith("postgres+asyncpg://"):
        normalized = "postgresql://" + normalized[len("postgres+asyncpg://") :]
    elif lower.startswith("postgres://"):
        normalized = "postgresql://" + normalized[len("postgres://") :]
    elif not lower.startswith(("postgresql://", "postgresql+")):
        return None, "Supplements database URL must use a PostgreSQL scheme"

    if "host.docker.internal" in normalized and not (os.getenv("DOCKER_CONTAINER") or os.path.exists("/.dockerenv")):
        normalized = normalized.replace("host.docker.internal", "localhost")

    return normalized, None


def init_supplements_db(url: str | None | object = _UNSET) -> sessionmaker[Session] | None:
    """Initialize PostgreSQL engine for supplements without falling back to SQLite."""
    global engine, SessionLocal, _db_unavailable_reason

    if engine is not None:
        try:
            engine.dispose()
        except Exception:
            pass

    engine = None
    SessionLocal = None
    _db_unavailable_reason = None

    resolved_url, error_reason = _resolve_supplements_postgres_url(url)
    if resolved_url is None:
        _db_unavailable_reason = error_reason
        logger.warning("supplements_db_not_configured", reason=_db_unavailable_reason)
        return None

    candidate_engine: Engine | None = None
    try:
        candidate_engine = create_engine(resolved_url, echo=False, pool_pre_ping=True)
        SupplementsBase.metadata.create_all(candidate_engine)
    except Exception as exc:
        if candidate_engine is not None:
            try:
                candidate_engine.dispose()
            except Exception:
                pass
        _db_unavailable_reason = f"Supplements PostgreSQL connection failed: {exc}"
        logger.warning("supplements_db_connection_failed", reason=_db_unavailable_reason)
        return None

    engine = candidate_engine
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    _db_unavailable_reason = None
    return SessionLocal


def get_supplements_session_factory() -> sessionmaker[Session] | None:
    return SessionLocal


def get_db_unavailable_reason() -> str | None:
    return _db_unavailable_reason


init_supplements_db()
