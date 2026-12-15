"""Contract and integration tests for coaching-relationships and coaching-entitlements on real PostgreSQL."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[2]
CRM_DIR = ROOT / "services" / "crm-service"
MSG_DIR = ROOT / "messaging-service"
AGENT_DIR = ROOT / "services" / "agent-service"

PG_URL = os.environ.get("CONTRACT_TEST_POSTGRES_URL", "")
if not PG_URL:
    pytest.skip(
        "CONTRACT_TEST_POSTGRES_URL is required (run via scripts/test_coaching_contracts.py)", allow_module_level=True
    )

os.environ["CRM_DATABASE_URL"] = PG_URL
os.environ["DATABASE_URL"] = PG_URL.replace("postgresql+asyncpg://", "postgresql://")

if str(CRM_DIR) not in sys.path:
    sys.path.insert(0, str(CRM_DIR))
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from crm_service.database import Base, resolve_database_url  # noqa: E402
from crm_service.dependencies import get_db  # noqa: E402
from crm_service.main import app as crm_app  # noqa: E402
from crm_service.models.entitlements import BillingProviderEvent, CoachingEntitlement  # noqa: E402
from crm_service.models.relationships import CoachAthleteLink  # noqa: E402
from crm_service.services import (  # noqa: E402
    analytics_service,
    billing_service,
    coach_planning_service,
    entitlement_service,
    relationships_service,
)
from crm_service.services.entitlement_service import (  # noqa: E402
    BillingDomainEvent,
    BillingDomainEventType,
    CheckoutSessionResult,
    process_billing_event,
)


def _sync_pg_url(db_name: str | None = None) -> str:
    base = PG_URL.replace("postgresql+asyncpg://", "postgresql://")
    if db_name is None:
        return base
    prefix, _ = base.rsplit("/", 1)
    return f"{prefix}/{db_name}"


def _async_pg_url(db_name: str) -> str:
    prefix, _ = PG_URL.rsplit("/", 1)
    return f"{prefix}/{db_name}"


def _create_isolated_db(db_name: str) -> None:
    admin_engine = create_engine(_sync_pg_url("postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        admin_engine.dispose()


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine(PG_URL, future=True, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def override_get_db():
        async with session_factory() as s:
            yield s

    crm_app.dependency_overrides[get_db] = override_get_db
    try:
        async with session_factory() as session:
            yield session
    finally:
        crm_app.dependency_overrides.clear()
        await engine.dispose()


def _coach_profile(enabled: bool = True, amount_minor: int = 5000, connect_id: str | None = "acct_test_1") -> dict:
    return {
        "user_id": "coach-1",
        "coaching": {
            "enabled": enabled,
            "rate_plan": {"amount_minor": amount_minor},
            "billing_ready": bool(connect_id),
            "stripe_connect_account_id": connect_id,
        },
    }


class _FakeAdapter:
    provider_name = "stripe"

    def create_checkout(self, *, link, amount_minor, currency, coach_profile):
        return CheckoutSessionResult(
            checkout_url=f"https://checkout.test/{link.id}",
            session_id=f"cs_test_{link.id}_{amount_minor}",
            provider="stripe",
            currency=currency,
            amount_minor=amount_minor,
        )

    def cancel_subscription(self, *, external_subscription_id: str) -> None:
        return None

    def parse_webhook(self, *, payload, signature):
        return None


@pytest.fixture(autouse=True)
def _mock_crm_subscription_entitlements():
    from crm_service.services.subscription_client import SubscriptionEntitlementSnapshot, clear_subscription_cache

    clear_subscription_cache()

    async def _fake_snapshot(user_id: str, **_kwargs):
        return SubscriptionEntitlementSnapshot(
            user_id=user_id,
            coach_plan="free",
            max_active_athletes=3,
            ai_plan="free",
            has_unlimited_ai=False,
        )

    with (
        patch("crm_service.services.subscription_client.get_user_entitlement_snapshot", side_effect=_fake_snapshot),
        patch("crm_service.services.analytics_service.get_user_entitlement_snapshot", side_effect=_fake_snapshot),
        patch("crm_service.services.coach_planning_service.get_user_entitlement_snapshot", side_effect=_fake_snapshot),
    ):
        yield
        clear_subscription_cache()


# --- 1. READY: PostgreSQL required ---


def test_ready_rejects_missing_and_sqlite():
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        resolve_database_url("")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        resolve_database_url("sqlite+aiosqlite:///:memory:")


# --- 2. COMPAT: Real Alembic migrations on legacy CRM + Messaging schemas ---


def test_alembic_migrations_on_legacy_crm_and_messaging_data():
    crm_db = "crm_mig_test"
    msg_db = "msg_mig_test"
    _create_isolated_db(crm_db)
    _create_isolated_db(msg_db)

    # 2a. CRM: upgrade to 20260127_add_coach_reviews, insert legacy paused + duplicate live links + active payment
    crm_env = dict(os.environ, CRM_DATABASE_URL=_async_pg_url(crm_db), DATABASE_URL=_sync_pg_url(crm_db))
    subprocess.run(
        ["uv", "run", "--no-sync", "alembic", "upgrade", "20260127_add_coach_reviews"],
        cwd=CRM_DIR,
        env=crm_env,
        check=True,
    )
    crm_sync = create_engine(_sync_pg_url(crm_db))
    with crm_sync.begin() as conn:
        now = datetime.now(UTC)
        future = now + timedelta(days=20)
        # Paused link
        conn.execute(
            text(
                "INSERT INTO coach_athlete_links (coach_id, athlete_id, status, created_at, updated_at) "
                "VALUES ('c1', 'a_paused', 'paused', :now, :now)"
            ),
            {"now": now},
        )
        # Duplicate live links for same athlete (active + pending with different coaches)
        conn.execute(
            text(
                "INSERT INTO coach_athlete_links (coach_id, athlete_id, status, created_at, updated_at) "
                "VALUES ('c1', 'a_dup', 'active', :now, :now)"
            ),
            {"now": now},
        )
        active_id = conn.execute(
            text("SELECT id FROM coach_athlete_links WHERE coach_id='c1' AND athlete_id='a_dup'")
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO coach_athlete_links (coach_id, athlete_id, status, created_at, updated_at) "
                "VALUES ('c2', 'a_dup', 'pending', :now, :now)"
            ),
            {"now": now},
        )
        # Active legacy payment
        conn.execute(
            text(
                "INSERT INTO coach_athlete_payments "
                "(stripe_checkout_session_id, coach_id, athlete_id, link_id, currency, "
                "amount_minor, status, valid_until, created_at, updated_at) "
                "VALUES ('cs_legacy_1', 'c1', 'a_dup', :lid, 'usd', 4900, 'succeeded', :fut, :now, :now)"
            ),
            {"lid": active_id, "fut": future, "now": now},
        )

    subprocess.run(["uv", "run", "--no-sync", "alembic", "upgrade", "head"], cwd=CRM_DIR, env=crm_env, check=True)
    with crm_sync.connect() as conn:
        paused_row = conn.execute(
            text("SELECT status, ended_reason FROM coach_athlete_links WHERE athlete_id='a_paused'")
        ).one()
        assert paused_row[0] == "ended"
        assert paused_row[1] == "migrated_from_paused"

        dup_rows = conn.execute(
            text(
                "SELECT coach_id, status, ended_reason FROM coach_athlete_links "
                "WHERE athlete_id='a_dup' ORDER BY coach_id"
            )
        ).all()
        assert dup_rows == [("c1", "active", None), ("c2", "ended", "migrated_cardinality_dedup")]

        ent_row = conn.execute(
            text("SELECT provider, status, amount_minor, currency FROM coaching_entitlements WHERE link_id=:lid"),
            {"lid": active_id},
        ).one()
        assert ent_row == ("stripe", "active", 4900, "USD")
    crm_sync.dispose()

    # 2b. Messaging: upgrade to d70fa1c82161 (pre-existing 003 recreates outbox_events created in 001),
    # stamp 003_create_outbox_events, insert duplicate direct channels, then upgrade head (004_add_direct_pair_key)
    msg_env = dict(os.environ, MESSAGING_DATABASE_URL=_sync_pg_url(msg_db), DATABASE_URL=_sync_pg_url(msg_db))
    subprocess.run(
        ["uv", "run", "--no-sync", "alembic", "upgrade", "d70fa1c82161"],
        cwd=MSG_DIR,
        env=msg_env,
        check=True,
    )
    subprocess.run(
        ["uv", "run", "--no-sync", "alembic", "stamp", "003_create_outbox_events"],
        cwd=MSG_DIR,
        env=msg_env,
        check=True,
    )
    msg_sync = create_engine(_sync_pg_url(msg_db))
    u1, u2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    c_old, c_new = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    with msg_sync.begin() as conn:
        t1 = datetime(2026, 1, 1, 10, 0, 0)
        t2 = datetime(2026, 1, 2, 10, 0, 0)
        for cid, ts in ((c_old, t1), (c_new, t2)):
            conn.execute(
                text(
                    "INSERT INTO channels (id, type, metadata, created_at, updated_at) "
                    "VALUES (:id, 'direct', '{}'::jsonb, :ts, :ts)"
                ),
                {"id": cid, "ts": ts},
            )
            for uid in (u1, u2):
                conn.execute(
                    text("INSERT INTO channel_members (channel_id, user_id, joined_at) VALUES (:cid, :uid, :ts)"),
                    {"cid": cid, "uid": uid, "ts": ts},
                )
    subprocess.run(["uv", "run", "--no-sync", "alembic", "upgrade", "head"], cwd=MSG_DIR, env=msg_env, check=True)
    with msg_sync.connect() as conn:
        keys = dict(conn.execute(text("SELECT id::text, direct_pair_key FROM channels")).all())
        assert keys[c_new] == f"{u1}:{u2}"
        assert keys[c_old] is None
    msg_sync.dispose()


# --- 3. Relationships state machine, 1:N cardinality, TTL, re-hire ---


@pytest.mark.asyncio
async def test_relationships_state_machine_and_cardinality(db_session: AsyncSession):
    transport = httpx.ASGITransport(app=crm_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://crm.test") as client:
        # Unilateral creation by coach -> 403
        resp = await client.post(
            "/crm/relationships/",
            headers={"X-User-Id": "coach-1"},
            json={"athlete_id": "ath-1"},
        )
        assert resp.status_code == 403

        # Coach with disabled coaching -> 409
        with patch.object(
            relationships_service, "_fetch_coach_profile", new=AsyncMock(return_value=_coach_profile(enabled=False))
        ):
            resp = await client.post(
                "/crm/relationships/",
                headers={"X-User-Id": "ath-1"},
                json={"coach_id": "coach-1"},
            )
            assert resp.status_code == 409

        # Freemium off_platform (DEC-20261215): coach with enabled coaching and no Stripe payout account CAN receive requests
        with patch.object(
            relationships_service,
            "_fetch_coach_profile",
            new=AsyncMock(return_value=_coach_profile(enabled=True, connect_id=None)),
        ):
            resp = await client.post(
                "/crm/relationships/",
                headers={"X-User-Id": "ath-1"},
                json={"coach_id": "coach-free"},
            )
            assert resp.status_code == 200
            assert resp.json()["settlement_mode"] == "off_platform"
            free_link_id = resp.json()["id"]
            # Clean up free link so subsequent assertions on total links for coach-1 stay isolated
            free_link = await db_session.get(CoachAthleteLink, free_link_id)
            if free_link is not None:
                await db_session.delete(free_link)
                await db_session.commit()

        # accounts-service down -> 502 and no link created
        with patch.object(
            relationships_service,
            "_fetch_coach_profile",
            new=AsyncMock(side_effect=HTTPException(status_code=502, detail="accounts unavailable")),
        ):
            resp = await client.post(
                "/crm/relationships/",
                headers={"X-User-Id": "ath-1"},
                json={"coach_id": "coach-1"},
            )
            assert resp.status_code == 502
        links = (await db_session.execute(select(CoachAthleteLink))).scalars().all()
        assert len(links) == 0

        # Athlete requests available coach -> pending with expires_at
        with patch.object(
            relationships_service, "_fetch_coach_profile", new=AsyncMock(return_value=_coach_profile(enabled=True))
        ):
            r_create = await client.post(
                "/crm/relationships/",
                headers={"X-User-Id": "ath-1"},
                json={"coach_id": "coach-1", "note": "Hi"},
            )
            assert r_create.status_code == 200
            link_id = r_create.json()["id"]
            assert r_create.json()["status"] == "pending"
            assert r_create.json()["expires_at"] is not None

            # Second parallel request to another coach -> 409
            r_dup = await client.post(
                "/crm/relationships/",
                headers={"X-User-Id": "ath-1"},
                json={"coach_id": "coach-2"},
            )
            assert r_dup.status_code == 409

        # Athlete cannot self-accept or self-activate -> 403; paused -> 422
        assert (
            await client.patch(
                f"/crm/relationships/{link_id}/status",
                headers={"X-User-Id": "ath-1"},
                json={"status": "accepted"},
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/crm/relationships/{link_id}/status",
                headers={"X-User-Id": "ath-1"},
                json={"status": "active"},
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/crm/relationships/{link_id}/status",
                headers={"X-User-Id": "coach-1"},
                json={"status": "paused"},
            )
        ).status_code == 422

        # Coach accepts -> accepted
        r_acc = await client.patch(
            f"/crm/relationships/{link_id}/status",
            headers={"X-User-Id": "coach-1"},
            json={"status": "accepted"},
        )
        assert r_acc.status_code == 200
        assert r_acc.json()["status"] == "accepted"
        assert r_acc.json()["accepted_at"] is not None

        # Athlete cannot manually activate -> 403; coach cannot manually activate platform_managed links -> 403
        assert (
            await client.patch(
                f"/crm/relationships/{link_id}/status",
                headers={"X-User-Id": "ath-1"},
                json={"status": "active"},
            )
        ).status_code == 403
        link_for_pm = await db_session.get(CoachAthleteLink, link_id)
        assert link_for_pm is not None
        link_for_pm.settlement_mode = "platform_managed"
        await db_session.commit()
        assert (
            await client.patch(
                f"/crm/relationships/{link_id}/status",
                headers={"X-User-Id": "coach-1"},
                json={"status": "active"},
            )
        ).status_code == 403

        # Athlete cancels accepted -> cancelled; then can re-request same coach!
        r_can = await client.patch(
            f"/crm/relationships/{link_id}/status",
            headers={"X-User-Id": "ath-1"},
            json={"status": "cancelled"},
        )
        assert r_can.status_code == 200
        assert r_can.json()["status"] == "cancelled"

        with patch.object(
            relationships_service, "_fetch_coach_profile", new=AsyncMock(return_value=_coach_profile(enabled=True))
        ):
            r_re = await client.post(
                "/crm/relationships/",
                headers={"X-User-Id": "ath-1"},
                json={"coach_id": "coach-1"},
            )
            assert r_re.status_code == 200
            link_id_2 = r_re.json()["id"]
            assert link_id_2 != link_id

        # TTL expiration of pending link frees athlete
        link2 = await db_session.get(CoachAthleteLink, link_id_2)
        assert link2 is not None
        link2.expires_at = datetime.now(UTC) - timedelta(minutes=5)
        await db_session.commit()

        with patch.object(
            relationships_service, "_fetch_coach_profile", new=AsyncMock(return_value=_coach_profile(enabled=True))
        ):
            r_after_exp = await client.post(
                "/crm/relationships/",
                headers={"X-User-Id": "ath-1"},
                json={"coach_id": "coach-1"},
            )
            assert r_after_exp.status_code == 200
            link_id_3 = r_after_exp.json()["id"]

        await db_session.refresh(link2)
        assert link2.status == "expired"

        # Coach declines -> declined
        r_dec = await client.patch(
            f"/crm/relationships/{link_id_3}/status",
            headers={"X-User-Id": "coach-1"},
            json={"status": "declined"},
        )
        assert r_dec.status_code == 200
        assert r_dec.json()["status"] == "declined"


# --- 4. Entitlements lifecycle, idempotency, out-of-order, messaging partial failure, ACCESS ---


@pytest.mark.asyncio
async def test_entitlements_lifecycle_events_and_access(db_session: AsyncSession):
    transport = httpx.ASGITransport(app=crm_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://crm.test") as client:
        with patch.object(
            relationships_service, "_fetch_coach_profile", new=AsyncMock(return_value=_coach_profile(enabled=True))
        ):
            r_req = await client.post(
                "/crm/relationships/",
                headers={"X-User-Id": "ath-1"},
                json={"coach_id": "coach-1"},
            )
            link_id = r_req.json()["id"]

        # Checkout on pending -> 409
        r_chk_pending = await client.post(
            f"/crm/billing/links/{link_id}/checkout-session",
            headers={"X-User-Id": "ath-1"},
        )
        assert r_chk_pending.status_code == 409

        # Coach accepts
        assert (
            await client.patch(
                f"/crm/relationships/{link_id}/status",
                headers={"X-User-Id": "coach-1"},
                json={"status": "accepted"},
            )
        ).status_code == 200

        # Coach cannot start checkout -> 403; stranger -> 403
        assert (
            await client.post(
                f"/crm/billing/links/{link_id}/checkout-session",
                headers={"X-User-Id": "coach-1"},
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/crm/billing/links/{link_id}/checkout-session",
                headers={"X-User-Id": "stranger"},
            )
        ).status_code == 403

        # Athlete starts checkout with fake adapter -> pending entitlement, link stays accepted
        # Legacy/Phase-2 Stripe checkout is only allowed on platform_managed links.
        link_obj = await db_session.get(CoachAthleteLink, link_id)
        assert link_obj is not None
        link_obj.settlement_mode = "platform_managed"
        await db_session.commit()

        with (
            patch.object(
                billing_service,
                "_fetch_coach_billing_profile",
                new=AsyncMock(return_value=_coach_profile(enabled=True)),
            ),
            patch.object(billing_service, "StripeBillingAdapter", return_value=_FakeAdapter()),
        ):
            r_chk = await client.post(
                f"/crm/billing/links/{link_id}/checkout-session",
                headers={"X-User-Id": "ath-1"},
            )
            assert r_chk.status_code == 200
            chk_data = r_chk.json()
            assert chk_data["currency"] == "USD"
            assert chk_data["amount_minor"] == 5000
            session_id = chk_data["session_id"]

        # Before payment: coach_planning & analytics denied (403) and portfolio excludes ath-1
        assert (
            await client.get("/crm/coach/athletes/ath-1/active-plan", headers={"X-User-Id": "coach-1"})
        ).status_code == 403
        assert (await client.get("/crm/analytics/athletes/ath-1", headers={"X-User-Id": "coach-1"})).status_code == 403
        r_port_before = await client.get("/crm/analytics/coaches/my/athletes", headers={"X-User-Id": "coach-1"})
        assert r_port_before.status_code == 200
        assert r_port_before.json()["total_athletes"] == 0

        # Invalid webhook signature -> 400
        with patch.object(billing_service, "_STRIPE_WEBHOOK_SECRET", "whsec_test"):
            r_bad_sig = await client.post(
                "/crm/billing/stripe/webhook",
                content=b"{}",
                headers={"Stripe-Signature": "invalid"},
            )
            assert r_bad_sig.status_code == 400

        # Payment succeeded with messaging outage -> activation STILL commits (EXEC-3)
        t0 = datetime.now(UTC)
        p_end_1 = t0 + timedelta(days=30)
        with patch.object(
            entitlement_service,
            "ensure_messaging_channel_for_link",
            new=AsyncMock(side_effect=RuntimeError("messaging down")),
        ):
            res1 = await process_billing_event(
                db_session,
                BillingDomainEvent(
                    provider="stripe",
                    external_event_id="evt_1",
                    event_type=BillingDomainEventType.payment_succeeded,
                    occurred_at=t0,
                    link_id=link_id,
                    coach_id="coach-1",
                    athlete_id="ath-1",
                    external_subscription_id="sub_1",
                    external_checkout_id=session_id,
                    amount_minor=5000,
                    currency="USD",
                    period_start=t0,
                    period_end=p_end_1,
                ),
            )
        assert res1.status == "processed"
        link_after = await db_session.get(CoachAthleteLink, link_id)
        assert link_after is not None and link_after.status == "active"

        # Duplicate event -> duplicate, no period change
        res_dup = await process_billing_event(
            db_session,
            BillingDomainEvent(
                provider="stripe",
                external_event_id="evt_1",
                event_type=BillingDomainEventType.payment_succeeded,
                occurred_at=t0,
                link_id=link_id,
                external_subscription_id="sub_1",
            ),
        )
        assert res_dup.status == "duplicate"

        # Subscription status API reflects active USD entitlement
        r_sub = await client.get(f"/crm/billing/links/{link_id}/subscription", headers={"X-User-Id": "ath-1"})
        assert r_sub.status_code == 200
        assert r_sub.json()["active"] is True
        assert r_sub.json()["currency"] == "USD"
        assert r_sub.json()["status"] == "active"

        # Renewal before period_end extends from existing period_end without burning days
        t_renew = t0 + timedelta(days=25)
        with patch.object(entitlement_service, "ensure_messaging_channel_for_link", new=AsyncMock()):
            res_ren = await process_billing_event(
                db_session,
                BillingDomainEvent(
                    provider="stripe",
                    external_event_id="evt_2",
                    event_type=BillingDomainEventType.subscription_renewed,
                    occurred_at=t_renew,
                    link_id=link_id,
                    external_subscription_id="sub_1",
                    amount_minor=5000,
                    currency="USD",
                ),
            )
        assert res_ren.status == "processed"
        ent = (
            await db_session.execute(select(CoachingEntitlement).where(CoachingEntitlement.link_id == link_id))
        ).scalar_one()
        assert ent.current_period_end is not None
        assert ent.current_period_end >= p_end_1 + timedelta(days=29)

        # Active + entitled: coach planning, analytics, and AI tools succeed; stranger denied
        with (
            patch.object(coach_planning_service, "_proxy_request_for_athlete", new=AsyncMock(return_value={"id": 42})),
            patch.object(analytics_service, "_fetch_sessions_for_athlete", new=AsyncMock(return_value=[])),
            patch.object(analytics_service, "_fetch_active_plan_for_athlete", new=AsyncMock(return_value=(None, None))),
        ):
            r_plan = await client.get("/crm/coach/athletes/ath-1/active-plan", headers={"X-User-Id": "coach-1"})
            assert r_plan.status_code == 200 and r_plan.json() == {"id": 42}

            r_det = await client.get("/crm/analytics/athletes/ath-1", headers={"X-User-Id": "coach-1"})
            assert r_det.status_code == 200

            r_port = await client.get("/crm/analytics/coaches/my/athletes", headers={"X-User-Id": "coach-1"})
            assert r_port.status_code == 200 and r_port.json()["total_athletes"] == 1

            # Stranger denied
            assert (
                await client.get("/crm/coach/athletes/ath-1/active-plan", headers={"X-User-Id": "stranger"})
            ).status_code == 403
            assert (
                await client.get("/crm/analytics/athletes/ath-1", headers={"X-User-Id": "stranger"})
            ).status_code == 403

        # Cancel scheduled -> remains active until period_end
        t_cancel = t_renew + timedelta(hours=1)
        res_can = await process_billing_event(
            db_session,
            BillingDomainEvent(
                provider="stripe",
                external_event_id="evt_3",
                event_type=BillingDomainEventType.cancel_scheduled,
                occurred_at=t_cancel,
                external_subscription_id="sub_1",
            ),
        )
        assert res_can.status == "processed"
        await db_session.refresh(ent)
        assert ent.status == "canceled_at_period_end" and ent.cancel_at_period_end is True

        # Renewal failed -> grace_period
        t_fail = t_cancel + timedelta(hours=1)
        res_fail = await process_billing_event(
            db_session,
            BillingDomainEvent(
                provider="stripe",
                external_event_id="evt_4",
                event_type=BillingDomainEventType.renewal_failed,
                occurred_at=t_fail,
                external_subscription_id="sub_1",
            ),
        )
        assert res_fail.status == "processed"
        await db_session.refresh(ent)
        assert ent.status == "grace_period" and ent.grace_until is not None

        # Payment revoked -> immediately revoked + link ended + access revoked
        t_rev = t_fail + timedelta(hours=1)
        res_rev = await process_billing_event(
            db_session,
            BillingDomainEvent(
                provider="stripe",
                external_event_id="evt_5",
                event_type=BillingDomainEventType.payment_revoked,
                occurred_at=t_rev,
                external_subscription_id="sub_1",
            ),
        )
        assert res_rev.status == "processed"
        await db_session.refresh(ent)
        await db_session.refresh(link_after)
        assert ent.status == "revoked"
        assert link_after.status == "ended"

        # Access immediately revoked
        assert (
            await client.get("/crm/coach/athletes/ath-1/active-plan", headers={"X-User-Id": "coach-1"})
        ).status_code == 403
        assert (await client.get("/crm/analytics/athletes/ath-1", headers={"X-User-Id": "coach-1"})).status_code == 403

        # Out-of-order late payment_succeeded after revoked -> ignored_out_of_order, no resurrection
        res_late = await process_billing_event(
            db_session,
            BillingDomainEvent(
                provider="stripe",
                external_event_id="evt_6_late",
                event_type=BillingDomainEventType.payment_succeeded,
                occurred_at=t_rev + timedelta(seconds=10),
                link_id=link_id,
                external_subscription_id="sub_1",
                amount_minor=5000,
                currency="USD",
            ),
        )
        assert res_late.status == "ignored_out_of_order"
        await db_session.refresh(link_after)
        assert link_after.status == "ended"
        audit_late = (
            await db_session.execute(
                select(BillingProviderEvent).where(BillingProviderEvent.external_event_id == "evt_6_late")
            )
        ).scalar_one()
        assert audit_late.status == "ignored_out_of_order"


# --- 5. Unified direct channel reuse in messaging-service ---


def test_messaging_unified_direct_channel_reuse():
    msg_db = "msg_direct_reuse_test"
    _create_isolated_db(msg_db)
    msg_env = dict(os.environ, MESSAGING_DATABASE_URL=_sync_pg_url(msg_db), DATABASE_URL=_sync_pg_url(msg_db))
    subprocess.run(
        ["uv", "run", "--no-sync", "alembic", "upgrade", "d70fa1c82161"], cwd=MSG_DIR, env=msg_env, check=True
    )
    subprocess.run(
        ["uv", "run", "--no-sync", "alembic", "stamp", "003_create_outbox_events"], cwd=MSG_DIR, env=msg_env, check=True
    )
    subprocess.run(["uv", "run", "--no-sync", "alembic", "upgrade", "head"], cwd=MSG_DIR, env=msg_env, check=True)

    # Run inside a clean subprocess so messaging-service's top-level modules don't collide with crm-service
    script = """
import os
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)
# 1. Athlete opens pre-coaching direct chat with coach
r1 = client.post(
    "/messaging/channels",
    headers={"X-User-Id": "athlete-alpha"},
    json={"type": "direct", "members": ["athlete-alpha", "coach-beta"]},
)
assert r1.status_code in (200, 201), r1.text
ch1 = r1.json()["id"]

# 2. CRM attaches coaching context on link activation (reversed member order) -> returns exact same channel!
r2 = client.post(
    "/messaging/channels",
    headers={"X-User-Id": "coach-beta"},
    json={
        "type": "direct",
        "name": "Coach-athlete chat",
        "members": ["coach-beta", "athlete-alpha"],
        "context_resource": {"type": "coach_athlete_link", "id": 77, "owner_id": "coach-beta"},
        "metadata": {"link_id": 77, "status": "active"},
    },
)
assert r2.status_code in (200, 201), r2.text
ch2 = r2.json()["id"]
assert ch1 == ch2, f"Expected same channel_id, got {ch1} vs {ch2}"
assert r2.json()["context_resource"]["id"] == 77
assert r2.json()["metadata"]["link_id"] == 77
"""
    subprocess.run(
        ["uv", "run", "--no-sync", "python", "-c", script],
        cwd=MSG_DIR,
        env=msg_env,
        check=True,
    )


# --- 6. AI tools consumer check (agent-service -> crm-service) ---


@pytest.mark.asyncio
async def test_agent_tools_respect_crm_access(db_session: AsyncSession):
    from agent_service.services.coach_athlete_analysis import analyze_athlete_history_tool
    from agent_service.services.coach_portfolio_analysis import analyze_coach_athletes_portfolio_tool

    # Seed pending link only (no active entitlement)
    link = CoachAthleteLink(coach_id="coach-ai", athlete_id="ath-ai", status="pending")
    db_session.add(link)
    await db_session.commit()

    transport = httpx.ASGITransport(app=crm_app)
    orig_client = httpx.AsyncClient

    def _patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    from crm_service.services.subscription_client import SubscriptionEntitlementSnapshot

    coach_ai_snap = SubscriptionEntitlementSnapshot(
        user_id="coach-ai",
        coach_plan="free",
        max_active_athletes=3,
        ai_plan="free",
        has_unlimited_ai=False,
    )

    with (
        patch("agent_service.services.coach_athlete_analysis.httpx.AsyncClient", side_effect=_patched_client),
        patch("agent_service.services.coach_portfolio_analysis.httpx.AsyncClient", side_effect=_patched_client),
        patch("agent_service.services.coach_athlete_analysis.settings.CRM_SERVICE_URL", "http://crm.test"),
        patch("agent_service.services.coach_portfolio_analysis.settings.CRM_SERVICE_URL", "http://crm.test"),
        patch(
            "crm_service.services.analytics_service.get_user_entitlement_snapshot",
            new=AsyncMock(return_value=coach_ai_snap),
        ),
    ):
        hist_tool = analyze_athlete_history_tool("coach-ai")
        res_hist = await hist_tool.handler({"athlete_id": "ath-ai", "days": 30})
        assert "error" in res_hist

        port_tool = analyze_coach_athletes_portfolio_tool("coach-ai")
        res_port = await port_tool.handler({"days": 30})
        assert res_port["raw"]["total_athletes"] == 0


# --- 7. Coach reputation & reviews (paid period, active/ended, editable single review, durable sync) ---


@pytest.mark.asyncio
async def test_reviews_paid_period_editable_and_durable_rating_sync(db_session: AsyncSession):
    from crm_service.models.reviews import CoachRatingSyncState, CoachReview
    from crm_service.services import reviews_service

    now = datetime.now(UTC)
    link_unpaid = CoachAthleteLink(coach_id="coach-rev", athlete_id="ath-unpaid", status="active")
    link_paid = CoachAthleteLink(coach_id="coach-rev", athlete_id="ath-paid", status="active")
    db_session.add_all([link_unpaid, link_paid])
    await db_session.flush()

    ent = CoachingEntitlement(
        link_id=link_paid.id,
        coach_id="coach-rev",
        athlete_id="ath-paid",
        provider="stripe",
        status="active",
        amount_minor=5000,
        currency="USD",
        current_period_start=now - timedelta(days=5),
        current_period_end=now + timedelta(days=25),
    )
    db_session.add(ent)
    await db_session.commit()

    transport = httpx.ASGITransport(app=crm_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://crm.test") as client:
        # Unpaid active link -> 403
        r_unpaid = await client.post(
            f"/crm/reviews/links/{link_unpaid.id}/reviews",
            headers={"X-User-Id": "ath-unpaid"},
            json={"rating": 5, "comment": "Unpaid"},
        )
        assert r_unpaid.status_code == 403

        # Coach or stranger -> 403
        assert (
            await client.post(
                f"/crm/reviews/links/{link_paid.id}/reviews",
                headers={"X-User-Id": "coach-rev"},
                json={"rating": 5},
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/crm/reviews/links/{link_paid.id}/reviews",
                headers={"X-User-Id": "stranger"},
                json={"rating": 5},
            )
        ).status_code == 403

        # Paid athlete leaves review while accounts-service is down -> saved + pending_sync=True
        with patch.object(
            reviews_service, "_push_rating_to_accounts", new=AsyncMock(side_effect=RuntimeError("accounts down"))
        ):
            r_ok = await client.post(
                f"/crm/reviews/links/{link_paid.id}/reviews",
                headers={"X-User-Id": "ath-paid"},
                json={"rating": 4, "comment": "Good"},
            )
            assert r_ok.status_code == 200
            review_id = r_ok.json()["id"]
            assert r_ok.json()["rating"] == 4

        sync_state = await db_session.get(CoachRatingSyncState, "coach-rev")
        assert sync_state is not None
        assert sync_state.pending_sync is True
        assert sync_state.attempts == 1
        assert sync_state.review_count == 1
        assert sync_state.average_rating == 4.0

        # accounts-service recovers -> sync_pending_coach_ratings delivers aggregates
        pushed: list[dict] = []

        async def fake_push(*, coach_id, average_rating, review_count):
            pushed.append({"coach_id": coach_id, "avg": average_rating, "count": review_count})

        # Internal trigger requires X-Internal-Secret
        with (
            patch.object(reviews_service, "_push_rating_to_accounts", side_effect=fake_push),
            patch.object(reviews_service.settings, "INTERNAL_GATEWAY_SECRET", "sync-secret"),
        ):
            assert (await client.post("/internal/reviews/sync-pending")).status_code == 403
            r_sync = await client.post(
                "/internal/reviews/sync-pending",
                headers={"X-Internal-Secret": "sync-secret"},
            )
            assert r_sync.status_code == 200
            assert r_sync.json() == {"synced": 1, "failed": 0}

        await db_session.refresh(sync_state)
        assert sync_state.pending_sync is False
        assert sync_state.synced_at is not None
        assert pushed[-1] == {"coach_id": "coach-rev", "avg": 4.0, "count": 1}

        # Link transitions to ended -> athlete edits existing review to 5 without creating a duplicate
        link_paid.status = "ended"
        link_paid.ended_at = now
        await db_session.commit()

        with patch.object(reviews_service, "_push_rating_to_accounts", side_effect=fake_push):
            r_edit = await client.put(
                f"/crm/reviews/links/{link_paid.id}/reviews",
                headers={"X-User-Id": "ath-paid"},
                json={"rating": 5, "comment": "Updated after ended"},
            )
            assert r_edit.status_code == 200
            assert r_edit.json()["id"] == review_id
            assert r_edit.json()["rating"] == 5

        all_reviews = (
            (await db_session.execute(select(CoachReview).where(CoachReview.coach_id == "coach-rev"))).scalars().all()
        )
        assert len(all_reviews) == 1
        assert pushed[-1] == {"coach_id": "coach-rev", "avg": 5.0, "count": 1}


@pytest.mark.asyncio
async def test_ending_active_link_cancels_provider_subscription_and_preserves_review_eligibility(
    db_session: AsyncSession,
):
    import stripe

    from crm_service.services import reviews_service

    transport = httpx.ASGITransport(app=crm_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://crm.test") as client:
        with patch.object(
            relationships_service, "_fetch_coach_profile", new=AsyncMock(return_value=_coach_profile(enabled=True))
        ):
            r_req = await client.post(
                "/crm/relationships/",
                headers={"X-User-Id": "ath-end"},
                json={"coach_id": "coach-end"},
            )
            assert r_req.status_code == 200
            link_id = r_req.json()["id"]

        assert (
            await client.patch(
                f"/crm/relationships/{link_id}/status",
                headers={"X-User-Id": "coach-end"},
                json={"status": "accepted"},
            )
        ).status_code == 200

        t0 = datetime.now(UTC)
        with patch.object(entitlement_service, "ensure_messaging_channel_for_link", new=AsyncMock()):
            res_pay = await process_billing_event(
                db_session,
                BillingDomainEvent(
                    provider="stripe",
                    external_event_id="evt_end_1",
                    event_type=BillingDomainEventType.payment_succeeded,
                    occurred_at=t0,
                    link_id=link_id,
                    coach_id="coach-end",
                    athlete_id="ath-end",
                    external_subscription_id="sub_cancel_1",
                    amount_minor=5000,
                    currency="USD",
                    period_start=t0,
                    period_end=t0 + timedelta(days=30),
                ),
            )
            assert res_pay.status == "processed"

        # 1. Provider error while ending active link -> 502 and link/entitlement remain active
        with (
            patch.object(billing_service, "_STRIPE_SECRET_KEY", "sk_test_cancel"),
            patch.object(
                billing_service.stripe.Subscription,
                "cancel",
                side_effect=stripe.StripeError("stripe temporary outage"),
            ),
        ):
            r_fail = await client.patch(
                f"/crm/relationships/{link_id}/status",
                headers={"X-User-Id": "ath-end"},
                json={"status": "ended", "ended_reason": "athlete_stopped"},
            )
            assert r_fail.status_code == 502

        link_mid = await db_session.get(CoachAthleteLink, link_id)
        ent_mid = (
            await db_session.execute(select(CoachingEntitlement).where(CoachingEntitlement.link_id == link_id))
        ).scalar_one()
        assert link_mid is not None and link_mid.status == "active"
        assert ent_mid.status == "active"

        # 2. Provider succeeds -> subscription canceled, link ended, entitlement expired, review still allowed
        canceled_subs: list[str] = []

        def _fake_cancel(sub_id: str, **kwargs):
            canceled_subs.append(sub_id)
            return {"id": sub_id, "status": "canceled"}

        with (
            patch.object(billing_service, "_STRIPE_SECRET_KEY", "sk_test_cancel"),
            patch.object(billing_service.stripe.Subscription, "cancel", side_effect=_fake_cancel),
        ):
            r_end = await client.patch(
                f"/crm/relationships/{link_id}/status",
                headers={"X-User-Id": "ath-end"},
                json={"status": "ended", "ended_reason": "athlete_stopped"},
            )
            assert r_end.status_code == 200
            assert r_end.json()["status"] == "ended"
            assert r_end.json()["ended_reason"] == "athlete_stopped"

        assert canceled_subs == ["sub_cancel_1"]
        await db_session.refresh(ent_mid)
        assert ent_mid.status == "expired"
        assert ent_mid.cancel_at_period_end is True

        r_sub = await client.get(f"/crm/billing/links/{link_id}/subscription", headers={"X-User-Id": "ath-end"})
        assert r_sub.status_code == 200
        assert r_sub.json()["active"] is False
        assert r_sub.json()["status"] == "expired"

        with patch.object(reviews_service, "_push_rating_to_accounts", new=AsyncMock()):
            r_rev = await client.post(
                f"/crm/reviews/links/{link_id}/reviews",
                headers={"X-User-Id": "ath-end"},
                json={"rating": 5, "comment": "Review after ending"},
            )
            assert r_rev.status_code == 200
