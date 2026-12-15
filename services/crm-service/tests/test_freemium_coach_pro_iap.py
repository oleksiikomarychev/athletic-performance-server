from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from crm_service.config import settings
from crm_service.database import Base
from crm_service.models.entitlements import CoachingEntitlement
from crm_service.models.relationships import CoachAthleteLink
from crm_service.routers.internal_purge import purge_user
from crm_service.schemas.relationships import (
    CoachAthleteLinkCreate,
    CoachAthleteLinkStatusUpdate,
    CoachAthleteStatus,
)
from crm_service.schemas.reviews import CoachReviewCreate
from crm_service.services.billing_service import create_checkout_session_for_link
from crm_service.services.coach_planning_service import ensure_active_entitled_link
from crm_service.services.entitlement_service import (
    get_subscription_status_for_link,
    has_active_entitlement_for_link,
    set_settlement_ledger_hook,
)
from crm_service.services.relationships_service import create_link, update_link_status
from crm_service.services.reviews_service import create_review_for_link
from crm_service.services.subscription_client import (
    SubscriptionEntitlementSnapshot,
    clear_subscription_cache,
)


@pytest.fixture
async def crm_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    clear_subscription_cache()
    set_settlement_ledger_hook(None)
    async with session_factory() as session:
        yield session
    set_settlement_ledger_hook(None)
    clear_subscription_cache()
    await engine.dispose()


def _free_snapshot(coach_id: str) -> SubscriptionEntitlementSnapshot:
    return SubscriptionEntitlementSnapshot(
        user_id=coach_id,
        coach_plan="free",
        max_active_athletes=3,
        ai_plan="free",
        has_unlimited_ai=False,
    )


def _pro_snapshot(coach_id: str) -> SubscriptionEntitlementSnapshot:
    return SubscriptionEntitlementSnapshot(
        user_id=coach_id,
        coach_plan="coach_pro",
        max_active_athletes=None,
        ai_plan="coach_pro",
        has_unlimited_ai=True,
    )


@pytest.mark.asyncio
async def test_freemium_create_link_without_payout_account_and_slot_limit_and_soft_freeze(crm_db: AsyncSession):
    hook_calls: list[str] = []

    class _SpyLedgerHook:
        async def on_entitlement_activated(self, db, entitlement, *, event_id=None):
            hook_calls.append(f"activated:{entitlement.provider}:{entitlement.link_id}")

        async def on_entitlement_renewed(self, db, entitlement, *, event_id=None):
            hook_calls.append(f"renewed:{entitlement.provider}:{entitlement.link_id}")

        async def on_entitlement_revoked(self, db, entitlement, *, event_id=None):
            hook_calls.append(f"revoked:{entitlement.provider}:{entitlement.link_id}")

    set_settlement_ledger_hook(_SpyLedgerHook())
    coach_id = "coach_free_1"
    published_profile_no_stripe = {
        "user_id": coach_id,
        "is_public": True,
        "coaching": {"enabled": True, "rate_plan": {"amount_minor": 5000}},
    }

    with (
        patch(
            "crm_service.services.relationships_service._fetch_coach_profile",
            new=AsyncMock(return_value=published_profile_no_stripe),
        ),
        patch(
            "crm_service.services.relationships_service.ensure_messaging_channel_for_link",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "crm_service.services.subscription_client.get_user_entitlement_snapshot",
            new=AsyncMock(return_value=_free_snapshot(coach_id)),
        ),
    ):
        # 1. Athlete creates 4 pending links without stripe_connect_account_id on coach
        links = []
        for idx in range(1, 5):
            link = await create_link(
                crm_db,
                f"ath_{idx}",
                CoachAthleteLinkCreate(coach_id=coach_id, note=f"Hi {idx}"),
            )
            assert link.status == CoachAthleteStatus.pending
            assert link.settlement_mode == "off_platform"
            links.append(link)

        # 2. Athlete cannot self-activate
        with pytest.raises(HTTPException) as exc_self:
            await update_link_status(
                crm_db,
                links[0].id,
                "ath_1",
                CoachAthleteLinkStatusUpdate(status=CoachAthleteStatus.active),
            )
        assert exc_self.value.status_code == 403

        # 3. Coach activates 3 slots: #1 direct pending->active, #2 pending->accepted->active, #3 pending->active
        act1 = await update_link_status(
            crm_db,
            links[0].id,
            coach_id,
            CoachAthleteLinkStatusUpdate(status=CoachAthleteStatus.active),
        )
        assert act1.status == CoachAthleteStatus.active
        assert act1.activated_at is not None

        # P0-1 verification: off_platform with current_period_end=None MUST be active!
        assert await has_active_entitlement_for_link(crm_db, act1.id) is True
        sub_status = await get_subscription_status_for_link(crm_db, link_id=act1.id, acting_user_id=coach_id)
        assert sub_status["active"] is True
        assert sub_status["provider"] == "off_platform"
        assert sub_status["current_period_end"] is None

        # Checkout session is forbidden for off_platform links
        acc2 = await update_link_status(
            crm_db,
            links[1].id,
            coach_id,
            CoachAthleteLinkStatusUpdate(status=CoachAthleteStatus.accepted),
        )
        with pytest.raises(HTTPException) as exc_checkout:
            await create_checkout_session_for_link(crm_db, acc2.id, "ath_2")
        assert exc_checkout.value.status_code == 409

        await update_link_status(
            crm_db,
            acc2.id,
            coach_id,
            CoachAthleteLinkStatusUpdate(status=CoachAthleteStatus.active),
        )
        await update_link_status(
            crm_db,
            links[2].id,
            coach_id,
            CoachAthleteLinkStatusUpdate(status=CoachAthleteStatus.active),
        )
        assert len(hook_calls) == 3

        # 4. 4th activation on Freemium -> 409 COACH_ATHLETE_LIMIT_REACHED
        with pytest.raises(HTTPException) as exc_limit:
            await update_link_status(
                crm_db,
                links[3].id,
                coach_id,
                CoachAthleteLinkStatusUpdate(status=CoachAthleteStatus.active),
            )
        assert exc_limit.value.status_code == 409
        assert exc_limit.value.detail["error_code"] == "COACH_ATHLETE_LIMIT_REACHED"

    # 5. Coach upgrades to CoachPro -> 4th activation succeeds
    with (
        patch(
            "crm_service.services.relationships_service.ensure_messaging_channel_for_link",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "crm_service.services.subscription_client.get_user_entitlement_snapshot",
            new=AsyncMock(return_value=_pro_snapshot(coach_id)),
        ),
    ):
        act4 = await update_link_status(
            crm_db,
            links[3].id,
            coach_id,
            CoachAthleteLinkStatusUpdate(status=CoachAthleteStatus.active),
        )
        assert act4.status == CoachAthleteStatus.active

    # 6. CoachPro expires -> soft read-only freeze: first 3 active links accessible, 4th returns 403 COACH_PRO_REQUIRED
    with patch(
        "crm_service.services.coach_planning_service.get_user_entitlement_snapshot",
        new=AsyncMock(return_value=_free_snapshot(coach_id)),
    ):
        for idx in range(1, 4):
            ok_link = await ensure_active_entitled_link(crm_db, coach_id, f"ath_{idx}")
            assert ok_link.status == "active"

        with pytest.raises(HTTPException) as exc_frozen:
            await ensure_active_entitled_link(crm_db, coach_id, "ath_4")
        assert exc_frozen.value.status_code == 403
        assert exc_frozen.value.detail["error_code"] == "COACH_PRO_REQUIRED"


@pytest.mark.asyncio
async def test_off_platform_review_14_day_antifraud_and_purge_cancels_provider_sub(crm_db: AsyncSession, monkeypatch):
    monkeypatch.setattr(settings, "MIN_OFF_PLATFORM_REVIEW_DAYS", 14)
    monkeypatch.setattr(settings, "INTERNAL_GATEWAY_SECRET", "int_secret")
    now = datetime.now(UTC)

    # 1. Off-platform link active only 5 days -> 403 on review
    short_link = CoachAthleteLink(
        coach_id="c_rev",
        athlete_id="a_short",
        status="active",
        settlement_mode="off_platform",
        activated_at=now - timedelta(days=5),
    )
    crm_db.add(short_link)
    await crm_db.flush()
    crm_db.add(
        CoachingEntitlement(
            link_id=short_link.id,
            coach_id="c_rev",
            athlete_id="a_short",
            provider="off_platform",
            status="active",
            amount_minor=0,
            currency="USD",
            current_period_start=now - timedelta(days=5),
            current_period_end=None,
        )
    )

    # 2. Off-platform link active 15 days -> allowed
    long_link = CoachAthleteLink(
        coach_id="c_rev",
        athlete_id="a_long",
        status="ended",
        settlement_mode="off_platform",
        activated_at=now - timedelta(days=20),
        ended_at=now - timedelta(days=5),
    )
    crm_db.add(long_link)
    await crm_db.flush()
    crm_db.add(
        CoachingEntitlement(
            link_id=long_link.id,
            coach_id="c_rev",
            athlete_id="a_long",
            provider="off_platform",
            status="expired",
            amount_minor=0,
            currency="USD",
            current_period_start=now - timedelta(days=20),
            current_period_end=None,
        )
    )

    # 3. Transactional Stripe link active 1 day -> allowed immediately + canceled on GDPR purge
    stripe_link = CoachAthleteLink(
        coach_id="c_rev",
        athlete_id="a_stripe",
        status="active",
        settlement_mode="platform_managed",
        activated_at=now - timedelta(days=1),
    )
    crm_db.add(stripe_link)
    await crm_db.flush()
    crm_db.add(
        CoachingEntitlement(
            link_id=stripe_link.id,
            coach_id="c_rev",
            athlete_id="a_stripe",
            provider="stripe",
            external_subscription_id="sub_stripe_123",
            status="active",
            amount_minor=5000,
            currency="USD",
            current_period_start=now - timedelta(days=1),
            current_period_end=now + timedelta(days=29),
        )
    )
    await crm_db.commit()

    with patch("crm_service.services.reviews_service.sync_coach_rating_to_accounts", new=AsyncMock(return_value=True)):
        with pytest.raises(HTTPException) as exc_short:
            await create_review_for_link(
                crm_db,
                short_link.id,
                "a_short",
                CoachReviewCreate(rating=5, comment="Too soon"),
            )
        assert exc_short.value.status_code == 403

        ok_long = await create_review_for_link(
            crm_db,
            long_link.id,
            "a_long",
            CoachReviewCreate(rating=5, comment="Great 15 days"),
        )
        assert ok_long.rating == 5

        ok_stripe = await create_review_for_link(
            crm_db,
            stripe_link.id,
            "a_stripe",
            CoachReviewCreate(rating=4, comment="Paid immediately"),
        )
        assert ok_stripe.rating == 4

    # 4. GDPR purge cancels active Stripe subscription before ending link
    mock_adapter = MagicMock()
    with patch("crm_service.services.billing_service.get_billing_adapter", return_value=mock_adapter):
        res = await purge_user("a_stripe", db=crm_db, x_internal_secret="int_secret")
        assert res["status"] == "ok"
        mock_adapter.cancel_subscription.assert_called_once_with(external_subscription_id="sub_stripe_123")

    refreshed = (
        await crm_db.execute(select(CoachAthleteLink).where(CoachAthleteLink.id == stripe_link.id))
    ).scalar_one()
    assert refreshed.status == "ended"
