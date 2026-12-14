"""Social service routes."""

import httpx
import structlog
from fastapi import APIRouter, HTTPException, Request, Response, status

from gateway_app import main as gateway_main  # type: ignore
from gateway_app.security import get_authenticated_uid, validate_proxy_path

logger = structlog.get_logger(__name__)
social_router = APIRouter(prefix="/api/v1/social", tags=["social"])

# Social service URL
SOCIAL_SERVICE_URL = "http://social-service:8001"


@social_router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_social(
    path: str,
    request: Request,
) -> Response:
    """Proxy requests to Social Service."""
    user_id = get_authenticated_uid(request)
    target_path = validate_proxy_path(path, "/social")

    logger.info(f"Proxying to social service: {request.method} {target_path}, user_id={user_id}")

    body = await request.body()
    headers = gateway_main._forward_headers(request)

    try:
        async with httpx.AsyncClient(follow_redirects=False) as client:
            response = await client.request(
                method=request.method,
                url=f"{SOCIAL_SERVICE_URL}{target_path}",
                headers=headers,
                params=gateway_main._forward_query_params(request),
                content=body,
            )

            return Response(
                content=response.content,
                status_code=response.status_code,
                headers=dict(response.headers),
                media_type=response.headers.get("content-type"),
            )

    except httpx.RequestError as e:
        logger.error(f"Error proxying to social service: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Social service is temporarily unavailable",
        )
