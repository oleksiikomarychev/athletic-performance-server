from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response

from gateway_app import main as gateway_main  # type: ignore
from gateway_app.security import get_authenticated_uid, validate_proxy_path

logger = logging.getLogger(__name__)

exercises_core_router = APIRouter(prefix="/api/v1/exercises")
exercises_definitions_router = APIRouter(prefix="/api/v1/exercises/definitions")
exercises_instances_router = APIRouter(prefix="/api/v1/exercises/instances")


@exercises_definitions_router.get("", include_in_schema=False)
@exercises_definitions_router.get("/")
async def get_exercise_definitions(
    request: Request,
    _user_id: str = Depends(get_authenticated_uid),
) -> Response:
    """Proxy exercise definition list and batch ID lookups over HTTP."""
    target_url = f"{gateway_main.EXERCISES_SERVICE_URL}/exercises/definitions/"
    headers = gateway_main._forward_headers(request)
    return await gateway_main._proxy_request(request, target_url, headers)


@exercises_definitions_router.api_route("/{exercise_id}/media/image", methods=["GET", "HEAD"])
async def get_exercise_definition_media_image(
    exercise_id: int,
    request: Request,
) -> Response:
    """Publicly proxy exercise preview image from exercises-service."""
    target_url = f"{gateway_main.EXERCISES_SERVICE_URL}/exercises/definitions/{exercise_id}/media/image"
    headers = gateway_main._forward_headers(request)
    return await gateway_main._proxy_request(request, target_url, headers)


@exercises_definitions_router.api_route("/{exercise_id}/media/gif", methods=["GET", "HEAD"])
async def get_exercise_definition_media_gif(
    exercise_id: int,
    request: Request,
) -> Response:
    """Publicly proxy exercise animated GIF from exercises-service."""
    target_url = f"{gateway_main.EXERCISES_SERVICE_URL}/exercises/definitions/{exercise_id}/media/gif"
    headers = gateway_main._forward_headers(request)
    return await gateway_main._proxy_request(request, target_url, headers)


@exercises_definitions_router.get("/{exercise_id}")
async def get_exercise_definition(
    exercise_id: int,
    request: Request,
    _user_id: str = Depends(get_authenticated_uid),
) -> Response:
    """Proxy a single exercise definition lookup over HTTP."""
    target_url = f"{gateway_main.EXERCISES_SERVICE_URL}/exercises/definitions/{exercise_id}"
    headers = gateway_main._forward_headers(request)
    return await gateway_main._proxy_request(request, target_url, headers)


@exercises_core_router.api_route("{path:path}", methods=["GET"])
async def proxy_exercises_core(request: Request, path: str = "") -> Response:
    """Fallback HTTP proxy for exercises core endpoints."""
    target_path = validate_proxy_path(path, "/exercises")
    target_url = f"{gateway_main.EXERCISES_SERVICE_URL}{target_path}"
    headers = gateway_main._forward_headers(request)
    return await gateway_main._proxy_request(request, target_url, headers)


@exercises_definitions_router.api_route("{path:path}", methods=["POST", "PUT", "DELETE"])
async def proxy_exercises_definitions_mutations(request: Request, path: str = "") -> Response:
    """Fallback HTTP proxy for exercise definition mutations."""
    target_path = validate_proxy_path(path, "/exercises/definitions")
    target_url = f"{gateway_main.EXERCISES_SERVICE_URL}{target_path}"
    headers = gateway_main._forward_headers(request)
    return await gateway_main._proxy_request(request, target_url, headers)


@exercises_instances_router.api_route("{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_exercises_instances(request: Request, path: str = "") -> Response:
    """Fallback HTTP proxy for exercise instances."""
    target_path = validate_proxy_path(path, "/exercises/instances")
    target_url = f"{gateway_main.EXERCISES_SERVICE_URL}{target_path}"
    headers = gateway_main._forward_headers(request)
    return await gateway_main._proxy_request(request, target_url, headers)
