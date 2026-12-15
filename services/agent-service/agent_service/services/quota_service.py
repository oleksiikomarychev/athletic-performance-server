"""Per-user AI subscription entitlement check and atomic monthly quota consumption."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ..config import settings
from ..database import SessionLocal
from ..models import AiUsageCounter

logger = structlog.get_logger(__name__)

FEATURE_TO_LIMIT_KEY: dict[str, str] = {
    "chat": "chat_messages_per_month",
    "plan_generation": "plan_generations_per_month",
    "mass_edit": "mass_edits_per_month",
    "avatar_generation": "avatars_per_month",
}


@dataclass(frozen=True)
class AgentEntitlementSnapshot:
    user_id: str
    ai_plan: str  # free | ai_subscribe | coach_pro
    has_unlimited_ai: bool
    free_ai_limits: dict[str, int]
    paid_ai_fair_use_limits: dict[str, int]


class AiQuotaError(Exception):
    """Raised when AI quota is exceeded or subscription check fails closed."""

    def __init__(
        self,
        *,
        status_code: int,
        error_code: str,
        detail: str,
        feature: str,
        limit: int | None = None,
        used: int | None = None,
        period_month: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.error_code = error_code
        self.detail = detail
        self.feature = feature
        self.limit = limit
        self.used = used
        self.period_month = period_month

    def to_http_exception(self) -> HTTPException:
        payload: dict[str, Any] = {
            "detail": self.detail,
            "error_code": self.error_code,
            "feature": self.feature,
        }
        if self.limit is not None:
            payload["limit"] = self.limit
        if self.used is not None:
            payload["used"] = self.used
        if self.period_month is not None:
            payload["period_month"] = self.period_month
        return HTTPException(status_code=self.status_code, detail=payload)

    def to_ws_payload(self, session_id: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "error",
            "error_code": self.error_code,
            "detail": self.detail,
            "feature": self.feature,
            "session_id": session_id,
        }
        if self.limit is not None:
            payload["limit"] = self.limit
        if self.used is not None:
            payload["used"] = self.used
        if self.period_month is not None:
            payload["period_month"] = self.period_month
        return payload


_entitlement_cache: dict[str, tuple[float, AgentEntitlementSnapshot]] = {}


def clear_entitlement_cache() -> None:
    """Clear in-memory entitlement cache (primarily for tests)."""
    _entitlement_cache.clear()


async def fetch_entitlement_snapshot(
    user_id: str,
    *,
    feature: str = "chat",
    bypass_cache: bool = False,
) -> AgentEntitlementSnapshot:
    """Fetch user's AI entitlements from accounts-service (fail-closed 503 on error)."""
    ttl = max(0.0, float(settings.SUBSCRIPTION_CACHE_TTL_SECONDS))
    now_mono = time.monotonic()
    if not bypass_cache and ttl > 0:
        cached = _entitlement_cache.get(user_id)
        if cached is not None and (now_mono - cached[0]) < ttl:
            return cached[1]

    secret = (settings.INTERNAL_GATEWAY_SECRET or os.getenv("INTERNAL_GATEWAY_SECRET") or "").strip()
    if not secret:
        raise AiQuotaError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="SUBSCRIPTION_CHECK_UNAVAILABLE",
            detail="Subscription check is not configured",
            feature=feature,
        )

    base_url = settings.ACCOUNTS_SERVICE_URL.rstrip("/")
    url = f"{base_url}/internal/subscriptions/{user_id}/entitlements"
    headers = {"X-Internal-Secret": secret}

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=3.0, read=5.0, write=5.0, pool=5.0)) as client:
            resp = await client.get(url, headers=headers)
    except httpx.RequestError as exc:
        logger.warning("agent_subscription_snapshot_request_failed", user_id=user_id, error=str(exc))
        raise AiQuotaError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="SUBSCRIPTION_CHECK_UNAVAILABLE",
            detail="Unable to verify AI subscription status right now",
            feature=feature,
        ) from exc

    if resp.status_code != status.HTTP_200_OK:
        logger.warning("agent_subscription_snapshot_bad_status", user_id=user_id, status_code=resp.status_code)
        raise AiQuotaError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="SUBSCRIPTION_CHECK_UNAVAILABLE",
            detail="Unable to verify AI subscription status right now",
            feature=feature,
        )

    data = resp.json()
    snapshot = AgentEntitlementSnapshot(
        user_id=str(data.get("user_id") or user_id),
        ai_plan=str(data.get("ai_plan") or "free"),
        has_unlimited_ai=bool(data.get("has_unlimited_ai", False)),
        free_ai_limits={k: int(v) for k, v in (data.get("free_ai_limits") or {}).items()},
        paid_ai_fair_use_limits={k: int(v) for k, v in (data.get("paid_ai_fair_use_limits") or {}).items()},
    )
    if ttl > 0:
        _entitlement_cache[user_id] = (now_mono, snapshot)
    return snapshot


def _atomic_consume_counter(
    db: Session,
    *,
    user_id: str,
    feature: str,
    period_month: str,
    limit: int,
    now_naive_utc: datetime,
) -> tuple[bool, int]:
    """Atomically increment usage counter if used_count < limit. Returns (allowed, current_used)."""
    if limit <= 0:
        existing = db.execute(
            select(AiUsageCounter.used_count).where(
                AiUsageCounter.user_id == user_id,
                AiUsageCounter.feature == feature,
                AiUsageCounter.period_month == period_month,
            )
        ).scalar_one_or_none()
        return False, int(existing or 0)

    dialect_name = db.get_bind().dialect.name if db.get_bind() is not None else "sqlite"
    insert_fn = pg_insert if dialect_name == "postgresql" else sqlite_insert

    stmt = insert_fn(AiUsageCounter).values(
        user_id=user_id,
        feature=feature,
        period_month=period_month,
        used_count=1,
        updated_at=now_naive_utc,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["user_id", "feature", "period_month"],
        set_={
            "used_count": AiUsageCounter.used_count + 1,
            "updated_at": now_naive_utc,
        },
        where=AiUsageCounter.used_count < limit,
    )
    res = db.execute(stmt)
    db.commit()

    if (res.rowcount or 0) > 0:
        current = db.execute(
            select(AiUsageCounter.used_count).where(
                AiUsageCounter.user_id == user_id,
                AiUsageCounter.feature == feature,
                AiUsageCounter.period_month == period_month,
            )
        ).scalar_one_or_none()
        return True, int(current or 1)

    current = db.execute(
        select(AiUsageCounter.used_count).where(
            AiUsageCounter.user_id == user_id,
            AiUsageCounter.feature == feature,
            AiUsageCounter.period_month == period_month,
        )
    ).scalar_one_or_none()
    return False, int(current or limit)


async def check_and_consume_ai_quota(
    user_id: str,
    feature: str,
    *,
    db: Session | None = None,
    now: datetime | None = None,
) -> int:
    """Verify AI subscription entitlement and atomically consume 1 monthly unit for feature."""
    if not user_id or not user_id.strip():
        raise AiQuotaError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="UNAUTHORIZED",
            detail="Missing authenticated user",
            feature=feature,
        )

    limit_key = FEATURE_TO_LIMIT_KEY.get(feature)
    if not limit_key:
        raise ValueError(f"Unknown AI quota feature: {feature}")

    snapshot = await fetch_entitlement_snapshot(user_id.strip(), feature=feature)
    current_utc = (now.astimezone(UTC) if now and now.tzinfo else now.replace(tzinfo=UTC)) if now else datetime.now(UTC)
    period_month = current_utc.strftime("%Y-%m")
    now_naive_utc = current_utc.replace(tzinfo=None)

    is_paid = snapshot.has_unlimited_ai or snapshot.ai_plan in {"ai_subscribe", "coach_pro"}
    if is_paid:
        effective_limit = int(snapshot.paid_ai_fair_use_limits.get(limit_key, 1000))
    else:
        effective_limit = int(snapshot.free_ai_limits.get(limit_key, 0))

    owns_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        allowed, used = _atomic_consume_counter(
            session,
            user_id=user_id.strip(),
            feature=feature,
            period_month=period_month,
            limit=effective_limit,
            now_naive_utc=now_naive_utc,
        )
    finally:
        if owns_session:
            session.close()

    if not allowed:
        if is_paid:
            raise AiQuotaError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                error_code="AI_FAIR_USE_LIMIT_EXCEEDED",
                detail="Monthly AI fair-use ceiling exceeded for this feature",
                feature=feature,
                limit=effective_limit,
                used=used,
                period_month=period_month,
            )
        raise AiQuotaError(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            error_code="AI_QUOTA_EXCEEDED",
            detail="Monthly free AI quota exceeded; upgrade to AISubscribe or CoachPro",
            feature=feature,
            limit=effective_limit,
            used=used,
            period_month=period_month,
        )

    return used


async def check_and_consume_ai_quota_http(
    user_id: str,
    feature: str,
    *,
    db: Session | None = None,
) -> int:
    """HTTP router wrapper converting AiQuotaError into FastAPI HTTPException."""
    try:
        return await check_and_consume_ai_quota(user_id, feature, db=db)
    except AiQuotaError as exc:
        raise exc.to_http_exception() from exc
