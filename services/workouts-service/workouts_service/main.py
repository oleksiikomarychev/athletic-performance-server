from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from backend_common.fastapi_app import create_service_app
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .exceptions import NotFoundException
from .logging_config import configure_logging
from .redis_client import close_redis, init_redis
from .routers.analytics import router as analytics_router
from .routers.exercise_instance_router import router as instances_router
from .routers.internal_purge import router as internal_purge_router
from .routers.macro_previews import router as macro_previews_router
from .routers.sessions import router as sessions_router
from .routers.workout_generation import router as workout_generation_router
from .routers.workouts import router as workouts_router
from .supplements.routers import supplements_router

configure_logging()
logger = structlog.get_logger(__name__)


def _embedded_grpc_enabled() -> bool:
    return (os.getenv("ENABLE_GRPC_SERVER", "false") or "").strip().lower() in {"1", "true", "yes", "on"}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and shutdown lifecycle events."""
    logger.info("workouts_service_starting")
    await init_redis()

    grpc_server = None
    if _embedded_grpc_enabled():
        from .grpc_server import start_grpc_server

        grpc_server = await start_grpc_server()

    try:
        yield
    finally:
        logger.info("workouts_service_stopping")
        if grpc_server is not None:
            try:
                await grpc_server.stop(grace=5.0)
            except Exception:
                logger.warning("workouts_grpc_server_stop_failed", exc_info=True)
        await close_redis()


app = create_service_app(
    title="workouts-service",
    version="0.1.0",
    enable_cors=False,
    lifespan=lifespan,
)


@app.exception_handler(NotFoundException)
async def not_found_exception_handler(request: Request, exc: NotFoundException) -> JSONResponse:
    """Handle NotFoundException with standardized error response."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )


@app.get("/health")
async def health() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok"}


app.include_router(workouts_router, prefix="/workouts")
app.include_router(sessions_router, prefix="/workouts")
app.include_router(supplements_router, prefix="/workouts")
app.include_router(workout_generation_router, prefix="/workouts")
app.include_router(analytics_router, prefix="/workouts")
app.include_router(instances_router, prefix="/workouts")
app.include_router(internal_purge_router)

app.include_router(macro_previews_router)
