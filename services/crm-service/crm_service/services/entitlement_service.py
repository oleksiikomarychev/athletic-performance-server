from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol

import structlog
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models.entitlements import BillingProviderEvent, CoachingEntitlement
from ..models.relationships import CoachAthleteLink
from ..schemas.relationships import CoachAthleteStatus
from .relationships_service import (
    ENTITLED_STATUSES,
    _as_utc,
    _effective_entitlement_end,
    _log_coach_athlete_event,
    _utcnow,
    ensure_messaging_channel_for_link,
    expire_stale_links,
)

logger = structlog.get_logger(__name__)

TERMINAL_LINK_STATUSES = {
    CoachAthleteStatus.declined.value,
    CoachAthleteStatus.cancelled.value,
    CoachAthleteStatus.expired.value,
    CoachAthleteStatus.ended.value,
}


class BillingDomainEventType(StrEnum):
    payment_succeeded = "payment_succeeded"
    subscription_renewed = "subscription_renewed"
    renewal_failed = "renewal_failed"
    cancel_scheduled = "cancel_scheduled"
    subscription_expired = "subscription_expired"
    payment_revoked = "payment_revoked"


@dataclass(frozen=True)
class BillingDomainEvent:
    """Provider-agnostic normalized billing event."""

    provider: str
    external_event_id: str
    event_type: BillingDomainEventType
    occurred_at: datetime
    link_id: int | None = None
    coach_id: str | None = None
    athlete_id: str | None = None
    external_subscription_id: str | None = None
    external_checkout_id: str | None = None
    amount_minor: int | None = None
    currency: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None


@dataclass(frozen=True)
class CheckoutSessionResult:
    checkout_url: str
    session_id: str
    provider: str
    currency: str
    amount_minor: int
    external_subscription_id: str | None = None


@dataclass(frozen=True)
class BillingEventResult:
    status: str  # "processed" | "duplicate" | "ignored_out_of_order"
    entitlement_id: int | None = None
    link_id: int | None = None


class BillingProviderAdapter(Protocol):
    """Port for payment providers (Stripe, Apple IAP, Google Play Billing, etc.)."""

    provider_name: str

    def create_checkout(
        self,
        *,
        link: CoachAthleteLink,
        amount_minor: int,
        currency: str,
        coach_profile: dict,
    ) -> CheckoutSessionResult: ...

    def parse_webhook(self, *, payload: bytes, signature: str | None) -> BillingDomainEvent | None: ...

    def cancel_subscription(self, *, external_subscription_id: str) -> None: ...


class SettlementLedgerHook(Protocol):
    """Extension hook for Phase 2 CoachPayoutLedger (no-op in Phase 1 off_platform)."""

    async def on_entitlement_activated(
        self,
        db: AsyncSession,
        entitlement: CoachingEntitlement,
        *,
        event_id: str | None = None,
    ) -> None: ...

    async def on_entitlement_renewed(
        self,
        db: AsyncSession,
        entitlement: CoachingEntitlement,
        *,
        event_id: str | None = None,
    ) -> None: ...

    async def on_entitlement_revoked(
        self,
        db: AsyncSession,
        entitlement: CoachingEntitlement,
        *,
        event_id: str | None = None,
    ) -> None: ...


class NoOpLedgerHook:
    """Default Phase 1 no-op ledger hook."""

    async def on_entitlement_activated(
        self,
        db: AsyncSession,
        entitlement: CoachingEntitlement,
        *,
        event_id: str | None = None,
    ) -> None:
        return None

    async def on_entitlement_renewed(
        self,
        db: AsyncSession,
        entitlement: CoachingEntitlement,
        *,
        event_id: str | None = None,
    ) -> None:
        return None

    async def on_entitlement_revoked(
        self,
        db: AsyncSession,
        entitlement: CoachingEntitlement,
        *,
        event_id: str | None = None,
    ) -> None:
        return None


_settlement_ledger_hook: SettlementLedgerHook = NoOpLedgerHook()


def get_settlement_ledger_hook() -> SettlementLedgerHook:
    return _settlement_ledger_hook


def set_settlement_ledger_hook(hook: SettlementLedgerHook | None) -> None:
    global _settlement_ledger_hook
    _settlement_ledger_hook = hook if hook is not None else NoOpLedgerHook()


def _is_entitlement_currently_active(ent: CoachingEntitlement, current: datetime) -> bool:
    if ent.status not in ENTITLED_STATUSES:
        return False
    eff_end = _effective_entitlement_end(ent)
    if ent.provider == "off_platform" and ent.status == "active" and eff_end is None:
        return True
    return eff_end is not None and eff_end > current


async def has_active_entitlement_for_link(
    db: AsyncSession,
    link_id: int,
    *,
    now: datetime | None = None,
) -> bool:
    """Check whether link has a currently valid CoachingEntitlement."""
    current = _as_utc(now) or _utcnow()
    stmt = (
        select(CoachingEntitlement)
        .where(
            CoachingEntitlement.link_id == link_id,
            CoachingEntitlement.status.in_(ENTITLED_STATUSES),
        )
        .order_by(CoachingEntitlement.created_at.desc(), CoachingEntitlement.id.desc())
        .limit(1)
    )
    ent: CoachingEntitlement | None = (await db.execute(stmt)).scalar_one_or_none()
    if ent is None:
        return False
    return _is_entitlement_currently_active(ent, current)


async def get_latest_entitlement_for_link(db: AsyncSession, link_id: int) -> CoachingEntitlement | None:
    stmt = (
        select(CoachingEntitlement)
        .where(CoachingEntitlement.link_id == link_id)
        .order_by(CoachingEntitlement.created_at.desc(), CoachingEntitlement.id.desc())
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_subscription_status_for_link(
    db: AsyncSession,
    *,
    link_id: int,
    acting_user_id: str,
) -> dict[str, object]:
    """Return provider-agnostic subscription/entitlement status for a coach-athlete link."""
    now = _utcnow()
    await expire_stale_links(db, link_id=link_id, now=now)

    link = (await db.execute(select(CoachAthleteLink).where(CoachAthleteLink.id == link_id))).scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Link not found")
    if acting_user_id not in {link.coach_id, link.athlete_id}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")

    ent = await get_latest_entitlement_for_link(db, link_id)
    if ent is None:
        return {
            "active": False,
            "status": None,
            "provider": None,
            "settlement_mode": getattr(link, "settlement_mode", "off_platform"),
            "current_period_start": None,
            "current_period_end": None,
            "valid_until": None,
            "grace_until": None,
            "cancel_at_period_end": False,
            "amount_minor": None,
            "currency": None,
        }

    eff_end = _effective_entitlement_end(ent)
    is_active = link.status == CoachAthleteStatus.active.value and _is_entitlement_currently_active(ent, now)
    return {
        "active": is_active,
        "status": ent.status,
        "provider": ent.provider,
        "settlement_mode": getattr(link, "settlement_mode", "off_platform"),
        "current_period_start": ent.current_period_start,
        "current_period_end": ent.current_period_end,
        "valid_until": eff_end,
        "grace_until": ent.grace_until,
        "cancel_at_period_end": bool(ent.cancel_at_period_end),
        "amount_minor": ent.amount_minor,
        "currency": ent.currency,
    }


async def _find_entitlement_for_event(db: AsyncSession, event: BillingDomainEvent) -> CoachingEntitlement | None:
    if event.external_subscription_id:
        res = await db.execute(
            select(CoachingEntitlement).where(
                CoachingEntitlement.provider == event.provider,
                CoachingEntitlement.external_subscription_id == event.external_subscription_id,
            )
        )
        found = res.scalar_one_or_none()
        if found is not None:
            return found

    if event.external_checkout_id:
        res = await db.execute(
            select(CoachingEntitlement).where(
                CoachingEntitlement.provider == event.provider,
                CoachingEntitlement.external_checkout_id == event.external_checkout_id,
            )
        )
        found = res.scalar_one_or_none()
        if found is not None:
            return found

    if event.link_id is not None:
        return await get_latest_entitlement_for_link(db, event.link_id)

    return None


async def process_billing_event(
    db: AsyncSession,
    event: BillingDomainEvent,
) -> BillingEventResult:
    """Atomically and idempotently apply a normalized billing event to entitlement and link."""
    now = _utcnow()
    occurred_at = _as_utc(event.occurred_at) or now

    # 1. Deduplication check
    existing_evt = (
        await db.execute(
            select(BillingProviderEvent).where(
                BillingProviderEvent.provider == event.provider,
                BillingProviderEvent.external_event_id == event.external_event_id,
            )
        )
    ).scalar_one_or_none()
    if existing_evt is not None:
        return BillingEventResult(status="duplicate", entitlement_id=existing_evt.entitlement_id)

    ent = await _find_entitlement_for_event(db, event)
    target_link_id = ent.link_id if ent is not None else event.link_id

    link: CoachAthleteLink | None = None
    if target_link_id is not None:
        link = (
            await db.execute(select(CoachAthleteLink).where(CoachAthleteLink.id == target_link_id).with_for_update())
        ).scalar_one_or_none()

    if link is None:
        audit = BillingProviderEvent(
            provider=event.provider,
            external_event_id=event.external_event_id,
            event_type=event.event_type.value,
            entitlement_id=ent.id if ent else None,
            status="ignored_out_of_order",
            occurred_at=occurred_at,
            processed_at=now,
        )
        db.add(audit)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return BillingEventResult(status="duplicate")
        return BillingEventResult(status="ignored_out_of_order")

    # 2. Out-of-order / terminal-state guard
    if ent is not None and ent.last_provider_event_at is not None:
        last_evt_at = _as_utc(ent.last_provider_event_at)
        if last_evt_at is not None and occurred_at < last_evt_at:
            audit = BillingProviderEvent(
                provider=event.provider,
                external_event_id=event.external_event_id,
                event_type=event.event_type.value,
                entitlement_id=ent.id,
                status="ignored_out_of_order",
                occurred_at=occurred_at,
                processed_at=now,
            )
            db.add(audit)
            await db.commit()
            return BillingEventResult(status="ignored_out_of_order", entitlement_id=ent.id, link_id=link.id)

    if event.event_type in (BillingDomainEventType.payment_succeeded, BillingDomainEventType.subscription_renewed) and (
        (ent is not None and ent.status == "revoked") or link.status in TERMINAL_LINK_STATUSES
    ):
        audit = BillingProviderEvent(
            provider=event.provider,
            external_event_id=event.external_event_id,
            event_type=event.event_type.value,
            entitlement_id=ent.id if ent else None,
            status="ignored_out_of_order",
            occurred_at=occurred_at,
            processed_at=now,
        )
        db.add(audit)
        await db.commit()
        return BillingEventResult(
            status="ignored_out_of_order",
            entitlement_id=ent.id if ent else None,
            link_id=link.id,
        )

    # 3. Ensure entitlement row exists for activation/renewal events
    currency = (event.currency or (ent.currency if ent else None) or "USD").upper()
    amount_minor = (
        event.amount_minor if event.amount_minor and event.amount_minor > 0 else (ent.amount_minor if ent else None)
    )

    if ent is None:
        if amount_minor is None or amount_minor <= 0:
            audit = BillingProviderEvent(
                provider=event.provider,
                external_event_id=event.external_event_id,
                event_type=event.event_type.value,
                entitlement_id=None,
                status="ignored_out_of_order",
                occurred_at=occurred_at,
                processed_at=now,
            )
            db.add(audit)
            await db.commit()
            return BillingEventResult(status="ignored_out_of_order", link_id=link.id)
        ent = CoachingEntitlement(
            link_id=link.id,
            coach_id=link.coach_id,
            athlete_id=link.athlete_id,
            provider=event.provider,
            external_subscription_id=event.external_subscription_id,
            external_checkout_id=event.external_checkout_id,
            status="pending",
            amount_minor=int(amount_minor),
            currency=currency,
        )
        db.add(ent)
        await db.flush()

    if event.external_subscription_id and not ent.external_subscription_id:
        ent.external_subscription_id = event.external_subscription_id
    if event.external_checkout_id and not ent.external_checkout_id:
        ent.external_checkout_id = event.external_checkout_id
    if amount_minor and amount_minor > 0:
        ent.amount_minor = int(amount_minor)
    ent.currency = currency

    just_activated = False

    if event.event_type == BillingDomainEventType.payment_succeeded:
        period_start = _as_utc(event.period_start) or now
        period_end = _as_utc(event.period_end) or (period_start + timedelta(days=30))
        ent.status = "active"
        ent.current_period_start = period_start
        ent.current_period_end = period_end
        ent.grace_until = None
        ent.cancel_at_period_end = False
        ent.last_provider_event_at = occurred_at
        if link.status == CoachAthleteStatus.accepted.value:
            old_status = link.status
            link.status = CoachAthleteStatus.active.value
            link.activated_at = link.activated_at or now
            link.expires_at = None
            _log_coach_athlete_event(
                db=db,
                link_id=link.id,
                actor_id=None,
                event_type="status_changed",
                payload={"from_status": old_status, "to_status": link.status, "provider": event.provider},
            )
            just_activated = True
        await get_settlement_ledger_hook().on_entitlement_activated(db, ent, event_id=event.external_event_id)

    elif event.event_type == BillingDomainEventType.subscription_renewed:
        existing_end = _as_utc(ent.current_period_end)
        base_start = existing_end if (existing_end is not None and existing_end > now) else now
        provider_end = _as_utc(event.period_end)
        if provider_end is not None and provider_end > base_start:
            new_end = provider_end
        else:
            new_end = base_start + timedelta(days=30)
        ent.status = "active"
        ent.current_period_start = _as_utc(event.period_start) or base_start
        ent.current_period_end = new_end
        ent.grace_until = None
        ent.cancel_at_period_end = False
        ent.last_provider_event_at = occurred_at
        if link.status == CoachAthleteStatus.accepted.value:
            old_status = link.status
            link.status = CoachAthleteStatus.active.value
            link.activated_at = link.activated_at or now
            link.expires_at = None
            _log_coach_athlete_event(
                db=db,
                link_id=link.id,
                actor_id=None,
                event_type="status_changed",
                payload={"from_status": old_status, "to_status": link.status, "provider": event.provider},
            )
            just_activated = True
        await get_settlement_ledger_hook().on_entitlement_renewed(db, ent, event_id=event.external_event_id)

    elif event.event_type == BillingDomainEventType.cancel_scheduled:
        if ent.status in ("active", "grace_period"):
            ent.status = "canceled_at_period_end"
        ent.cancel_at_period_end = True
        ent.last_provider_event_at = occurred_at

    elif event.event_type == BillingDomainEventType.renewal_failed:
        grace_days = max(1, settings.ENTITLEMENT_GRACE_PERIOD_DAYS)
        ent.status = "grace_period"
        ent.grace_until = now + timedelta(days=grace_days)
        ent.last_provider_event_at = occurred_at

    elif event.event_type == BillingDomainEventType.subscription_expired:
        ent.status = "expired"
        ent.grace_until = None
        ent.last_provider_event_at = occurred_at
        if link.status == CoachAthleteStatus.active.value:
            old_status = link.status
            link.status = CoachAthleteStatus.ended.value
            link.ended_at = now
            link.ended_reason = "subscription_expired"
            _log_coach_athlete_event(
                db=db,
                link_id=link.id,
                actor_id=None,
                event_type="status_changed",
                payload={"from_status": old_status, "to_status": link.status, "ended_reason": link.ended_reason},
            )
        await get_settlement_ledger_hook().on_entitlement_revoked(db, ent, event_id=event.external_event_id)

    elif event.event_type == BillingDomainEventType.payment_revoked:
        ent.status = "revoked"
        ent.grace_until = None
        ent.last_provider_event_at = occurred_at
        if link.status in (CoachAthleteStatus.active.value, CoachAthleteStatus.accepted.value):
            old_status = link.status
            link.status = CoachAthleteStatus.ended.value
            link.ended_at = now
            link.expires_at = None
            link.ended_reason = "payment_revoked"
            _log_coach_athlete_event(
                db=db,
                link_id=link.id,
                actor_id=None,
                event_type="status_changed",
                payload={"from_status": old_status, "to_status": link.status, "ended_reason": link.ended_reason},
            )
        await get_settlement_ledger_hook().on_entitlement_revoked(db, ent, event_id=event.external_event_id)

    audit = BillingProviderEvent(
        provider=event.provider,
        external_event_id=event.external_event_id,
        event_type=event.event_type.value,
        entitlement_id=ent.id,
        status="processed",
        occurred_at=occurred_at,
        processed_at=now,
    )
    db.add(audit)

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return BillingEventResult(status="duplicate")

    await db.refresh(ent)
    await db.refresh(link)

    # Secondary best-effort effect after commit: attach unified direct messaging channel
    if just_activated or (link.status == CoachAthleteStatus.active.value and not link.channel_id):
        try:
            await ensure_messaging_channel_for_link(db, link)
        except Exception:
            logger.exception(
                "process_billing_event: failed to attach messaging channel | link_id=%s coach_id=%s athlete_id=%s",
                link.id,
                link.coach_id,
                link.athlete_id,
            )

    return BillingEventResult(status="processed", entitlement_id=ent.id, link_id=link.id)
