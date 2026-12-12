from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from backend_common.fastapi_app import create_service_app
from fastapi import FastAPI
from sentry_sdk import set_tag

from .config import settings
from .database import AsyncSessionLocal
from .logging_config import configure_logging
from .routers.analytics import router as analytics_router
from .routers.billing import router as billing_router
from .routers.coach_planning import router as coach_router
from .routers.internal_purge import router as internal_purge_router
from .routers.relationships import router as relationships_router
from .routers.reviews import internal_reviews_router
from .routers.reviews import router as reviews_router
from .services.relationships_service import expire_stale_links
from .services.reviews_service import sync_pending_coach_ratings

configure_logging()
set_tag("service", "crm-service")
logger = structlog.get_logger(__name__)


async def _background_reconcile_loop(interval_seconds: int) -> None:
    """Periodically reconcile pending rating syncs and expired links/entitlements."""
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            async with AsyncSessionLocal() as session:
                await expire_stale_links(session)
                result = await sync_pending_coach_ratings(session)
                if result["synced"] or result["failed"]:
                    logger.info("crm_background_rating_sync", **result)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("crm_background_reconcile_failed", error=str(exc))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    task: asyncio.Task[None] | None = None
    interval = int(settings.RATING_SYNC_INTERVAL_SECONDS)
    if interval > 0:
        task = asyncio.create_task(_background_reconcile_loop(interval))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = create_service_app(
    title="crm-service",
    version="0.1.0",
    description="CRM service for coach-athlete relationships and organizations",
    lifespan=lifespan,
    cors_allow_origins=["*"],
    cors_allow_credentials=True,
    cors_allow_methods=["*"],
    cors_allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(relationships_router)
app.include_router(analytics_router)
app.include_router(coach_router)
app.include_router(billing_router)
app.include_router(reviews_router)
app.include_router(internal_reviews_router)
app.include_router(internal_purge_router)
