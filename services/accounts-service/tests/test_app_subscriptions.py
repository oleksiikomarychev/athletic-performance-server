from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from accounts_service.config import settings
from accounts_service.database import Base
from accounts_service.dependencies import get_db
from accounts_service.main import app
from accounts_service.models import AppSubscriptionEvent, UserAppSubscription
from accounts_service.routers.subscriptions import _sync_rate_buckets
from accounts_service.services.subscription_service import (
    RevenueCatWebhookAdapter,
    compute_entitlement_snapshot,
    process_subscription_webhook,
    purge_user_subscriptions,
)


@pytest.fixture
async def async_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[UserAppSubscription.__table__, AppSubscriptionEvent.__table__],
        )
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_freemium_coach_pro_and_ai_subscribe_snapshots(async_session: AsyncSession):
    now = datetime.now(UTC)

    # 1. Freemium defaults
    free_snap = await compute_entitlement_snapshot(async_session, "u_free", now=now)
    assert free_snap.coach_plan == "free"
    assert free_snap.max_active_athletes == settings.FREE_MAX_ACTIVE_ATHLETES == 3
    assert free_snap.ai_plan == "free"
    assert free_snap.has_unlimited_ai is False

    # 2. AISubscribe active
    async_session.add(
        UserAppSubscription(
            user_id="u_ai",
            product_tier="ai_subscribe",
            provider="revenuecat_apple",
            status="active",
            current_period_start=now - timedelta(days=1),
            current_period_end=now + timedelta(days=29),
        )
    )
    # 3. CoachPro active (includes unlimited athletes AND full AI)
    async_session.add(
        UserAppSubscription(
            user_id="u_coach",
            product_tier="coach_pro",
            provider="revenuecat_google",
            status="active",
            current_period_start=now - timedelta(days=1),
            current_period_end=now + timedelta(days=29),
        )
    )
    await async_session.commit()

    ai_snap = await compute_entitlement_snapshot(async_session, "u_ai", now=now)
    assert ai_snap.coach_plan == "free"
    assert ai_snap.max_active_athletes == 3
    assert ai_snap.ai_plan == "ai_subscribe"
    assert ai_snap.has_unlimited_ai is True

    coach_snap = await compute_entitlement_snapshot(async_session, "u_coach", now=now)
    assert coach_snap.coach_plan == "coach_pro"
    assert coach_snap.max_active_athletes is None
    assert coach_snap.ai_plan == "coach_pro"
    assert coach_snap.has_unlimited_ai is True


@pytest.mark.asyncio
async def test_revenuecat_webhook_idempotency_stale_grace_transfer_and_test(async_session: AsyncSession, monkeypatch):
    monkeypatch.setattr(settings, "REVENUECAT_WEBHOOK_AUTH_SECRET", "rc_secret_123")
    adapter = RevenueCatWebhookAdapter()
    now = datetime.now(UTC)
    now_ms = int(now.timestamp() * 1000)
    future_ms = int((now + timedelta(days=30)).timestamp() * 1000)
    grace_ms = int((now + timedelta(days=5)).timestamp() * 1000)

    # 1. Missing/invalid auth
    with pytest.raises(Exception) as exc_unauth:
        adapter.verify_and_parse_webhook(payload={"event": {"id": "e0", "type": "TEST"}}, authorization_header="wrong")
    assert exc_unauth.value.status_code == 401

    # 2. TEST event
    test_ev = adapter.verify_and_parse_webhook(
        payload={"event": {"id": "ev_test_1", "type": "TEST", "store": "APP_STORE", "event_timestamp_ms": now_ms}},
        authorization_header="Bearer rc_secret_123",
    )
    res_test = await process_subscription_webhook(async_session, test_ev, now=now)
    assert res_test["outcome"] == "ignored_unmapped"

    # 3. INITIAL_PURCHASE -> active
    buy_ev = adapter.verify_and_parse_webhook(
        payload={
            "event": {
                "id": "ev_buy_1",
                "type": "INITIAL_PURCHASE",
                "app_user_id": "coach_1",
                "store": "APP_STORE",
                "entitlement_ids": ["coach_pro"],
                "purchased_at_ms": now_ms,
                "expiration_at_ms": future_ms,
                "event_timestamp_ms": now_ms + 100,
                "original_transaction_id": "orig_tx_1",
            }
        },
        authorization_header="rc_secret_123",
    )
    res_buy = await process_subscription_webhook(async_session, buy_ev, now=now)
    assert res_buy["outcome"] == "processed"

    # Duplicate delivery -> duplicate
    res_dup = await process_subscription_webhook(async_session, buy_ev, now=now)
    assert res_dup["status"] == "duplicate"

    # 4. BILLING_ISSUE -> grace_period keeps access
    grace_ev = adapter.verify_and_parse_webhook(
        payload={
            "event": {
                "id": "ev_grace_1",
                "type": "BILLING_ISSUE",
                "app_user_id": "coach_1",
                "store": "APP_STORE",
                "entitlement_ids": ["coach_pro"],
                "expiration_at_ms": now_ms - 1000,
                "grace_period_expiration_at_ms": grace_ms,
                "event_timestamp_ms": now_ms + 200,
            }
        },
        authorization_header="Bearer rc_secret_123",
    )
    await process_subscription_webhook(async_session, grace_ev, now=now)
    grace_snap = await compute_entitlement_snapshot(async_session, "coach_1", now=now)
    assert grace_snap.coach_plan == "coach_pro"
    assert grace_snap.max_active_athletes is None

    # 5. EXPIRATION -> returns to Freemium
    exp_ev = adapter.verify_and_parse_webhook(
        payload={
            "event": {
                "id": "ev_exp_1",
                "type": "EXPIRATION",
                "app_user_id": "coach_1",
                "store": "APP_STORE",
                "entitlement_ids": ["coach_pro"],
                "expiration_at_ms": now_ms - 1000,
                "event_timestamp_ms": now_ms + 500,
            }
        },
        authorization_header="Bearer rc_secret_123",
    )
    await process_subscription_webhook(async_session, exp_ev, now=now)
    exp_snap = await compute_entitlement_snapshot(async_session, "coach_1", now=now)
    assert exp_snap.coach_plan == "free"
    assert exp_snap.max_active_athletes == 3

    # 6. Stale RENEWAL (older timestamp than EXPIRATION) must NOT roll back to active
    stale_ev = adapter.verify_and_parse_webhook(
        payload={
            "event": {
                "id": "ev_stale_1",
                "type": "RENEWAL",
                "app_user_id": "coach_1",
                "store": "APP_STORE",
                "entitlement_ids": ["coach_pro"],
                "expiration_at_ms": future_ms,
                "event_timestamp_ms": now_ms + 300,
            }
        },
        authorization_header="Bearer rc_secret_123",
    )
    res_stale = await process_subscription_webhook(async_session, stale_ev, now=now)
    assert res_stale["outcome"] == "ignored_stale"
    still_free = await compute_entitlement_snapshot(async_session, "coach_1", now=now)
    assert still_free.coach_plan == "free"

    # 7. TRANSFER moves subscription from old_user to new_user
    buy_old = adapter.verify_and_parse_webhook(
        payload={
            "event": {
                "id": "ev_old_buy",
                "type": "INITIAL_PURCHASE",
                "app_user_id": "old_user",
                "store": "APP_STORE",
                "entitlement_ids": ["ai_subscribe"],
                "expiration_at_ms": future_ms,
                "event_timestamp_ms": now_ms + 600,
            }
        },
        authorization_header="Bearer rc_secret_123",
    )
    await process_subscription_webhook(async_session, buy_old, now=now)
    transfer_ev = adapter.verify_and_parse_webhook(
        payload={
            "event": {
                "id": "ev_transfer_1",
                "type": "TRANSFER",
                "app_user_id": None,
                "store": "APP_STORE",
                "entitlement_ids": ["ai_subscribe"],
                "transferred_from": ["old_user", "$RCAnonymousID:abc"],
                "transferred_to": ["new_user"],
                "expiration_at_ms": future_ms,
                "event_timestamp_ms": now_ms + 700,
            }
        },
        authorization_header="Bearer rc_secret_123",
    )
    res_tr = await process_subscription_webhook(async_session, transfer_ev, now=now)
    assert res_tr["outcome"] == "processed"
    assert (await compute_entitlement_snapshot(async_session, "old_user", now=now)).ai_plan == "free"
    assert (await compute_entitlement_snapshot(async_session, "new_user", now=now)).ai_plan == "ai_subscribe"

    # 8. GDPR purge revokes and anonymizes local subscription records
    purged_count = await purge_user_subscriptions(async_session, "new_user", now=now)
    await async_session.commit()
    assert purged_count == 1
    row = (
        await async_session.execute(select(UserAppSubscription).where(UserAppSubscription.user_id == "new_user"))
    ).scalar_one()
    assert row.status == "revoked"
    assert row.external_subscription_id is None
    assert row.external_app_user_id is None

    events_count = len((await async_session.execute(select(AppSubscriptionEvent))).scalars().all())
    assert events_count >= 6


def test_subscription_http_routes_internal_secret_and_sync(monkeypatch):
    monkeypatch.setattr(settings, "INTERNAL_GATEWAY_SECRET", "internal_sec")
    monkeypatch.setattr(settings, "REVENUECAT_WEBHOOK_AUTH_SECRET", "")
    monkeypatch.setattr(settings, "REVENUECAT_SECRET_API_KEY", "rc_api_key")
    _sync_rate_buckets.clear()

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    import asyncio

    async def _init():
        async with engine.begin() as conn:
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[UserAppSubscription.__table__, AppSubscriptionEvent.__table__],
            )

    asyncio.run(_init())

    async def _override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(app)

        # Internal route requires X-Internal-Secret
        assert client.get("/internal/subscriptions/u1/entitlements").status_code == 403
        assert (
            client.get("/internal/subscriptions/u1/entitlements", headers={"X-Internal-Secret": "bad"}).status_code
            == 403
        )
        ok_resp = client.get("/internal/subscriptions/u1/entitlements", headers={"X-Internal-Secret": "internal_sec"})
        assert ok_resp.status_code == 200
        assert ok_resp.json()["max_active_athletes"] == 3

        # Unconfigured webhook secret -> 503
        wh_503 = client.post("/subscriptions/webhooks/revenuecat", json={"event": {"id": "e1", "type": "TEST"}})
        assert wh_503.status_code == 503

        # POST /subscriptions/sync updates DB immediately from RevenueCat API
        future_iso = (datetime.now(UTC) + timedelta(days=30)).isoformat()
        mock_rc_resp = MagicMock()
        mock_rc_resp.status_code = 200
        mock_rc_resp.content = b"{}"
        mock_rc_resp.json.return_value = {
            "subscriber": {
                "entitlements": {
                    "coach_pro": {
                        "product_identifier": "coach_pro_monthly",
                        "purchase_date": datetime.now(UTC).isoformat(),
                        "expires_date": future_iso,
                    }
                },
                "subscriptions": {
                    "coach_pro_monthly": {
                        "store": "APP_STORE",
                    }
                },
            }
        }
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value.get.return_value = mock_rc_resp

        with patch("accounts_service.services.subscription_service.httpx.AsyncClient", return_value=mock_client):
            sync_resp = client.post("/subscriptions/sync", headers={"X-User-Id": "u_sync"})
            assert sync_resp.status_code == 200
            body = sync_resp.json()
            assert body["coach_plan"] == "coach_pro"
            assert body["max_active_athletes"] is None
            assert body["ai_plan"] == "coach_pro"
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
