from __future__ import annotations

import os
from collections.abc import AsyncGenerator

import structlog
from backend_common.database import (
    create_async_engine_and_session,
    ensure_async_driver_url,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import declarative_base

from .config import settings

logger = structlog.get_logger(__name__)

Base = declarative_base()


def resolve_database_url(raw_url: str | None) -> str:
    """Validate and normalize PostgreSQL database URL; reject missing or SQLite URLs."""
    candidate = (raw_url or "").strip()
    if not candidate:
        raise RuntimeError(
            "CRM_DATABASE_URL (or DATABASE_URL) must be configured with a PostgreSQL URL; "
            "SQLite fallback is not allowed."
        )
    normalized = ensure_async_driver_url(candidate)
    scheme = normalized.split("://", 1)[0].lower() if "://" in normalized else ""
    if not scheme.startswith("postgresql"):
        raise RuntimeError(f"Unsupported CRM database scheme '{scheme or candidate}'; PostgreSQL is required.")
    if (os.getenv("DOCKER_CONTAINER") or os.path.exists("/.dockerenv")) and "localhost" in normalized:
        normalized = normalized.replace("localhost", "host.docker.internal")
    return normalized


DATABASE_URL = resolve_database_url(settings.CRM_DATABASE_URL or os.getenv("DATABASE_URL"))
logger.info("CRM DB configured", scheme=DATABASE_URL.split("://", 1)[0])

engine, AsyncSessionLocal = create_async_engine_and_session(DATABASE_URL, expire_on_commit=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async database session."""
    async with AsyncSessionLocal() as session:
        yield session
