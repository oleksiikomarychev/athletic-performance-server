import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from backend_common.fastapi_app import create_service_app

from .logging_config import configure_logging
from .routers.avatars import router as avatars_router
from .routers.internal_purge import router as internal_purge_router
from .routers.profile import internal_profile_router
from .routers.profile import router as profile_router
from .routers.subscriptions import internal_subscriptions_router
from .routers.subscriptions import router as subscriptions_router
from .routers.users import router as users_router

configure_logging()
logger = structlog.get_logger(__name__)


def _embedded_grpc_enabled() -> bool:
    return (os.getenv("ENABLE_GRPC_SERVER", "false") or "").strip().lower() in {"1", "true", "yes", "on"}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and shutdown lifecycle events."""
    grpc_server = None
    if _embedded_grpc_enabled():
        from .grpc_server import start_grpc_server

        grpc_server = await start_grpc_server()

    try:
        yield
    finally:
        if grpc_server is not None:
            try:
                await grpc_server.stop(grace=5.0)
            except Exception:
                logger.warning("accounts_grpc_server_stop_failed", exc_info=True)


app = create_service_app(
    title="accounts-service",
    version="0.1.0",
    description="User profiles and settings management",
    lifespan=lifespan,
    cors_allow_origins=["*"],
    cors_allow_credentials=True,
    cors_allow_methods=["*"],
    cors_allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(profile_router)
app.include_router(internal_profile_router)
app.include_router(avatars_router)
app.include_router(users_router)
app.include_router(subscriptions_router)
app.include_router(internal_subscriptions_router)
app.include_router(internal_purge_router)
