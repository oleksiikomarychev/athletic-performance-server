from __future__ import annotations

import os
import time
from dataclasses import dataclass

import httpx
import structlog
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models.relationships import CoachAthleteLink

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class SubscriptionEntitlementSnapshot:
    user_id: str
    coach_plan: str
    max_active_athletes: int | None
    ai_plan: str
    has_unlimited_ai: bool


_cache: dict[str, tuple[float, SubscriptionEntitlementSnapshot]] = {}


def clear_subscription_cache() -> None:
    """Clear in-memory subscription entitlement cache (primarily for tests)."""
    _cache.clear()


async def get_user_entitlement_snapshot(
    user_id: str,
    *,
    bypass_cache: bool = False,
) -> SubscriptionEntitlementSnapshot:
    """Fetch user's EntitlementSnapshot from accounts-service (fail-closed 503 on error)."""
    ttl = max(0.0, float(settings.SUBSCRIPTION_CACHE_TTL_SECONDS))
    now_mono = time.monotonic()
    if not bypass_cache and ttl > 0:
        cached = _cache.get(user_id)
        if cached is not None and (now_mono - cached[0]) < ttl:
            return cached[1]

    secret = (settings.INTERNAL_GATEWAY_SECRET or os.getenv("INTERNAL_GATEWAY_SECRET") or "").strip()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Internal subscription verification secret is not configured",
        )

    base_url = settings.accounts_service_url.rstrip("/")
    url = f"{base_url}/internal/subscriptions/{user_id}/entitlements"
    headers = {"X-Internal-Secret": secret}
    timeout = httpx.Timeout(connect=3.0, read=5.0, write=5.0, pool=5.0)

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url, headers=headers)
    except httpx.RequestError as exc:
        logger.warning("crm_subscription_snapshot_request_failed", user_id=user_id, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Subscription entitlement service unavailable",
        ) from exc

    if resp.status_code != status.HTTP_200_OK:
        logger.warning(
            "crm_subscription_snapshot_bad_status",
            user_id=user_id,
            status_code=resp.status_code,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Subscription entitlement service unavailable",
        )

    data = resp.json()
    raw_max = data.get("max_active_athletes")
    snapshot = SubscriptionEntitlementSnapshot(
        user_id=str(data.get("user_id") or user_id),
        coach_plan=str(data.get("coach_plan") or "free"),
        max_active_athletes=int(raw_max) if raw_max is not None else None,
        ai_plan=str(data.get("ai_plan") or "free"),
        has_unlimited_ai=bool(data.get("has_unlimited_ai", False)),
    )
    if ttl > 0:
        _cache[user_id] = (now_mono, snapshot)
    return snapshot


async def get_unfrozen_active_link_ids(
    db: AsyncSession,
    coach_id: str,
    *,
    max_active_athletes: int | None,
) -> set[int] | None:
    """Return active link IDs allowed for CRM access, or None when coach has unlimited slots."""
    if max_active_athletes is None:
        return None
    limit = max(0, int(max_active_athletes))
    if limit == 0:
        return set()
    stmt = (
        select(CoachAthleteLink.id)
        .where(
            CoachAthleteLink.coach_id == coach_id,
            CoachAthleteLink.status == "active",
        )
        .order_by(
            func.coalesce(CoachAthleteLink.activated_at, CoachAthleteLink.created_at).asc(),
            CoachAthleteLink.id.asc(),
        )
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return {int(row_id) for row_id in rows}
