from __future__ import annotations

import hmac
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
import structlog
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import AppSubscriptionEvent, UserAppSubscription
from ..schemas import (
    AiLimitsResponse,
    EntitlementSnapshotResponse,
    UserAppSubscriptionResponse,
)

logger = structlog.get_logger(__name__)

VALID_PRODUCT_TIERS = ("coach_pro", "ai_subscribe")
ANONYMOUS_RC_PREFIX = "$RCAnonymousID:"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _ms_to_utc(ms: Any) -> datetime | None:
    if ms is None:
        return None
    try:
        val = int(ms)
        if val <= 0:
            return None
        return datetime.fromtimestamp(val / 1000.0, tz=UTC)
    except (TypeError, ValueError, OSError):
        return None


def _iso_to_utc(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return _as_utc(dt)
    except ValueError:
        return None


@dataclass(frozen=True)
class NormalizedSubscriptionEvent:
    """Provider-agnostic normalized IAP subscription event."""

    provider: str
    provider_event_id: str
    event_type: str
    event_timestamp_ms: int
    user_id: str | None = None
    product_tiers: tuple[str, ...] = ()
    canonical_status: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    grace_period_expires_at: datetime | None = None
    external_subscription_id: str | None = None
    transferred_from: tuple[str, ...] = ()
    transferred_to: tuple[str, ...] = ()
    is_test: bool = False
    raw_payload: dict[str, Any] = field(default_factory=dict)


class AppSubscriptionProviderAdapter(Protocol):
    """Port for app-level IAP/subscription providers (RevenueCat, Apple/Google direct, Paddle, Telegram Stars)."""

    provider_name: str

    def verify_and_parse_webhook(
        self,
        *,
        payload: dict[str, Any],
        authorization_header: str | None,
    ) -> NormalizedSubscriptionEvent: ...


class RevenueCatWebhookAdapter:
    """RevenueCat webhook adapter implementing AppSubscriptionProviderAdapter."""

    provider_name = "revenuecat"

    def _map_store_provider(self, store: str | None) -> str:
        s = (store or "").strip().upper()
        if s == "APP_STORE":
            return "revenuecat_apple"
        if s == "PLAY_STORE":
            return "revenuecat_google"
        if s == "STRIPE":
            return "revenuecat_stripe"
        return "revenuecat"

    def _map_tiers(self, event: dict[str, Any]) -> tuple[str, ...]:
        raw_ids: list[str] = []
        ent_ids = event.get("entitlement_ids")
        if isinstance(ent_ids, list):
            raw_ids.extend(str(x).strip() for x in ent_ids if x)
        ent_id = event.get("entitlement_id")
        if isinstance(ent_id, str) and ent_id.strip():
            raw_ids.append(ent_id.strip())
        product_id = str(event.get("product_id") or "").strip().lower()

        coach_key = (settings.REVENUECAT_COACH_PRO_ENTITLEMENT or "coach_pro").strip().lower()
        ai_key = (settings.REVENUECAT_AI_SUBSCRIBE_ENTITLEMENT or "ai_subscribe").strip().lower()

        tiers: list[str] = []
        lowered = {x.lower() for x in raw_ids}
        if coach_key in lowered or "coach_pro" in product_id or "coachpro" in product_id:
            tiers.append("coach_pro")
        if ai_key in lowered or "ai_subscribe" in product_id or "aisubscribe" in product_id:
            tiers.append("ai_subscribe")
        return tuple(tiers)

    def _map_status(self, event_type: str, event: dict[str, Any]) -> str | None:
        et = event_type.upper()
        if et in {"INITIAL_PURCHASE", "RENEWAL", "UNCANCELLATION", "PRODUCT_CHANGE", "NON_RENEWING_PURCHASE"}:
            return "active"
        if et == "CANCELLATION":
            reason = str(event.get("cancel_reason") or "").upper()
            if reason == "CUSTOMER_SUPPORT":
                return "revoked"
            return "canceled_at_period_end"
        if et == "BILLING_ISSUE":
            return "grace_period"
        if et in {"EXPIRATION", "SUBSCRIPTION_PAUSED"}:
            return "expired"
        if et == "REFUND":
            return "revoked"
        return None

    def verify_and_parse_webhook(
        self,
        *,
        payload: dict[str, Any],
        authorization_header: str | None,
    ) -> NormalizedSubscriptionEvent:
        expected_secret = (settings.REVENUECAT_WEBHOOK_AUTH_SECRET or "").strip()
        if not expected_secret:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="RevenueCat webhook secret is not configured",
            )

        provided = (authorization_header or "").strip()
        provided_token = provided[7:].strip() if provided.lower().startswith("bearer ") else provided
        if not provided_token or not (
            hmac.compare_digest(provided, expected_secret) or hmac.compare_digest(provided_token, expected_secret)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid RevenueCat webhook authorization",
            )

        event = payload.get("event") if isinstance(payload.get("event"), dict) else payload
        if not isinstance(event, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid webhook payload")

        event_type = str(event.get("type") or "").strip().upper()
        event_id = str(event.get("id") or "").strip()
        if not event_id or not event_type:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing event id or type")

        try:
            event_ts_ms = int(event.get("event_timestamp_ms") or 0)
        except (TypeError, ValueError):
            event_ts_ms = 0

        provider = self._map_store_provider(event.get("store"))
        if event_type == "TEST":
            return NormalizedSubscriptionEvent(
                provider=provider,
                provider_event_id=event_id,
                event_type=event_type,
                event_timestamp_ms=event_ts_ms,
                is_test=True,
                raw_payload=payload,
            )

        transferred_from = tuple(
            str(u).strip()
            for u in (event.get("transferred_from") or [])
            if isinstance(u, str) and u.strip() and not u.strip().startswith(ANONYMOUS_RC_PREFIX)
        )
        transferred_to = tuple(
            str(u).strip()
            for u in (event.get("transferred_to") or [])
            if isinstance(u, str) and u.strip() and not u.strip().startswith(ANONYMOUS_RC_PREFIX)
        )

        raw_uid = event.get("app_user_id")
        user_id = str(raw_uid).strip() if isinstance(raw_uid, str) and raw_uid.strip() else None
        if user_id and user_id.startswith(ANONYMOUS_RC_PREFIX):
            user_id = None

        ext_sub_id = event.get("original_transaction_id") or event.get("transaction_id")
        return NormalizedSubscriptionEvent(
            provider=provider,
            provider_event_id=event_id,
            event_type=event_type,
            event_timestamp_ms=event_ts_ms,
            user_id=user_id,
            product_tiers=self._map_tiers(event),
            canonical_status=self._map_status(event_type, event),
            period_start=_ms_to_utc(event.get("purchased_at_ms")),
            period_end=_ms_to_utc(event.get("expiration_at_ms")),
            grace_period_expires_at=_ms_to_utc(event.get("grace_period_expiration_at_ms")),
            external_subscription_id=str(ext_sub_id) if ext_sub_id else None,
            transferred_from=transferred_from,
            transferred_to=transferred_to,
            is_test=False,
            raw_payload=payload,
        )


def _is_subscription_currently_active(sub: UserAppSubscription, now: datetime) -> bool:
    if sub.status == "active":
        end = _as_utc(sub.current_period_end)
        return end is None or end > now
    if sub.status == "canceled_at_period_end":
        end = _as_utc(sub.current_period_end)
        return end is not None and end > now
    if sub.status == "grace_period":
        grace_end = _as_utc(sub.grace_period_expires_at) or _as_utc(sub.current_period_end)
        return grace_end is not None and grace_end > now
    return False


async def compute_entitlement_snapshot(
    db: AsyncSession,
    user_id: str,
    *,
    now: datetime | None = None,
) -> EntitlementSnapshotResponse:
    """Compute effective platform entitlements and quotas from local DB subscription cache."""
    current = _as_utc(now) or _utcnow()
    stmt = (
        select(UserAppSubscription)
        .where(UserAppSubscription.user_id == user_id)
        .order_by(UserAppSubscription.product_tier.asc())
    )
    rows = list((await db.execute(stmt)).scalars().all())

    active_tiers = {row.product_tier for row in rows if _is_subscription_currently_active(row, current)}
    has_coach_pro = "coach_pro" in active_tiers
    has_ai_sub = "ai_subscribe" in active_tiers

    coach_plan = "coach_pro" if has_coach_pro else "free"
    max_active_athletes = None if has_coach_pro else max(0, int(settings.FREE_MAX_ACTIVE_ATHLETES))

    if has_coach_pro:
        ai_plan = "coach_pro"
        has_unlimited_ai = True
    elif has_ai_sub:
        ai_plan = "ai_subscribe"
        has_unlimited_ai = True
    else:
        ai_plan = "free"
        has_unlimited_ai = False

    free_ai_limits = AiLimitsResponse(
        chat_messages_per_month=max(0, int(settings.FREE_AI_CHAT_MESSAGES_PER_MONTH)),
        plan_generations_per_month=max(0, int(settings.FREE_AI_PLAN_GENERATIONS_PER_MONTH)),
        mass_edits_per_month=max(0, int(settings.FREE_AI_MASS_EDITS_PER_MONTH)),
        avatars_per_month=max(0, int(settings.FREE_AI_AVATARS_PER_MONTH)),
    )
    paid_ai_fair_use_limits = AiLimitsResponse(
        chat_messages_per_month=max(1, int(settings.PAID_AI_FAIR_USE_CHAT_PER_MONTH)),
        plan_generations_per_month=max(1, int(settings.PAID_AI_FAIR_USE_PLANS_PER_MONTH)),
        mass_edits_per_month=max(1, int(settings.PAID_AI_FAIR_USE_MASS_EDITS_PER_MONTH)),
        avatars_per_month=max(1, int(settings.PAID_AI_FAIR_USE_AVATARS_PER_MONTH)),
    )

    sub_items = [
        UserAppSubscriptionResponse(
            product_tier=row.product_tier,
            provider=row.provider,
            status=row.status,
            is_currently_active=_is_subscription_currently_active(row, current),
            current_period_start=_as_utc(row.current_period_start),
            current_period_end=_as_utc(row.current_period_end),
            grace_period_expires_at=_as_utc(row.grace_period_expires_at),
            updated_at=_as_utc(row.updated_at),
        )
        for row in rows
    ]

    return EntitlementSnapshotResponse(
        user_id=user_id,
        coach_plan=coach_plan,
        max_active_athletes=max_active_athletes,
        ai_plan=ai_plan,
        has_unlimited_ai=has_unlimited_ai,
        free_ai_limits=free_ai_limits,
        paid_ai_fair_use_limits=paid_ai_fair_use_limits,
        subscriptions=sub_items,
    )


async def _upsert_subscription_row(
    db: AsyncSession,
    *,
    user_id: str,
    product_tier: str,
    provider: str,
    canonical_status: str,
    event_timestamp_ms: int,
    period_start: datetime | None,
    period_end: datetime | None,
    grace_period_expires_at: datetime | None,
    external_subscription_id: str | None,
    now: datetime,
) -> bool:
    """Upsert UserAppSubscription respecting event_timestamp_ms ordering. Returns False if stale."""
    stmt = select(UserAppSubscription).where(
        UserAppSubscription.user_id == user_id,
        UserAppSubscription.product_tier == product_tier,
    )
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing is not None:
        if event_timestamp_ms > 0 and (existing.last_event_timestamp_ms or 0) > event_timestamp_ms:
            return False
        existing.provider = provider
        existing.status = canonical_status
        if period_start is not None:
            existing.current_period_start = period_start
        if period_end is not None:
            existing.current_period_end = period_end
        existing.grace_period_expires_at = grace_period_expires_at
        if external_subscription_id is not None:
            existing.external_subscription_id = external_subscription_id
        existing.external_app_user_id = user_id
        existing.last_event_timestamp_ms = max(existing.last_event_timestamp_ms or 0, event_timestamp_ms)
        existing.updated_at = now
        return True

    row = UserAppSubscription(
        user_id=user_id,
        product_tier=product_tier,
        provider=provider,
        external_subscription_id=external_subscription_id,
        external_app_user_id=user_id,
        status=canonical_status,
        current_period_start=period_start,
        current_period_end=period_end,
        grace_period_expires_at=grace_period_expires_at,
        last_event_timestamp_ms=event_timestamp_ms,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    return True


async def process_subscription_webhook(
    db: AsyncSession,
    event: NormalizedSubscriptionEvent,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Idempotently process a normalized IAP subscription webhook event."""
    current = _as_utc(now) or _utcnow()

    dup_stmt = select(AppSubscriptionEvent).where(
        AppSubscriptionEvent.provider == event.provider,
        AppSubscriptionEvent.provider_event_id == event.provider_event_id,
    )
    if (await db.execute(dup_stmt)).scalar_one_or_none() is not None:
        return {"status": "duplicate", "outcome": "duplicate"}

    outcome = "processed"
    audit_user_id = event.user_id

    if event.is_test:
        outcome = "ignored_unmapped"
    elif event.event_type == "TRANSFER":
        any_applied = False
        for from_uid in event.transferred_from:
            from_rows = list(
                (await db.execute(select(UserAppSubscription).where(UserAppSubscription.user_id == from_uid)))
                .scalars()
                .all()
            )
            for row in from_rows:
                if event.event_timestamp_ms > 0 and (row.last_event_timestamp_ms or 0) > event.event_timestamp_ms:
                    continue
                row.status = "revoked"
                row.last_event_timestamp_ms = max(row.last_event_timestamp_ms or 0, event.event_timestamp_ms)
                row.updated_at = current
                any_applied = True
        for to_uid in event.transferred_to:
            audit_user_id = audit_user_id or to_uid
            for tier in event.product_tiers:
                applied = await _upsert_subscription_row(
                    db,
                    user_id=to_uid,
                    product_tier=tier,
                    provider=event.provider,
                    canonical_status="active",
                    event_timestamp_ms=event.event_timestamp_ms,
                    period_start=event.period_start or current,
                    period_end=event.period_end,
                    grace_period_expires_at=event.grace_period_expires_at,
                    external_subscription_id=event.external_subscription_id,
                    now=current,
                )
                if applied:
                    any_applied = True
        outcome = "processed" if any_applied else "ignored_unmapped"
    elif not event.user_id or not event.product_tiers or event.canonical_status is None:
        outcome = "ignored_unmapped"
    else:
        any_applied = False
        for tier in event.product_tiers:
            applied = await _upsert_subscription_row(
                db,
                user_id=event.user_id,
                product_tier=tier,
                provider=event.provider,
                canonical_status=event.canonical_status,
                event_timestamp_ms=event.event_timestamp_ms,
                period_start=event.period_start,
                period_end=event.period_end,
                grace_period_expires_at=event.grace_period_expires_at,
                external_subscription_id=event.external_subscription_id,
                now=current,
            )
            if applied:
                any_applied = True
        outcome = "processed" if any_applied else "ignored_stale"

    log_entry = AppSubscriptionEvent(
        provider=event.provider,
        provider_event_id=event.provider_event_id,
        user_id=audit_user_id,
        event_type=event.event_type,
        event_timestamp_ms=event.event_timestamp_ms,
        outcome=outcome,
        payload_json=event.raw_payload,
        processed_at=current,
    )
    db.add(log_entry)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return {"status": "duplicate", "outcome": "duplicate"}

    logger.info(
        "app_subscription_webhook_processed",
        provider=event.provider,
        provider_event_id=event.provider_event_id,
        event_type=event.event_type,
        user_id=audit_user_id,
        outcome=outcome,
    )
    return {"status": "ok", "outcome": outcome}


async def sync_subscriptions_from_revenuecat(
    db: AsyncSession,
    user_id: str,
    *,
    now: datetime | None = None,
) -> EntitlementSnapshotResponse:
    """Fetch fresh subscriber entitlements directly from RevenueCat REST API and update local DB cache."""
    api_key = (settings.REVENUECAT_SECRET_API_KEY or "").strip()
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RevenueCat API key is not configured",
        )

    current = _as_utc(now) or _utcnow()
    base_url = (settings.REVENUECAT_API_BASE_URL or "https://api.revenuecat.com/v1").rstrip("/")
    url = f"{base_url}/subscribers/{user_id}"
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=headers)
    except httpx.RequestError as exc:
        logger.warning("revenuecat_sync_request_failed", user_id=user_id, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="RevenueCat API unavailable",
        ) from exc

    if resp.status_code == status.HTTP_404_NOT_FOUND:
        return await compute_entitlement_snapshot(db, user_id, now=current)
    if resp.status_code != status.HTTP_200_OK:
        logger.warning("revenuecat_sync_bad_status", user_id=user_id, status_code=resp.status_code)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to synchronize subscription from RevenueCat",
        )

    body = resp.json() if resp.content else {}
    subscriber = body.get("subscriber") if isinstance(body, dict) else None
    entitlements = subscriber.get("entitlements") if isinstance(subscriber, dict) else {}
    subscriptions = subscriber.get("subscriptions") if isinstance(subscriber, dict) else {}
    if not isinstance(entitlements, dict):
        entitlements = {}
    if not isinstance(subscriptions, dict):
        subscriptions = {}

    tier_map = {
        (settings.REVENUECAT_COACH_PRO_ENTITLEMENT or "coach_pro").strip(): "coach_pro",
        (settings.REVENUECAT_AI_SUBSCRIBE_ENTITLEMENT or "ai_subscribe").strip(): "ai_subscribe",
    }
    now_ms = int(current.timestamp() * 1000)

    for rc_ent_id, tier in tier_map.items():
        ent_data = entitlements.get(rc_ent_id)
        if not isinstance(ent_data, dict):
            continue
        product_id = str(ent_data.get("product_identifier") or "").strip()
        sub_meta = subscriptions.get(product_id) if isinstance(subscriptions.get(product_id), dict) else {}

        period_start = _iso_to_utc(ent_data.get("purchase_date"))
        period_end = _iso_to_utc(ent_data.get("expires_date"))
        grace_end = _iso_to_utc(ent_data.get("grace_period_expires_date"))
        unsubscribed_at = _iso_to_utc(sub_meta.get("unsubscribe_detected_at"))
        billing_issues_at = _iso_to_utc(sub_meta.get("billing_issues_detected_at"))
        store = str(sub_meta.get("store") or "").upper()
        provider = (
            "revenuecat_apple"
            if store == "APP_STORE"
            else "revenuecat_google"
            if store == "PLAY_STORE"
            else "revenuecat"
        )

        if grace_end is not None and grace_end > current:
            canonical_status = "grace_period"
        elif period_end is not None and period_end <= current:
            canonical_status = "expired"
        elif billing_issues_at is not None and (period_end is None or period_end > current):
            canonical_status = "grace_period"
        elif unsubscribed_at is not None:
            canonical_status = "canceled_at_period_end"
        else:
            canonical_status = "active"

        await _upsert_subscription_row(
            db,
            user_id=user_id,
            product_tier=tier,
            provider=provider,
            canonical_status=canonical_status,
            event_timestamp_ms=now_ms,
            period_start=period_start,
            period_end=period_end,
            grace_period_expires_at=grace_end,
            external_subscription_id=product_id or None,
            now=current,
        )

    await db.commit()
    return await compute_entitlement_snapshot(db, user_id, now=current)


async def purge_user_subscriptions(
    db: AsyncSession,
    user_id: str,
    *,
    now: datetime | None = None,
) -> int:
    """Revoke and anonymize local UserAppSubscription records during GDPR purge."""
    current = _as_utc(now) or _utcnow()
    rows = list(
        (await db.execute(select(UserAppSubscription).where(UserAppSubscription.user_id == user_id))).scalars().all()
    )
    for row in rows:
        row.status = "revoked"
        row.external_subscription_id = None
        row.external_app_user_id = None
        row.updated_at = current
    return len(rows)
