from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status

from gateway_app import main as gateway_main  # type: ignore

subscriptions_router = APIRouter(prefix="/api/v1/subscriptions")


@subscriptions_router.get("/me")
async def proxy_subscriptions_me(request: Request) -> Response:
    if not gateway_main.ACCOUNTS_SERVICE_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Accounts service is not configured",
        )
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL.rstrip('/')}/subscriptions/me"
    return await gateway_main._proxy_request(request, target_url, headers)


@subscriptions_router.post("/sync")
async def proxy_subscriptions_sync(request: Request) -> Response:
    if not gateway_main.ACCOUNTS_SERVICE_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Accounts service is not configured",
        )
    headers = gateway_main._forward_headers(request)
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL.rstrip('/')}/subscriptions/sync"
    return await gateway_main._proxy_request(request, target_url, headers)


@subscriptions_router.post("/webhooks/revenuecat")
async def proxy_revenuecat_webhook(request: Request) -> Response:
    """Proxy RevenueCat webhook to accounts-service preserving raw Authorization header."""
    if not gateway_main.ACCOUNTS_SERVICE_URL:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Accounts service is not configured",
        )
    headers = gateway_main._forward_headers(request)
    raw_auth = request.headers.get("authorization")
    if raw_auth:
        headers["Authorization"] = raw_auth
    target_url = f"{gateway_main.ACCOUNTS_SERVICE_URL.rstrip('/')}/subscriptions/webhooks/revenuecat"
    return await gateway_main._proxy_request(request, target_url, headers)
