from __future__ import annotations

import hmac
import time
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..dependencies import get_db
from ..schemas import EntitlementSnapshotResponse
from ..services.subscription_service import (
    RevenueCatWebhookAdapter,
    compute_entitlement_snapshot,
    process_subscription_webhook,
    sync_subscriptions_from_revenuecat,
)

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])
internal_subscriptions_router = APIRouter(prefix="/internal/subscriptions", tags=["internal"])

_revenuecat_adapter = RevenueCatWebhookAdapter()
_SYNC_RATE_LIMIT_WINDOW_SECONDS = 60.0
_SYNC_RATE_LIMIT_MAX_CALLS = 5
_sync_rate_buckets: dict[str, list[float]] = defaultdict(list)


def _check_sync_rate_limit(user_id: str) -> None:
    now = time.monotonic()
    bucket = [ts for ts in _sync_rate_buckets[user_id] if now - ts < _SYNC_RATE_LIMIT_WINDOW_SECONDS]
    if len(bucket) >= _SYNC_RATE_LIMIT_MAX_CALLS:
        _sync_rate_buckets[user_id] = bucket
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Subscription sync rate limit exceeded. Try again shortly.",
        )
    bucket.append(now)
    _sync_rate_buckets[user_id] = bucket


def _require_internal_secret(x_internal_secret: str | None) -> None:
    expected = (settings.INTERNAL_GATEWAY_SECRET or "").strip()
    provided = (x_internal_secret or "").strip()
    if not expected or not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")


@router.get("/me", response_model=EntitlementSnapshotResponse)
async def get_my_subscriptions(
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
    db: AsyncSession = Depends(get_db),
) -> EntitlementSnapshotResponse:
    """Return current user's effective platform subscription entitlements and quotas."""
    if not x_user_id or not x_user_id.strip():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing X-User-Id")
    return await compute_entitlement_snapshot(db, x_user_id.strip())


@router.post("/sync", response_model=EntitlementSnapshotResponse)
async def sync_my_subscriptions(
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
    db: AsyncSession = Depends(get_db),
) -> EntitlementSnapshotResponse:
    """Immediately sync user's IAP entitlements from RevenueCat after purchase or restore."""
    if not x_user_id or not x_user_id.strip():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing X-User-Id")
    uid = x_user_id.strip()
    _check_sync_rate_limit(uid)
    return await sync_subscriptions_from_revenuecat(db, uid)


@router.post("/webhooks/revenuecat")
async def revenuecat_webhook(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Receive and idempotently process signed RevenueCat webhook events."""
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON object")

    event = _revenuecat_adapter.verify_and_parse_webhook(
        payload=payload,
        authorization_header=authorization,
    )
    return await process_subscription_webhook(db, event)


@internal_subscriptions_router.get("/{user_id}/entitlements", response_model=EntitlementSnapshotResponse)
async def get_internal_user_entitlements(
    user_id: str,
    x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
    db: AsyncSession = Depends(get_db),
) -> EntitlementSnapshotResponse:
    """Internal endpoint for crm-service and agent-service to read user's EntitlementSnapshot."""
    _require_internal_secret(x_internal_secret)
    return await compute_entitlement_snapshot(db, user_id)
