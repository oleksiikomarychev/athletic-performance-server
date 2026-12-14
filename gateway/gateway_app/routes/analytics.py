from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from gateway_app import main as gateway_main  # type: ignore
from gateway_app import schemas
from gateway_app.http_client import ServiceClient
from gateway_app.security import get_authenticated_uid, validate_path_segment, validate_proxy_path

analytics_router = APIRouter(prefix="/api/v1")


def _get_requester_uid(request: Request) -> str:
    return get_authenticated_uid(request)


async def _ensure_public_training_access(requester_uid: str, target_uid: str) -> None:
    """Fail-closed privacy gate for cross-user read-only training data access."""
    if requester_uid == target_uid:
        return
    profile_data = await gateway_main._fetch_target_profile(target_uid)
    if not bool(profile_data.get("is_public", False)):
        raise HTTPException(status_code=403, detail="Profile is private")
    settings_data = profile_data.get("settings")
    if not isinstance(settings_data, dict) or not bool(settings_data.get("training_data_public", False)):
        raise HTTPException(status_code=403, detail="Training data is private")


async def _proxy_public_readonly_get(
    request: Request,
    *,
    service_url: str | None,
    service_name: str,
    path: str,
    target_uid: str,
    params: dict[str, Any] | None = None,
) -> Response:
    if not service_url:
        raise HTTPException(status_code=503, detail=f"{service_name} unavailable")
    headers = dict(gateway_main._forward_headers(request))
    headers["X-User-Id"] = target_uid
    target_url = f"{service_url.rstrip('/')}/{path.lstrip('/')}"
    async with ServiceClient(timeout=30.0, follow_redirects=False) as client:
        resp = await client.get(target_url, headers=headers, params=params, user_id=target_uid)
    if not resp.success:
        status_code = resp.status_code or 502
        detail = resp.error or f"Failed to fetch from {service_name}"
        raise HTTPException(status_code=status_code, detail=detail)
    return JSONResponse(content=resp.data)


@analytics_router.get("/profile/aggregates", response_model=schemas.ProfileAggregatesResponse)
async def get_profile_aggregates(
    request: Request,
    weeks: int = Query(48, ge=1, le=104),
    limit: int = Query(20, ge=1, le=100),
    user_id: str | None = Query(
        None,
        description="Optional target user id. Defaults to current user.",
    ),
):
    headers = gateway_main._forward_headers(request)
    now = datetime.utcnow()

    grid_end = datetime(now.year, now.month, now.day)
    grid_end - timedelta(days=weeks * 7 - 1)

    requester_uid = _get_requester_uid(request)
    target_uid = validate_path_segment(user_id) if user_id else requester_uid

    await _ensure_public_training_access(requester_uid, target_uid)

    cache_key = f"{target_uid}:{weeks}:{limit}"
    inm = request.headers.get("if-none-match")
    cached = gateway_main._PROFILE_CACHE.get(cache_key, now)
    if cached:
        cached_etag = cached.get("etag", "")
        if inm and cached_etag and inm == cached_etag:
            return Response(status_code=304)
        return JSONResponse(content=cached.get("content") or {}, headers={"ETag": cached_etag})

    analytics_url = f"{gateway_main.WORKOUTS_SERVICE_URL}/workouts/analytics/profile/aggregates"
    headers_for_analytics = dict(headers)
    headers_for_analytics["X-User-Id"] = target_uid
    params = {"weeks": weeks, "limit": limit}

    async with ServiceClient(timeout=45.0, follow_redirects=False) as client:
        resp = await client.get(
            analytics_url,
            headers=headers_for_analytics,
            params=params,
            user_id=target_uid,
        )
    if not resp.success:
        raise HTTPException(status_code=resp.status_code or 502, detail="Failed to fetch profile aggregates")

    content: dict[str, Any] = resp.data or {}

    etag = (resp.headers or {}).get("ETag", "")
    if not etag:
        try:
            import hashlib
            import json

            etag = hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode("utf-8")).hexdigest()
        except Exception:
            etag = ""

    gateway_main._PROFILE_CACHE.set(cache_key, etag, content, now)

    if inm and etag and inm == etag:
        return Response(status_code=304)
    return JSONResponse(content=content, headers={"ETag": etag})


@analytics_router.get("/profile/me")
async def proxy_profile_me(request: Request) -> Response:
    """Proxy full owner profile (including coaching & coaching_eligibility) to accounts-service."""
    _get_requester_uid(request)
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL}/profile/me"
    return await _proxy_request_analytics(request, target_url, headers)


@analytics_router.patch("/profile/me")
async def proxy_update_profile_me(request: Request) -> Response:
    """Proxy owner profile update to accounts-service and invalidate cached aggregates."""
    uid = _get_requester_uid(request)
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL}/profile/me"
    response = await _proxy_request_analytics(request, target_url, headers)
    if 200 <= response.status_code < 300:
        gateway_main._invalidate_profile_cache_for_user(uid)
    return response


@analytics_router.get("/coaches/catalog")
async def proxy_coaches_catalog(request: Request) -> Response:
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL}/users/coaches/catalog"
    return await _proxy_request_analytics(request, target_url, headers)


@analytics_router.post("/profile/me/stripe/connect/onboarding-link")
async def proxy_profile_stripe_connect_onboarding_link(request: Request) -> Response:
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL}/profile/me/stripe/connect/onboarding-link"
    return await _proxy_request_analytics(request, target_url, headers)


@analytics_router.patch("/profile/me/coaching")
async def proxy_update_profile_coaching(request: Request) -> Response:
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL}/profile/me/coaching"
    return await _proxy_request_analytics(request, target_url, headers)


@analytics_router.get("/users/all")
async def proxy_users_all(request: Request) -> Response:
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL}/users/all"
    return await _proxy_request_analytics(request, target_url, headers)


@analytics_router.get("/profile/settings")
async def proxy_profile_settings(request: Request) -> Response:
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL}/profile/settings"
    return await _proxy_request_analytics(request, target_url, headers)


@analytics_router.patch("/profile/settings")
async def proxy_update_profile_settings(request: Request) -> Response:
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL}/profile/settings"
    response = await _proxy_request_analytics(request, target_url, headers)
    if 200 <= response.status_code < 300:
        user = getattr(request.state, "user", None)
        uid = (user or {}).get("uid") if isinstance(user, dict) else None
        if uid:
            gateway_main._invalidate_profile_cache_for_user(str(uid))
    return response


@analytics_router.get("/profile/{user_id}/active-plan")
async def get_public_user_active_plan(user_id: str, request: Request) -> Response:
    safe_user_id = validate_path_segment(user_id)
    requester_uid = _get_requester_uid(request)
    await _ensure_public_training_access(requester_uid, safe_user_id)
    return await _proxy_public_readonly_get(
        request,
        service_url=gateway_main.PLANS_SERVICE_URL,
        service_name="plans-service",
        path="/plans/applied-plans/active",
        target_uid=safe_user_id,
    )


@analytics_router.get("/profile/{user_id}/workouts")
async def get_public_user_workouts(
    user_id: str,
    request: Request,
    applied_plan_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int | None = Query(default=None, ge=0),
) -> Response:
    safe_user_id = validate_path_segment(user_id)
    requester_uid = _get_requester_uid(request)
    await _ensure_public_training_access(requester_uid, safe_user_id)
    params: dict[str, Any] = {}
    if applied_plan_id is not None:
        params["applied_plan_id"] = applied_plan_id
    if status is not None:
        params["status"] = status
    if limit is not None:
        params["limit"] = limit
    if offset is not None:
        params["offset"] = offset
    return await _proxy_public_readonly_get(
        request,
        service_url=gateway_main.WORKOUTS_SERVICE_URL,
        service_name="workouts-service",
        path="/workouts/",
        target_uid=safe_user_id,
        params=params or None,
    )


@analytics_router.get("/profile/{user_id}/workouts/{workout_id}")
async def get_public_user_workout_detail(user_id: str, workout_id: int, request: Request) -> Response:
    safe_user_id = validate_path_segment(user_id)
    requester_uid = _get_requester_uid(request)
    await _ensure_public_training_access(requester_uid, safe_user_id)
    return await _proxy_public_readonly_get(
        request,
        service_url=gateway_main.WORKOUTS_SERVICE_URL,
        service_name="workouts-service",
        path=f"/workouts/{workout_id}",
        target_uid=safe_user_id,
    )


@analytics_router.get("/profile/{user_id}")
async def proxy_profile_by_id(user_id: str, request: Request) -> Response:
    safe_user_id = validate_path_segment(user_id)
    target_path = validate_proxy_path(safe_user_id, "/profile")
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL}{target_path}"
    return await _proxy_request_analytics(request, target_url, headers)


async def _proxy_request_analytics(request: Request, target_url: str, headers: dict) -> Response:
    return await gateway_main._proxy_request(request, target_url, headers)
