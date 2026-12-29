"""Regression tests for gateway perimeter security (harden-p0-access-and-perimeter)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

# Ensure gateway and proto_gen are importable and common_pb2 is registered before dependent protos.
_GATEWAY_ROOT = Path(__file__).resolve().parents[1]
_PROTO_GEN = _GATEWAY_ROOT / "proto_gen"
for _p in (str(_PROTO_GEN), str(_GATEWAY_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common_pb2  # noqa: E402, F401

from gateway_app import grpc_clients  # noqa: E402
from gateway_app import main as gateway_main  # noqa: E402
from gateway_app.routes import account as account_route  # noqa: E402
from gateway_app.routes import messaging as messaging_route  # noqa: E402
from gateway_app.routes import social as social_route  # noqa: E402
from gateway_app.security import (  # noqa: E402
    forward_headers,
    get_authenticated_uid,
    validate_path_segment,
    validate_proxy_path,
)


def _make_request(headers: list[tuple[bytes, bytes]], uid: str | None = None) -> Request:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/test",
        "raw_path": b"/api/v1/test",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    req = Request(scope)
    if uid is not None:
        req.state.user = {"uid": uid}
    return req


class _RecordingAsyncClient:
    """Fake httpx.AsyncClient that records calls and enforces follow_redirects=False assertions."""

    def __init__(self, calls: list[dict[str, Any]], response: httpx.Response, **kwargs: Any) -> None:
        self._calls = calls
        self._response = response
        self._init_kwargs = kwargs

    async def __aenter__(self) -> _RecordingAsyncClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self._calls.append(
            {
                "method": method,
                "url": url,
                "kwargs": kwargs,
                "init_kwargs": self._init_kwargs,
            }
        )
        return self._response

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("POST", url, **kwargs)

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("PUT", url, **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("DELETE", url, **kwargs)

    async def aclose(self) -> None:
        return None


@pytest.fixture
def auth_as_user_a(monkeypatch: pytest.MonkeyPatch):
    """Stub Firebase verification so Bearer token authenticates as user-a."""
    monkeypatch.setattr(gateway_main, "_RATE_LIMIT_ENABLED", False)
    monkeypatch.setattr(gateway_main, "_FIREBASE_APP", object())
    monkeypatch.setattr(gateway_main, "_FIREBASE_AUDIENCE", None)
    monkeypatch.setattr(gateway_main, "_FIREBASE_ISSUER", None)

    fake_auth = SimpleNamespace(
        RevokedIdTokenError=type("RevokedIdTokenError", (Exception,), {}),
        InvalidIdTokenError=type("InvalidIdTokenError", (Exception,), {}),
        ExpiredIdTokenError=type("ExpiredIdTokenError", (Exception,), {}),
        verify_id_token=lambda token, check_revoked=True, app=None: {"uid": "user-a", "email": "a@example.com"},
    )
    monkeypatch.setattr(gateway_main, "auth", fake_auth)

    monkeypatch.setattr(gateway_main, "WORKOUTS_SERVICE_URL", "http://workouts-service:8000")
    monkeypatch.setattr(gateway_main, "EXERCISES_SERVICE_URL", "http://exercises-service:8000")
    monkeypatch.setattr(gateway_main, "RPE_SERVICE_URL", "http://rpe-service:8000")
    monkeypatch.setattr(gateway_main, "PLANS_SERVICE_URL", "http://plans-service:8000")
    monkeypatch.setattr(gateway_main, "CRM_SERVICE_URL", "http://crm-service:8000")
    monkeypatch.setattr(gateway_main, "USER_MAX_SERVICE_URL", "http://user-max-service:8000")
    monkeypatch.setattr(gateway_main, "ACCOUNTS_SERVICE_URL", "http://accounts-service:8000")
    monkeypatch.setattr(account_route, "ACCOUNTS_SERVICE_URL", "http://accounts-service:8000")


# ---------------------------------------------------------------------------
# Unit tests: header allowlist & UID extraction
# ---------------------------------------------------------------------------


def test_forward_headers_strips_spoofed_and_sensitive_headers():
    req = _make_request(
        headers=[
            (b"x-user-id", b"victim-uid"),
            (b"X-User-Id", b"victim-uid-2"),
            (b"x-internal-secret", b"leaked-secret"),
            (b"authorization", b"Bearer secret-jwt"),
            (b"content-type", b"application/json"),
            (b"accept", b"application/json"),
            (b"accept-language", b"en-US"),
            (b"idempotency-key", b"idem-123"),
            (b"x-request-id", b"req-123"),
            (b"x-custom-untrusted", b"evil"),
        ],
        uid="trusted-uid",
    )

    result = forward_headers(req)
    lowered_keys = [k.lower() for k in result]

    assert "x-internal-secret" not in lowered_keys
    assert "authorization" not in lowered_keys
    assert "x-custom-untrusted" not in lowered_keys
    assert lowered_keys.count("x-user-id") == 1
    assert result["X-User-Id"] == "trusted-uid"
    assert result["content-type"] == "application/json"
    assert result["accept"] == "application/json"
    assert result["accept-language"] == "en-US"
    assert result["idempotency-key"] == "idem-123"
    assert result["x-request-id"] == "req-123"


def test_get_authenticated_uid_requires_verified_state_user():
    req_unauth = _make_request(headers=[(b"x-user-id", b"spoofed")], uid=None)
    with pytest.raises(HTTPException) as exc_info:
        get_authenticated_uid(req_unauth)
    assert exc_info.value.status_code == 401

    req_auth = _make_request(headers=[(b"x-user-id", b"spoofed")], uid="verified-uid")
    assert get_authenticated_uid(req_auth) == "verified-uid"


# ---------------------------------------------------------------------------
# Unit tests: validate_proxy_path & validate_path_segment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_path",
    [
        "/../internal/users/user-b/purge",
        "/%2e%2e/internal/users/user-b/purge",
        "/%2E%2E/internal/users/user-b/purge",
        "/%252e%252e/internal/users/user-b/purge",
        "/foo/../bar",
        "/./bar",
        "/foo\\bar",
        "/foo?bar=1",
        "/foo#frag",
        "/foo\x00bar",
        "/foo\r\nbar",
        "/foo%2fbar",
    ],
)
def test_validate_proxy_path_rejects_traversal_and_control_chars(bad_path: str):
    with pytest.raises(HTTPException) as exc_info:
        validate_proxy_path(bad_path, "/workouts")
    assert exc_info.value.status_code in {400, 403}


def test_validate_proxy_path_allows_valid_paths_and_preserves_trailing_slash():
    assert validate_proxy_path("", "/workouts") == "/workouts"
    assert validate_proxy_path("/", "/workouts") == "/workouts/"
    assert validate_proxy_path("/123/sets", "/workouts") == "/workouts/123/sets"
    assert validate_proxy_path("channels/abc-1/messages/", "/messaging") == "/messaging/channels/abc-1/messages/"
    assert validate_proxy_path("user-123.png", "/avatars") == "/avatars/user-123.png"


def test_validate_path_segment_rejects_slash_and_traversal():
    assert validate_path_segment("user_123-abc") == "user_123-abc"
    for bad in ("../internal", "a/b", "a%2Fb", "a\\b", "a?b", "a#b", "a\x00b"):
        with pytest.raises(HTTPException) as exc_info:
            validate_path_segment(bad)
        assert exc_info.value.status_code == 400


# ---------------------------------------------------------------------------
# FastAPI integration tests: gRPC routes ignore client X-User-Id
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_grpc_routes_ignore_spoofed_x_user_id(auth_as_user_a, monkeypatch: pytest.MonkeyPatch):
    captured_uids: list[str] = []

    class _FakeRpeStub:
        async def Compute(self, req):
            captured_uids.append(req.user_context.user_id)
            return SimpleNamespace(computed_weight=100.0)

    class _FakeExercisesStub:
        async def GetExercise(self, req):
            captured_uids.append(req.user_context.user_id)
            return SimpleNamespace(
                exercise=SimpleNamespace(
                    id=1,
                    name="Bench Press",
                    muscle_group="Chest",
                    equipment="Barbell",
                    description="",
                    media_image="",
                    media_gif="",
                )
            )

    class _FakeWorkoutsStub:
        async def GetWorkout(self, req):
            captured_uids.append(req.user_context.user_id)
            return SimpleNamespace(
                workout=SimpleNamespace(
                    id=42,
                    name="Upper",
                    status="planned",
                    workout_type="manual",
                    started_at="",
                    finished_at="",
                    applied_plan_id=0,
                    plan_order_index=0,
                    exercise_instances=[],
                )
            )

    async def _get_rpe_stub():
        return _FakeRpeStub()

    async def _get_exercises_stub():
        return _FakeExercisesStub()

    async def _get_workouts_stub():
        return _FakeWorkoutsStub()

    monkeypatch.setattr(grpc_clients.grpc_client_manager, "get_rpe_stub", _get_rpe_stub)
    monkeypatch.setattr(grpc_clients.grpc_client_manager, "get_exercises_stub", _get_exercises_stub)
    monkeypatch.setattr(grpc_clients.grpc_client_manager, "get_workouts_stub", _get_workouts_stub)

    transport = httpx.ASGITransport(app=gateway_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Authorization": "Bearer valid-token", "X-User-Id": "victim-user-b"}

        r1 = await client.post(
            "/api/v1/rpe/compute", json={"intensity": 80.0, "effort": 8.0, "volume": 5}, headers=headers
        )
        assert r1.status_code == 200

        r3 = await client.get("/api/v1/workouts/42/grpc", headers=headers)
        assert r3.status_code == 200

        # Without Bearer token, client X-User-Id alone must be rejected with 401.
        r_unauth = await client.post(
            "/api/v1/rpe/compute",
            json={"intensity": 80.0},
            headers={"X-User-Id": "victim-user-b"},
        )
        assert r_unauth.status_code == 401

    # Also verify exercises_definitions_router (HTTP proxy) ignores spoofed X-User-Id and rejects unauth.
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    from gateway_app.routes.exercises import exercises_definitions_router

    async def _fake_exercises_proxy(request, target_url, headers, **_kwargs):
        captured_uids.append(headers.get("X-User-Id"))
        return JSONResponse(status_code=200, content={"id": 1, "name": "Bench"})

    monkeypatch.setattr(gateway_main, "_proxy_request", _fake_exercises_proxy)

    ex_app = FastAPI()
    ex_app.add_middleware(gateway_main.FirebaseAuthMiddleware)
    ex_app.include_router(exercises_definitions_router)
    ex_transport = httpx.ASGITransport(app=ex_app)
    async with httpx.AsyncClient(transport=ex_transport, base_url="http://testserver") as ex_client:
        r2 = await ex_client.get(
            "/api/v1/exercises/definitions/1",
            headers={"Authorization": "Bearer valid-token", "X-User-Id": "victim-user-b"},
        )
        assert r2.status_code == 200

        r2_unauth = await ex_client.get(
            "/api/v1/exercises/definitions/1",
            headers={"X-User-Id": "victim-user-b"},
        )
        assert r2_unauth.status_code == 401

    assert captured_uids == ["user-a", "user-a", "user-a"]


# ---------------------------------------------------------------------------
# FastAPI integration tests: proxy routes strip X-User-Id / X-Internal-Secret / Authorization
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "expected_url"),
    [
        ("/api/v1/messaging/channels", f"{messaging_route.MESSAGING_SERVICE_URL}/messaging/channels"),
        ("/api/v1/social/posts", f"{social_route.SOCIAL_SERVICE_URL}/social/posts"),
        ("/api/v1/workouts/supplements/food", "http://workouts-service:8000/workouts/supplements/food"),
        ("/api/v1/account/users", "http://accounts-service:8000/users"),
    ],
)
async def test_proxy_routes_header_sanitization_and_allowed_prefix(
    auth_as_user_a,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    expected_url: str,
):
    orig_async_client = httpx.AsyncClient
    calls: list[dict[str, Any]] = []
    upstream_resp = httpx.Response(200, json={"ok": True}, headers={"content-type": "application/json"})

    def _fake_async_client(*args: Any, **kwargs: Any) -> _RecordingAsyncClient:
        return _RecordingAsyncClient(calls, upstream_resp, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _fake_async_client)

    transport = httpx.ASGITransport(app=gateway_main.app)
    async with orig_async_client(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(
            path,
            headers={
                "Authorization": "Bearer valid-token",
                "X-User-Id": "victim-user-b",
                "X-Internal-Secret": "forged-internal-secret",
                "Idempotency-Key": "idem-abc",
            },
        )

    assert resp.status_code == 200
    assert len(calls) == 1
    call = calls[0]
    assert call["url"] == expected_url
    assert call["init_kwargs"].get("follow_redirects") is False

    sent_headers: dict[str, str] = call["kwargs"]["headers"]
    lowered = {k.lower(): v for k, v in sent_headers.items()}
    assert lowered.get("x-user-id") == "user-a"
    assert [k.lower() for k in sent_headers].count("x-user-id") == 1
    assert "x-internal-secret" not in lowered
    assert "authorization" not in lowered
    assert lowered.get("idempotency-key") == "idem-abc"


# ---------------------------------------------------------------------------
# FastAPI integration tests: Path Traversal blocked without calling upstream
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/workouts/%2e%2e/internal/users/user-b/purge"),
        ("POST", "/api/v1/workouts/%252e%252e/internal/users/user-b/purge"),
        ("POST", "/api/v1/messaging/%2e%2e/internal/users/user-b/purge"),
        ("POST", "/api/v1/social/%2e%2e/internal/users/user-b/purge"),
        ("POST", "/api/v1/crm/relationships/%2e%2e/internal/users/user-b/purge"),
        ("POST", "/api/v1/plans/applied-plans/%2e%2e/internal/users/user-b/purge"),
        ("GET", "/api/v1/sessions/%2e%2e/internal/users/user-b/purge"),
        ("GET", "/api/v1/user-max/%2e%2e/internal/users/user-b/purge"),
        ("GET", "/api/v1/rpe/%2e%2e/internal/users/user-b/purge"),
        ("GET", "/api/v1/exercises/%2e%2e/internal/users/user-b/purge"),
    ],
)
async def test_path_traversal_blocked_without_upstream_request(
    auth_as_user_a,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
):
    orig_async_client = httpx.AsyncClient
    calls: list[dict[str, Any]] = []
    upstream_resp = httpx.Response(200, json={"should_never_be_called": True})

    def _fake_async_client(*args: Any, **kwargs: Any) -> _RecordingAsyncClient:
        return _RecordingAsyncClient(calls, upstream_resp, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _fake_async_client)

    transport = httpx.ASGITransport(app=gateway_main.app)
    async with orig_async_client(transport=transport, base_url="http://testserver") as client:
        resp = await client.request(
            method,
            path,
            headers={"Authorization": "Bearer valid-token"},
        )

    assert resp.status_code in {400, 403}
    assert calls == [], f"Upstream must not be called on traversal attempt, got: {calls}"


# ---------------------------------------------------------------------------
# FastAPI integration test: 3xx redirect is NOT followed automatically
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_proxy_does_not_follow_3xx_redirects(
    auth_as_user_a,
    monkeypatch: pytest.MonkeyPatch,
):
    orig_async_client = httpx.AsyncClient
    calls: list[dict[str, Any]] = []
    redirect_resp = httpx.Response(
        307,
        headers={"location": "https://evil.example.com/steal-headers"},
    )

    def _fake_async_client(*args: Any, **kwargs: Any) -> _RecordingAsyncClient:
        return _RecordingAsyncClient(calls, redirect_resp, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _fake_async_client)

    transport = httpx.ASGITransport(app=gateway_main.app)
    async with orig_async_client(transport=transport, base_url="http://testserver", follow_redirects=False) as client:
        resp = await client.post(
            "/api/v1/workouts/123/duplicate",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert resp.status_code == 307
    assert resp.headers.get("location") == "https://evil.example.com/steal-headers"
    assert len(calls) == 1
    assert calls[0]["init_kwargs"].get("follow_redirects") is False
