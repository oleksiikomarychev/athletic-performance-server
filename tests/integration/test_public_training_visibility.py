"""Contract tests for public-training-visibility across gateway and accounts-service."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request

ROOT = Path(__file__).resolve().parents[2]
GATEWAY_DIR = ROOT / "gateway"
ACCOUNTS_DIR = ROOT / "services" / "accounts-service"
PROTO_GEN_DIR = ACCOUNTS_DIR / "proto_gen"

for p in (str(GATEWAY_DIR), str(PROTO_GEN_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("INTERNAL_GATEWAY_SECRET", "test-internal-secret")

from gateway_app import main as gateway_main  # noqa: E402
from gateway_app.routes import analytics as analytics_routes  # noqa: E402


def _build_test_app() -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def inject_user(request: Request, call_next):
        uid = request.headers.get("X-Test-User")
        if uid:
            request.state.user = {"uid": uid}
        return await call_next(request)

    app.include_router(analytics_routes.analytics_router)
    return app


def _service_resp(ok: bool, data=None, status_code: int = 200, error: str | None = None, headers: dict | None = None):
    return SimpleNamespace(success=ok, data=data, status_code=status_code, error=error, headers=headers or {})


@pytest.mark.asyncio
async def test_public_training_visibility_allowed_for_public_profile():
    app = _build_test_app()
    profile_public = {"user_id": "user-b", "is_public": True, "settings": {"training_data_public": True}}

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.get.side_effect = [
        _service_resp(True, data={"id": 10, "calendar_plan": {"name": "Strength"}}),
        _service_resp(True, data=[{"id": 101, "name": "Day 1"}]),
        _service_resp(True, data={"id": 101, "name": "Day 1", "exercise_instances": []}),
        _service_resp(True, data={"activity": [], "records": []}),
    ]

    transport = httpx.ASGITransport(app=app)
    with (
        patch.object(gateway_main, "_fetch_target_profile", new=AsyncMock(return_value=profile_public)),
        patch.object(gateway_main, "PLANS_SERVICE_URL", "http://plans.test"),
        patch.object(gateway_main, "WORKOUTS_SERVICE_URL", "http://workouts.test"),
        patch.object(analytics_routes, "ServiceClient", return_value=mock_client),
    ):
        gateway_main._invalidate_profile_cache_for_user("user-b")
        async with httpx.AsyncClient(transport=transport, base_url="http://gw.test") as client:
            r_plan = await client.get("/api/v1/profile/user-b/active-plan", headers={"X-Test-User": "user-a"})
            assert r_plan.status_code == 200 and r_plan.json()["id"] == 10

            r_list = await client.get("/api/v1/profile/user-b/workouts?limit=10", headers={"X-Test-User": "user-a"})
            assert r_list.status_code == 200 and r_list.json()[0]["id"] == 101

            r_det = await client.get("/api/v1/profile/user-b/workouts/101", headers={"X-Test-User": "user-a"})
            assert r_det.status_code == 200 and r_det.json()["id"] == 101

            r_agg = await client.get("/api/v1/profile/aggregates?user_id=user-b", headers={"X-Test-User": "user-a"})
            assert r_agg.status_code == 200


@pytest.mark.asyncio
async def test_public_training_visibility_blocked_when_hidden_or_private_even_with_warm_cache():
    app = _build_test_app()
    profile_hidden_training = {"user_id": "user-b", "is_public": True, "settings": {"training_data_public": False}}
    profile_private = {"user_id": "user-b", "is_public": False, "settings": {"training_data_public": True}}

    # Warm _PROFILE_CACHE for user-b to ensure cache cannot bypass privacy revocation
    from datetime import datetime

    gateway_main._PROFILE_CACHE.set("user-b:48:20", "etag-1", {"activity": [], "records": []}, datetime.utcnow())

    transport = httpx.ASGITransport(app=app)
    for prof in (profile_hidden_training, profile_private):
        with patch.object(gateway_main, "_fetch_target_profile", new=AsyncMock(return_value=prof)):
            async with httpx.AsyncClient(transport=transport, base_url="http://gw.test") as client:
                for path in (
                    "/api/v1/profile/user-b/active-plan",
                    "/api/v1/profile/user-b/workouts",
                    "/api/v1/profile/user-b/workouts/101",
                    "/api/v1/profile/aggregates?user_id=user-b",
                ):
                    r = await client.get(path, headers={"X-Test-User": "user-a"})
                    assert r.status_code == 403, f"Expected 403 for {path}, got {r.status_code}"


@pytest.mark.asyncio
async def test_owner_retains_access_when_hidden_and_accounts_down():
    app = _build_test_app()
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.get.return_value = _service_resp(True, data={"id": 10})

    transport = httpx.ASGITransport(app=app)
    with (
        patch.object(
            gateway_main,
            "_fetch_target_profile",
            new=AsyncMock(side_effect=HTTPException(status_code=502, detail="Accounts down")),
        ),
        patch.object(gateway_main, "PLANS_SERVICE_URL", "http://plans.test"),
        patch.object(analytics_routes, "ServiceClient", return_value=mock_client),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://gw.test") as client:
            r_self = await client.get("/api/v1/profile/user-b/active-plan", headers={"X-Test-User": "user-b"})
            assert r_self.status_code == 200 and r_self.json()["id"] == 10

            # Other user fails closed (502) when accounts-service is down
            r_other = await client.get("/api/v1/profile/user-b/active-plan", headers={"X-Test-User": "user-a"})
            assert r_other.status_code == 502


@pytest.mark.asyncio
async def test_deleted_user_and_upstream_errors_and_no_mutations():
    app = _build_test_app()
    profile_public = {"user_id": "user-b", "is_public": True, "settings": {"training_data_public": True}}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gw.test") as client:
        # Deleted user -> 410
        with patch.object(
            gateway_main,
            "_fetch_target_profile",
            new=AsyncMock(side_effect=HTTPException(status_code=410, detail="Account deleted")),
        ):
            r_del = await client.get("/api/v1/profile/user-b/workouts", headers={"X-Test-User": "user-a"})
            assert r_del.status_code == 410

        # Upstream error not masked as empty list
        mock_err = AsyncMock()
        mock_err.__aenter__.return_value = mock_err
        mock_err.get.return_value = _service_resp(False, status_code=503, error="workouts down")
        with (
            patch.object(gateway_main, "_fetch_target_profile", new=AsyncMock(return_value=profile_public)),
            patch.object(gateway_main, "WORKOUTS_SERVICE_URL", "http://workouts.test"),
            patch.object(analytics_routes, "ServiceClient", return_value=mock_err),
        ):
            r_err = await client.get("/api/v1/profile/user-b/workouts", headers={"X-Test-User": "user-a"})
            assert r_err.status_code == 503

        # Mutations rejected with 405
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            r_mut = await client.request(
                method,
                "/api/v1/profile/user-b/workouts",
                headers={"X-Test-User": "user-a"},
            )
            assert r_mut.status_code == 405
            r_mut_plan = await client.request(
                method,
                "/api/v1/profile/user-b/active-plan",
                headers={"X-Test-User": "user-a"},
            )
            assert r_mut_plan.status_code == 405


@pytest.mark.asyncio
async def test_gateway_profile_me_http_proxy_and_coaches_catalog():
    from fastapi.responses import JSONResponse

    app = _build_test_app()
    captured: list[str] = []

    async def fake_proxy(request, target_url, headers):
        captured.append(target_url)
        if target_url.endswith("/profile/me"):
            return JSONResponse(
                {
                    "user_id": "owner-1",
                    "display_name": "Coach Owner",
                    "coaching": {"enabled": True, "tagline": "Strength"},
                    "coaching_eligibility": {"eligible": True, "threshold": 0, "max_unique_adopters": 3},
                }
            )
        return JSONResponse({"items": [], "total": 0, "offset": 0, "limit": 30, "facets": {}})

    transport = httpx.ASGITransport(app=app)
    with (
        patch.object(gateway_main, "ACCOUNTS_SERVICE_URL", "http://accounts.test"),
        patch.object(analytics_routes, "_proxy_request_analytics", side_effect=fake_proxy),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://gw.test") as client:
            r_me = await client.get("/api/v1/profile/me", headers={"X-Test-User": "owner-1"})
            assert r_me.status_code == 200
            assert r_me.json()["coaching"]["enabled"] is True
            assert r_me.json()["coaching_eligibility"]["eligible"] is True

            r_cat = await client.get("/api/v1/coaches/catalog?q=strength", headers={"X-Test-User": "ath-1"})
            assert r_cat.status_code == 200
            assert r_cat.json()["total"] == 0

    assert captured == ["http://accounts.test/profile/me", "http://accounts.test/users/coaches/catalog"]
