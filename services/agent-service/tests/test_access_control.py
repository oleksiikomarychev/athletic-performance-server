"""Isolated unit and async tests for agent-service P0 access control."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from agent_service import main as agent_main
from agent_service.services import plan_analysis
from agent_service.services.screen_tools_builder import ScreenToolsBuilder


def _make_mock_async_client(*, response: httpx.Response | None = None, exc: Exception | None = None) -> MagicMock:
    """Build an async context-manager mock for httpx.AsyncClient."""
    mock_client = AsyncMock()
    if exc is not None:
        mock_client.get = AsyncMock(side_effect=exc)
    else:
        mock_client.get = AsyncMock(return_value=response)

    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=mock_client)
    cm.__aexit__ = AsyncMock(return_value=None)
    cm._client = mock_client
    return cm


# ---------------------------------------------------------------------------
# 2.1 WebSocket Firebase ID Token audience & fail-closed tests
# ---------------------------------------------------------------------------


def test_verify_firebase_token_fails_closed_when_project_id_missing(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(agent_main.settings, "FIREBASE_PROJECT_ID", None)
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)

    with patch("agent_service.main.id_token.verify_firebase_token") as mock_verify:
        assert agent_main._verify_firebase_token_sync("some-jwt-token") is None
        mock_verify.assert_not_called()


def test_verify_firebase_token_fails_closed_when_project_id_blank(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(agent_main.settings, "FIREBASE_PROJECT_ID", "   ")
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)

    with patch("agent_service.main.id_token.verify_firebase_token") as mock_verify:
        assert agent_main._verify_firebase_token_sync("some-jwt-token") is None
        mock_verify.assert_not_called()


def test_verify_firebase_token_rejects_foreign_project_exception(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(agent_main.settings, "FIREBASE_PROJECT_ID", "workout-prod")

    with patch(
        "agent_service.main.id_token.verify_firebase_token",
        side_effect=ValueError("Token has wrong audience"),
    ) as mock_verify:
        result = agent_main._verify_firebase_token_sync("foreign-token")
        assert result is None
        mock_verify.assert_called_once_with(
            "foreign-token",
            agent_main._firebase_request,
            audience="workout-prod",
        )


@pytest.mark.parametrize(
    "claims",
    [
        {
            "aud": "other-project",
            "iss": "https://securetoken.google.com/workout-prod",
            "uid": "user-1",
        },
        {
            "aud": "workout-prod",
            "iss": "https://securetoken.google.com/other-project",
            "uid": "user-1",
        },
        {
            "aud": "workout-prod",
            "iss": "https://securetoken.google.com/workout-prod",
            "firebase": {"project_id": "other-project"},
            "uid": "user-1",
        },
    ],
)
def test_verify_firebase_token_rejects_mismatched_aud_or_iss(
    monkeypatch: pytest.MonkeyPatch,
    claims: dict[str, Any],
):
    monkeypatch.setattr(agent_main.settings, "FIREBASE_PROJECT_ID", "workout-prod")

    with patch("agent_service.main.id_token.verify_firebase_token", return_value=claims) as mock_verify:
        assert agent_main._verify_firebase_token_sync("mismatched-token") is None
        mock_verify.assert_called_once_with(
            "mismatched-token",
            agent_main._firebase_request,
            audience="workout-prod",
        )


def test_verify_firebase_token_accepts_valid_project_token(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(agent_main.settings, "FIREBASE_PROJECT_ID", "workout-prod")
    claims = {
        "aud": "workout-prod",
        "iss": "https://securetoken.google.com/workout-prod",
        "uid": "user-123",
    }

    with patch("agent_service.main.id_token.verify_firebase_token", return_value=claims) as mock_verify:
        assert agent_main._verify_firebase_token_sync("valid-token") == "user-123"
        mock_verify.assert_called_once_with(
            "valid-token",
            agent_main._firebase_request,
            audience="workout-prod",
        )


@pytest.mark.parametrize("ws_path", ["/chat/ws", "/chat/simple"])
def test_ws_endpoints_reject_when_project_id_missing(monkeypatch: pytest.MonkeyPatch, ws_path: str):
    monkeypatch.setattr(agent_main.settings, "FIREBASE_PROJECT_ID", None)
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)

    client = TestClient(agent_main.app)
    with (
        patch("agent_service.main.id_token.verify_firebase_token") as mock_verify,
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect(f"{ws_path}?token=any-token"),
    ):
        pass
    assert exc_info.value.code == 4401
    mock_verify.assert_not_called()


@pytest.mark.parametrize("ws_path", ["/chat/ws", "/chat/simple"])
def test_ws_endpoints_reject_foreign_project_token(monkeypatch: pytest.MonkeyPatch, ws_path: str):
    monkeypatch.setattr(agent_main.settings, "FIREBASE_PROJECT_ID", "workout-prod")
    foreign_claims = {
        "aud": "foreign-project",
        "iss": "https://securetoken.google.com/foreign-project",
        "uid": "attacker",
    }

    client = TestClient(agent_main.app)
    with (
        patch("agent_service.main.id_token.verify_firebase_token", return_value=foreign_claims),
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect(f"{ws_path}?token=foreign-token"),
    ):
        pass
    assert exc_info.value.code == 4401


@pytest.mark.parametrize("ws_path", ["/chat/ws", "/chat/simple"])
def test_ws_endpoints_accept_valid_project_token(monkeypatch: pytest.MonkeyPatch, ws_path: str):
    monkeypatch.setattr(agent_main.settings, "FIREBASE_PROJECT_ID", "workout-prod")
    valid_claims = {
        "aud": "workout-prod",
        "iss": "https://securetoken.google.com/workout-prod",
        "uid": "user-valid",
    }

    client = TestClient(agent_main.app)
    with (
        patch("agent_service.main.id_token.verify_firebase_token", return_value=valid_claims),
        client.websocket_connect(f"{ws_path}?token=valid-token") as ws,
    ):
        msg = ws.receive_json()
        assert msg["type"] == "session_started"
        assert msg["session_id"]


# ---------------------------------------------------------------------------
# 3.1 ScreenToolsBuilder schema tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("screen", ["active_plan", "plan_details"])
def test_non_coach_screens_omit_athlete_id_from_plan_analysis_schema(screen: str):
    builder = ScreenToolsBuilder()
    with patch(
        "agent_service.services.screen_tools_builder.build_resolved_inline_entities_snippet",
        new=AsyncMock(return_value=""),
    ):
        cfg = asyncio.run(
            builder.build(
                screen=screen,
                session_context={},
                user_id="user-a",
                content="Analyze my plan",
            )
        )

    tool = next(t for t in cfg.tools if t.name == "analyze_plan_progress")
    assert "athlete_id" not in tool.parameters_schema["properties"]


def test_coach_athlete_plan_screen_includes_athlete_id_in_schema():
    builder = ScreenToolsBuilder()
    with patch(
        "agent_service.services.screen_tools_builder.build_resolved_inline_entities_snippet",
        new=AsyncMock(return_value=""),
    ):
        cfg = asyncio.run(
            builder.build(
                screen="coach_athlete_plan",
                session_context={"selection": {"athlete_id": "athlete-b"}},
                user_id="coach-a",
                content="Analyze athlete plan",
            )
        )

    tool = next(t for t in cfg.tools if t.name == "analyze_plan_progress")
    assert "athlete_id" in tool.parameters_schema["properties"]


# ---------------------------------------------------------------------------
# 3.2 analyze_plan_progress access control tests
# ---------------------------------------------------------------------------


def test_non_coach_screen_rejects_foreign_athlete_id_without_backend_calls():
    tool = plan_analysis.create_plan_analysis_tool("user-a", allow_athlete_override=False)

    with (
        patch("agent_service.services.plan_analysis.httpx.AsyncClient") as mock_http,
        patch(
            "agent_service.services.plan_analysis.generate_plan_analysis",
            new=AsyncMock(),
        ) as mock_generate,
    ):
        result = asyncio.run(tool.handler({"applied_plan_id": 42, "athlete_id": "user-b"}))

    assert "error" in result
    assert "denied" in result["error"].lower()
    mock_http.assert_not_called()
    mock_generate.assert_not_called()


@pytest.mark.parametrize("crm_status", [403, 404])
def test_coach_screen_denies_access_when_crm_rejects_link(crm_status: int):
    tool = plan_analysis.create_plan_analysis_tool("coach-a", allow_athlete_override=True)
    crm_resp = httpx.Response(status_code=crm_status, json={"detail": "Forbidden"})
    cm = _make_mock_async_client(response=crm_resp)

    with (
        patch("agent_service.services.plan_analysis.httpx.AsyncClient", return_value=cm),
        patch(
            "agent_service.services.plan_analysis.generate_plan_analysis",
            new=AsyncMock(),
        ) as mock_generate,
    ):
        result = asyncio.run(tool.handler({"applied_plan_id": 42, "athlete_id": "athlete-b"}))

    assert "error" in result
    assert "denied" in result["error"].lower()
    cm._client.get.assert_awaited_once()
    call_url = cm._client.get.call_args.args[0]
    call_headers = cm._client.get.call_args.kwargs["headers"]
    assert call_url.endswith("/crm/coach/athletes/athlete-b/active-plan")
    assert call_headers == {"X-User-Id": "coach-a"}
    mock_generate.assert_not_called()


def test_coach_screen_allows_verified_coach_to_analyze_athlete_plan():
    tool = plan_analysis.create_plan_analysis_tool("coach-a", allow_athlete_override=True)
    crm_resp = httpx.Response(status_code=200, json={"id": 42})
    cm = _make_mock_async_client(response=crm_resp)
    expected_analysis = {
        "summary": "Solid progression",
        "recommendations": ["Keep volume steady"],
        "sentiment": "positive",
    }

    with (
        patch("agent_service.services.plan_analysis.httpx.AsyncClient", return_value=cm),
        patch(
            "agent_service.services.plan_analysis.generate_plan_analysis",
            new=AsyncMock(return_value=expected_analysis),
        ) as mock_generate,
    ):
        result = asyncio.run(tool.handler({"applied_plan_id": 42, "athlete_id": "athlete-b", "focus": "volume"}))

    assert result["summary"] == "Solid progression"
    assert result["analyzed_athlete_id"] == "athlete-b"
    cm._client.get.assert_awaited_once()
    assert cm._client.get.call_args.kwargs["headers"] == {"X-User-Id": "coach-a"}
    mock_generate.assert_awaited_once_with(
        user_id="athlete-b",
        applied_plan_id=42,
        calendar_plan_id=None,
        user_focus="volume",
    )


@pytest.mark.parametrize(
    "crm_exc",
    [
        httpx.ConnectError("crm-service unreachable"),
        httpx.ReadTimeout("crm-service timed out"),
    ],
)
def test_crm_unavailable_blocks_foreign_plan_but_preserves_own_plan_analysis(crm_exc: Exception):
    coach_tool = plan_analysis.create_plan_analysis_tool("coach-a", allow_athlete_override=True)
    cm = _make_mock_async_client(exc=crm_exc)

    with (
        patch("agent_service.services.plan_analysis.httpx.AsyncClient", return_value=cm),
        patch(
            "agent_service.services.plan_analysis.generate_plan_analysis",
            new=AsyncMock(),
        ) as mock_generate,
    ):
        denied_result = asyncio.run(coach_tool.handler({"applied_plan_id": 42, "athlete_id": "athlete-b"}))

    assert "error" in denied_result
    assert "denied" in denied_result["error"].lower()
    mock_generate.assert_not_called()

    # Own plan analysis (athlete_id omitted or equal to user_id) must keep working without calling crm-service.
    own_analysis = {
        "summary": "Own plan looks good",
        "recommendations": ["Add deload week"],
        "sentiment": "positive",
    }
    for args in ({"applied_plan_id": 7}, {"applied_plan_id": 7, "athlete_id": "coach-a"}):
        with (
            patch("agent_service.services.plan_analysis.httpx.AsyncClient", return_value=cm) as mock_http,
            patch(
                "agent_service.services.plan_analysis.generate_plan_analysis",
                new=AsyncMock(return_value=own_analysis),
            ) as mock_generate_own,
        ):
            own_result = asyncio.run(coach_tool.handler(args))

        assert own_result["summary"] == "Own plan looks good"
        assert "analyzed_athlete_id" not in own_result
        mock_http.assert_not_called()
        mock_generate_own.assert_awaited_once_with(
            user_id="coach-a",
            applied_plan_id=7,
            calendar_plan_id=None,
            user_focus="",
        )
