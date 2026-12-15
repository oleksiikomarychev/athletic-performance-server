from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import stripe
import structlog
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models.entitlements import CoachingEntitlement
from ..models.relationships import CoachAthleteLink
from ..schemas.relationships import CoachAthleteStatus
from .entitlement_service import (
    BillingDomainEvent,
    BillingDomainEventType,
    BillingProviderAdapter,
    CheckoutSessionResult,
)
from .relationships_service import _utcnow, expire_stale_links

logger = structlog.get_logger(__name__)

_STRIPE_SECRET_KEY = (settings.STRIPE_SECRET_KEY or os.getenv("STRIPE_SECRET_KEY") or "").strip()
_STRIPE_PLATFORM_FEE_PERCENT = float(settings.STRIPE_PLATFORM_FEE_PERCENT)
_STRIPE_CHECKOUT_SUCCESS_URL = (
    settings.STRIPE_CHECKOUT_SUCCESS_URL or os.getenv("STRIPE_CHECKOUT_SUCCESS_URL") or ""
).strip()
_STRIPE_CHECKOUT_CANCEL_URL = (
    settings.STRIPE_CHECKOUT_CANCEL_URL or os.getenv("STRIPE_CHECKOUT_CANCEL_URL") or ""
).strip()
_STRIPE_WEBHOOK_SECRET = (settings.STRIPE_WEBHOOK_SECRET or os.getenv("STRIPE_WEBHOOK_SECRET") or "").strip()

if _STRIPE_SECRET_KEY:
    stripe.api_key = _STRIPE_SECRET_KEY


def _ts_to_dt(ts: int | float | None) -> datetime | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=UTC)
    except (TypeError, ValueError, OSError):
        return None


def _safe_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


class StripeBillingAdapter:
    """Stripe implementation of the payment-agnostic BillingProviderAdapter port."""

    provider_name = "stripe"

    def __init__(
        self,
        *,
        secret_key: str | None = None,
        webhook_secret: str | None = None,
        success_url: str | None = None,
        cancel_url: str | None = None,
        platform_fee_percent: float | None = None,
    ) -> None:
        self.secret_key = (secret_key if secret_key is not None else _STRIPE_SECRET_KEY).strip()
        self.webhook_secret = (webhook_secret if webhook_secret is not None else _STRIPE_WEBHOOK_SECRET).strip()
        self.success_url = (success_url if success_url is not None else _STRIPE_CHECKOUT_SUCCESS_URL).strip()
        self.cancel_url = (cancel_url if cancel_url is not None else _STRIPE_CHECKOUT_CANCEL_URL).strip()
        self.platform_fee_percent = (
            platform_fee_percent if platform_fee_percent is not None else _STRIPE_PLATFORM_FEE_PERCENT
        )

    def create_checkout(
        self,
        *,
        link: CoachAthleteLink,
        amount_minor: int,
        currency: str,
        coach_profile: dict,
    ) -> CheckoutSessionResult:
        if not self.secret_key or not self.success_url or not self.cancel_url:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Payment provider is not configured",
            )

        coaching = coach_profile.get("coaching") or {}
        connect_account_id = coaching.get("stripe_connect_account_id")
        if not connect_account_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Coach payout account is not configured",
            )

        stripe.api_key = self.secret_key
        stripe_currency = currency.lower()
        fee_percent = max(0.0, min(100.0, float(self.platform_fee_percent)))
        metadata = {
            "coach_id": str(link.coach_id),
            "athlete_id": str(link.athlete_id),
            "link_id": str(link.id),
        }

        try:
            session = stripe.checkout.Session.create(
                mode="subscription",
                payment_method_types=["card"],
                line_items=[
                    {
                        "price_data": {
                            "currency": stripe_currency,
                            "unit_amount": amount_minor,
                            "recurring": {"interval": "month"},
                            "product_data": {
                                "name": "Coaching subscription",
                                "description": "Monthly coaching subscription",
                            },
                        },
                        "quantity": 1,
                    }
                ],
                success_url=self.success_url,
                cancel_url=self.cancel_url,
                subscription_data={
                    "application_fee_percent": fee_percent,
                    "transfer_data": {"destination": connect_account_id},
                    "metadata": metadata,
                },
                metadata=metadata,
            )
        except Exception as exc:
            logger.error("billing_create_checkout_session_failed", error=str(exc))
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to create checkout session",
            ) from exc

        url = getattr(session, "url", None) or (session.get("url") if isinstance(session, dict) else None)
        session_id = getattr(session, "id", None) or (session.get("id") if isinstance(session, dict) else None)
        if not url or not session_id:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Payment provider did not return checkout session",
            )

        return CheckoutSessionResult(
            checkout_url=str(url),
            session_id=str(session_id),
            provider=self.provider_name,
            currency=currency.upper(),
            amount_minor=int(amount_minor),
        )

    def parse_webhook(self, *, payload: bytes, signature: str | None) -> BillingDomainEvent | None:
        if not self.webhook_secret:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Stripe webhook secret not configured",
            )
        if signature is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Stripe-Signature header")

        try:
            event = stripe.Webhook.construct_event(
                payload=payload,
                sig_header=signature,
                secret=self.webhook_secret,
            )
        except stripe.error.SignatureVerificationError as exc:  # type: ignore[attr-defined]
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid signature") from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid payload") from exc

        return self.translate_event(event)

    def cancel_subscription(self, *, external_subscription_id: str) -> None:
        """Cancel a recurring Stripe subscription immediately without issuing a refund."""
        if not self.secret_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Payment provider is not configured",
            )

        stripe.api_key = self.secret_key
        try:
            stripe.Subscription.cancel(external_subscription_id)
        except stripe.InvalidRequestError as exc:  # type: ignore[attr-defined]
            msg = str(exc).lower()
            code = getattr(exc, "code", None)
            if code == "resource_missing" or "no such subscription" in msg or "already canceled" in msg:
                logger.warning(
                    "billing_cancel_subscription_already_canceled",
                    subscription_id=external_subscription_id,
                    error=str(exc),
                )
                return
            logger.error(
                "billing_cancel_subscription_invalid_request",
                subscription_id=external_subscription_id,
                error=str(exc),
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to cancel subscription with payment provider",
            ) from exc
        except Exception as exc:
            logger.error(
                "billing_cancel_subscription_failed",
                subscription_id=external_subscription_id,
                error=str(exc),
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to cancel subscription with payment provider",
            ) from exc

    def translate_event(self, event: dict) -> BillingDomainEvent | None:
        """Translate a verified Stripe event dict into a provider-agnostic BillingDomainEvent."""
        event_id = str(event.get("id") or "")
        event_type = str(event.get("type") or "")
        occurred_at = _ts_to_dt(event.get("created")) or _utcnow()
        obj = (event.get("data") or {}).get("object") or {}
        metadata = obj.get("metadata") or {}

        if not event_id:
            return None

        if event_type == "checkout.session.completed":
            return BillingDomainEvent(
                provider=self.provider_name,
                external_event_id=event_id,
                event_type=BillingDomainEventType.payment_succeeded,
                occurred_at=occurred_at,
                link_id=_safe_int(metadata.get("link_id")),
                coach_id=metadata.get("coach_id"),
                athlete_id=metadata.get("athlete_id"),
                external_subscription_id=obj.get("subscription"),
                external_checkout_id=obj.get("id"),
                amount_minor=_safe_int(obj.get("amount_total")),
                currency=(obj.get("currency") or "USD").upper(),
            )

        if event_type == "invoice.paid":
            sub_details_meta = ((obj.get("subscription_details") or {}).get("metadata")) or {}
            merged_meta = {**sub_details_meta, **metadata}
            lines = ((obj.get("lines") or {}).get("data")) or []
            period = (lines[0].get("period") if lines and isinstance(lines[0], dict) else None) or {}
            billing_reason = obj.get("billing_reason")
            domain_type = (
                BillingDomainEventType.payment_succeeded
                if billing_reason == "subscription_create"
                else BillingDomainEventType.subscription_renewed
            )
            return BillingDomainEvent(
                provider=self.provider_name,
                external_event_id=event_id,
                event_type=domain_type,
                occurred_at=occurred_at,
                link_id=_safe_int(merged_meta.get("link_id")),
                coach_id=merged_meta.get("coach_id"),
                athlete_id=merged_meta.get("athlete_id"),
                external_subscription_id=obj.get("subscription"),
                amount_minor=_safe_int(obj.get("amount_paid")),
                currency=(obj.get("currency") or "USD").upper(),
                period_start=_ts_to_dt(period.get("start")),
                period_end=_ts_to_dt(period.get("end")),
            )

        if event_type == "invoice.payment_failed":
            sub_details_meta = ((obj.get("subscription_details") or {}).get("metadata")) or {}
            merged_meta = {**sub_details_meta, **metadata}
            return BillingDomainEvent(
                provider=self.provider_name,
                external_event_id=event_id,
                event_type=BillingDomainEventType.renewal_failed,
                occurred_at=occurred_at,
                link_id=_safe_int(merged_meta.get("link_id")),
                coach_id=merged_meta.get("coach_id"),
                athlete_id=merged_meta.get("athlete_id"),
                external_subscription_id=obj.get("subscription"),
            )

        if event_type == "customer.subscription.updated":
            if obj.get("cancel_at_period_end"):
                return BillingDomainEvent(
                    provider=self.provider_name,
                    external_event_id=event_id,
                    event_type=BillingDomainEventType.cancel_scheduled,
                    occurred_at=occurred_at,
                    link_id=_safe_int(metadata.get("link_id")),
                    coach_id=metadata.get("coach_id"),
                    athlete_id=metadata.get("athlete_id"),
                    external_subscription_id=obj.get("id"),
                    period_start=_ts_to_dt(obj.get("current_period_start")),
                    period_end=_ts_to_dt(obj.get("current_period_end")),
                )
            return None

        if event_type == "customer.subscription.deleted":
            return BillingDomainEvent(
                provider=self.provider_name,
                external_event_id=event_id,
                event_type=BillingDomainEventType.subscription_expired,
                occurred_at=occurred_at,
                link_id=_safe_int(metadata.get("link_id")),
                coach_id=metadata.get("coach_id"),
                athlete_id=metadata.get("athlete_id"),
                external_subscription_id=obj.get("id"),
            )

        if event_type in ("charge.refunded", "charge.dispute.created"):
            return BillingDomainEvent(
                provider=self.provider_name,
                external_event_id=event_id,
                event_type=BillingDomainEventType.payment_revoked,
                occurred_at=occurred_at,
                link_id=_safe_int(metadata.get("link_id")),
                coach_id=metadata.get("coach_id"),
                athlete_id=metadata.get("athlete_id"),
                external_subscription_id=obj.get("subscription"),
            )

        return None


async def _get_link_or_404(db: AsyncSession, link_id: int) -> CoachAthleteLink:
    res = await db.execute(select(CoachAthleteLink).where(CoachAthleteLink.id == link_id))
    link: CoachAthleteLink | None = res.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Link not found")
    return link


async def _fetch_coach_billing_profile(coach_id: str) -> dict:
    base_url = settings.accounts_service_url.rstrip("/")
    url = f"{base_url}/internal/profile/{coach_id}/billing"
    headers: dict[str, str] = {}
    internal_secret = (settings.INTERNAL_GATEWAY_SECRET or os.getenv("INTERNAL_GATEWAY_SECRET") or "").strip()
    if internal_secret:
        headers["X-Internal-Secret"] = internal_secret
    timeout = httpx.Timeout(connect=5.0, read=10.0, write=10.0, pool=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            resp = await client.get(url, headers=headers)
        except httpx.RequestError as exc:  # pragma: no cover - network errors
            logger.warning("billing_fetch_coach_profile_failed", coach_id=coach_id, error=str(exc))
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to fetch coach profile",
            ) from exc
    if resp.status_code == 404:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coach profile not found")
    if resp.status_code >= 400:
        logger.warning(
            "billing_fetch_coach_profile_bad_status",
            coach_id=coach_id,
            status_code=resp.status_code,
            body=resp.text[:200],
        )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Failed to fetch coach profile")
    try:
        return resp.json()
    except Exception as exc:  # pragma: no cover - invalid JSON
        logger.warning("billing_fetch_coach_profile_invalid_json", coach_id=coach_id, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Invalid coach profile response",
        ) from exc


async def create_checkout_session_for_link(
    db: AsyncSession,
    link_id: int,
    acting_user_id: str,
    *,
    adapter: BillingProviderAdapter | None = None,
) -> dict[str, object]:
    """Start monthly USD subscription checkout; allowed only for athlete on an accepted link."""
    now = _utcnow()
    await expire_stale_links(db, link_id=link_id, now=now)

    link = await _get_link_or_404(db, link_id)
    if acting_user_id != link.athlete_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the athlete can start subscription checkout",
        )

    if (getattr(link, "settlement_mode", None) or "off_platform") == "off_platform":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Checkout session is not available for off-platform coaching links",
        )

    if link.status != CoachAthleteStatus.accepted.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Coach-athlete link must be accepted by coach before checkout",
        )

    profile = await _fetch_coach_billing_profile(str(link.coach_id))
    coaching = profile.get("coaching") or {}
    rate_plan = coaching.get("rate_plan") or {}
    amount_minor = rate_plan.get("amount_minor")

    if amount_minor is None or int(amount_minor) <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Coach rate plan is not configured",
        )

    currency = "USD"
    billing_adapter = adapter or StripeBillingAdapter()
    checkout = billing_adapter.create_checkout(
        link=link,
        amount_minor=int(amount_minor),
        currency=currency,
        coach_profile=profile,
    )

    entitlement = CoachingEntitlement(
        link_id=link.id,
        coach_id=str(link.coach_id),
        athlete_id=str(link.athlete_id),
        provider=checkout.provider,
        external_subscription_id=checkout.external_subscription_id,
        external_checkout_id=checkout.session_id,
        status="pending",
        amount_minor=checkout.amount_minor,
        currency=checkout.currency,
    )
    db.add(entitlement)
    await db.commit()

    return {
        "checkout_url": checkout.checkout_url,
        "session_id": checkout.session_id,
        "provider": checkout.provider,
        "currency": checkout.currency,
        "amount_minor": checkout.amount_minor,
    }


def get_billing_adapter(provider: str) -> BillingProviderAdapter | None:
    """Resolve the billing adapter for a given entitlement provider."""
    normalized = (provider or "").strip().lower()
    if normalized == "stripe":
        return StripeBillingAdapter()
    return None


async def cancel_active_subscriptions_for_link(
    db: AsyncSession,
    *,
    link_id: int,
    now: datetime | None = None,
    adapter_factory: Callable[[str], BillingProviderAdapter | None] | None = None,
) -> list[CoachingEntitlement]:
    """Cancel any live recurring provider subscriptions for a link before ending it."""
    current = now or _utcnow()
    stmt = (
        select(CoachingEntitlement)
        .where(
            CoachingEntitlement.link_id == link_id,
            CoachingEntitlement.status.in_(("active", "grace_period", "canceled_at_period_end")),
        )
        .order_by(CoachingEntitlement.created_at.desc(), CoachingEntitlement.id.desc())
    )
    entitlements = list((await db.execute(stmt)).scalars().all())
    resolve_adapter = adapter_factory or get_billing_adapter

    for ent in entitlements:
        if ent.external_subscription_id:
            adapter = resolve_adapter(ent.provider)
            if adapter is not None:
                await asyncio.to_thread(
                    adapter.cancel_subscription,
                    external_subscription_id=ent.external_subscription_id,
                )
            elif ent.provider not in {"manual", "off_platform"}:
                logger.warning(
                    "billing_cancel_subscription_no_adapter",
                    link_id=link_id,
                    entitlement_id=ent.id,
                    provider=ent.provider,
                    subscription_id=ent.external_subscription_id,
                )
        ent.status = "expired"
        ent.cancel_at_period_end = True
        ent.grace_until = None
        ent.last_provider_event_at = current
        ent.updated_at = current

    return entitlements
