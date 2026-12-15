from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

os.environ["TESTING"] = "1"

from fastapi import HTTPException

from agent_service.database import Base, SessionLocal, engine
from agent_service.routers.avatars import AvatarRequest, apply_avatar, generate_avatar, get_avatar
from agent_service.services.event_dispatcher import EventDispatcher
from agent_service.services.quota_service import (
    AgentEntitlementSnapshot,
    AiQuotaError,
    check_and_consume_ai_quota,
    clear_entitlement_cache,
)


@pytest.fixture
def agent_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    clear_entitlement_cache()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        clear_entitlement_cache()


def _free_snap(uid: str) -> AgentEntitlementSnapshot:
    return AgentEntitlementSnapshot(
        user_id=uid,
        ai_plan="free",
        has_unlimited_ai=False,
        free_ai_limits={
            "chat_messages_per_month": 2,
            "plan_generations_per_month": 1,
            "mass_edits_per_month": 1,
            "avatars_per_month": 1,
        },
        paid_ai_fair_use_limits={
            "chat_messages_per_month": 1000,
            "plan_generations_per_month": 50,
            "mass_edits_per_month": 200,
            "avatars_per_month": 2,
        },
    )


def _paid_snap(uid: str, tier: str = "ai_subscribe") -> AgentEntitlementSnapshot:
    return AgentEntitlementSnapshot(
        user_id=uid,
        ai_plan=tier,
        has_unlimited_ai=True,
        free_ai_limits={
            "chat_messages_per_month": 2,
            "plan_generations_per_month": 1,
            "mass_edits_per_month": 1,
            "avatars_per_month": 1,
        },
        paid_ai_fair_use_limits={
            "chat_messages_per_month": 1000,
            "plan_generations_per_month": 50,
            "mass_edits_per_month": 200,
            "avatars_per_month": 2,
        },
    )


@pytest.mark.asyncio
async def test_freemium_quota_and_paid_fair_use_and_fail_closed(agent_db):
    # 1. Freemium consumes up to limit=1, 2nd call raises 402 AI_QUOTA_EXCEEDED
    with patch(
        "agent_service.services.quota_service.fetch_entitlement_snapshot",
        new=AsyncMock(return_value=_free_snap("u_free")),
    ):
        used1 = await check_and_consume_ai_quota("u_free", "plan_generation", db=agent_db)
        assert used1 == 1
        with pytest.raises(AiQuotaError) as exc_free:
            await check_and_consume_ai_quota("u_free", "plan_generation", db=agent_db)
        assert exc_free.value.status_code == 402
        assert exc_free.value.error_code == "AI_QUOTA_EXCEEDED"

    # 2. AISubscribe / CoachPro bypasses free limit, increments counter, enforces fair-use ceiling (429)
    with patch(
        "agent_service.services.quota_service.fetch_entitlement_snapshot",
        new=AsyncMock(return_value=_paid_snap("u_paid", "coach_pro")),
    ):
        assert await check_and_consume_ai_quota("u_paid", "avatar_generation", db=agent_db) == 1
        assert await check_and_consume_ai_quota("u_paid", "avatar_generation", db=agent_db) == 2
        with pytest.raises(AiQuotaError) as exc_fair:
            await check_and_consume_ai_quota("u_paid", "avatar_generation", db=agent_db)
        assert exc_fair.value.status_code == 429
        assert exc_fair.value.error_code == "AI_FAIR_USE_LIMIT_EXCEEDED"

    # 3. Fail-closed 503 when accounts-service is unavailable
    with patch("agent_service.services.quota_service.settings.INTERNAL_GATEWAY_SECRET", ""):
        with pytest.raises(AiQuotaError) as exc_unavail:
            await check_and_consume_ai_quota("u_down", "chat", db=agent_db)
        assert exc_unavail.value.status_code == 503
        assert exc_unavail.value.error_code == "SUBSCRIPTION_CHECK_UNAVAILABLE"


@pytest.mark.asyncio
async def test_free_non_llm_operations_not_blocked_when_quota_exhausted(agent_db):
    # Exhaust all free quotas for u_exhausted
    with patch(
        "agent_service.services.quota_service.fetch_entitlement_snapshot",
        new=AsyncMock(return_value=_free_snap("u_exhausted")),
    ):
        await check_and_consume_ai_quota("u_exhausted", "avatar_generation", db=agent_db)
        await check_and_consume_ai_quota("u_exhausted", "chat", db=agent_db)
        await check_and_consume_ai_quota("u_exhausted", "chat", db=agent_db)

        # POST /avatars/generate is blocked with 402
        req = MagicMock()
        req.headers = {"X-User-Id": "u_exhausted"}
        with pytest.raises(HTTPException) as exc_gen:
            await generate_avatar(AvatarRequest(prompt="hero"), req, user_id="u_exhausted", db=agent_db)
        assert exc_gen.value.status_code == 402

    # POST /avatars/apply and GET /avatars/{uid}.png remain FREE
    apply_req = MagicMock()
    apply_req.body = AsyncMock(return_value=b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    apply_req.headers = {"content-type": "image/png"}
    res_apply = await apply_avatar(apply_req, db=agent_db, user_id="u_exhausted")
    assert res_apply["ok"] is True
    avatar_resp = get_avatar("u_exhausted", db=agent_db)
    assert avatar_resp.media_type == "image/png"

    # WS ping, mass_edit_apply, and schedule_shift_apply do NOT invoke QuotaService; WS message DOES
    ws = MagicMock()
    ws.send_json = AsyncMock()
    dispatcher = EventDispatcher(logger=MagicMock(), get_active_applied_plan_id=AsyncMock(return_value=1))

    with (
        patch(
            "agent_service.services.quota_service.fetch_entitlement_snapshot",
            new=AsyncMock(return_value=_free_snap("u_exhausted")),
        ),
        patch(
            "agent_service.services.event_dispatcher.apply_applied_mass_edit_to_plan",
            new=AsyncMock(return_value={"workouts_matched": 1, "sets_modified": 2}),
        ),
    ):
        # ping -> free
        await dispatcher.dispatch(
            data={"type": "ping"},
            websocket=ws,
            session_id="s1",
            user_id="u_exhausted",
            chat_state=None,
            fsm_state=None,
            session_context={},
            mode="chat",
        )
        ws.send_json.assert_called_with({"type": "pong", "session_id": "s1"})

        # mass_edit_apply -> free (no LLM, no AI_QUOTA_EXCEEDED)
        ws.send_json.reset_mock()
        await dispatcher.dispatch(
            data={
                "type": "mass_edit_apply",
                "variant": "applied_plan",
                "applied_plan_id": 10,
                "command": {"mode": "apply", "actions": []},
            },
            websocket=ws,
            session_id="s1",
            user_id="u_exhausted",
            chat_state=None,
            fsm_state=None,
            session_context={},
            mode="chat",
        )
        sent_types = [call.args[0].get("type") for call in ws.send_json.call_args_list]
        assert "error" not in sent_types

        # WS message -> blocked with AI_QUOTA_EXCEEDED without calling LLM
        ws.send_json.reset_mock()
        await dispatcher.dispatch(
            data={"type": "message", "content": "Hello coach AI"},
            websocket=ws,
            session_id="s1",
            user_id="u_exhausted",
            chat_state=None,
            fsm_state=None,
            session_context={},
            mode="chat",
        )
        err_payload = ws.send_json.call_args.args[0]
        assert err_payload["type"] == "error"
        assert err_payload["error_code"] == "AI_QUOTA_EXCEEDED"
