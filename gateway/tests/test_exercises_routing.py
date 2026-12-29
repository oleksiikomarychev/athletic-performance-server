"""Tests for gateway pooled HTTP client and exercises HTTP/media routing."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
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

_FULL_EXERCISE_PAYLOAD: dict[str, Any] = {
    "id": 15,
    "name": "Barbell Bench Press",
    "muscle_group": "Chest",
    "equipment": "barbell",
    "equipment_detail": "barbell",
    "catalog_tier": "core",
    "target_muscles": ["pectoralis_major_sternal"],
    "synergist_muscles": ["anterior_deltoid", "triceps_brachii"],
    "movement_type": "compound",
    "region": "upper",
    "root_exercise_id": None,
    "name_i18n": {"en": "Barbell Bench Press", "uk": "Жим штанги лежачи"},
    "aliases": ["Flat Bench Press"],
    "instructions": {
        "en": "Lower the bar to mid-chest and press back up.",
        "uk": "Опустіть штангу до середини грудей і вижміть угору.",
    },
    "instruction_steps": {
        "en": ["Set your arch and grip the bar.", "Lower with control and press."],
        "uk": ["Займіть положення на лаві.", "Контрольовано опустіть і вижміть."],
    },
    "image_url": "/exercises/definitions/15/media/image",
    "gif_url": "/exercises/definitions/15/media/gif",
    "attribution": "© Gym visual — https://gymvisual.com/",
}


class _PooledFakeAsyncClient:
    """Fake pooled httpx.AsyncClient tracking construction, reuse, and shutdown."""

    def __init__(
        self,
        responder: Callable[[str, str, dict[str, Any]], httpx.Response],
        calls: list[dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        self._responder = responder
        self._calls = calls
        self.init_kwargs = kwargs
        self.is_closed = False
        self.aclose_count = 0

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        assert not self.is_closed, "Shared proxy client was used after being closed"
        self._calls.append(
            {
                "client_id": id(self),
                "method": method,
                "url": url,
                "kwargs": kwargs,
            }
        )
        return self._responder(method, url, kwargs)

    async def aclose(self) -> None:
        self.is_closed = True
        self.aclose_count += 1


def _make_starlette_request(
    method: str = "GET",
    path: str = "/api/v1/exercises/definitions/15",
    query_string: bytes = b"",
    body: bytes = b"",
) -> Request:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string,
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    sent = False

    async def _receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request(scope, receive=_receive)


@pytest.fixture(autouse=True)
async def _reset_shared_proxy_client():
    await gateway_main.close_proxy_http_client()
    yield
    await gateway_main.close_proxy_http_client()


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
    monkeypatch.setattr(gateway_main, "EXERCISES_SERVICE_URL", "http://exercises-service:8000")


# ---------------------------------------------------------------------------
# 4.1: Shared pooled httpx.AsyncClient reuse and lifespan lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_shared_proxy_client_is_reused_and_closed_in_lifespan(monkeypatch: pytest.MonkeyPatch):
    created_clients: list[_PooledFakeAsyncClient] = []
    calls: list[dict[str, Any]] = []

    def _responder(_method: str, _url: str, _kwargs: dict[str, Any]) -> httpx.Response:
        return httpx.Response(
            200,
            json={"ok": True},
            headers={
                "Content-Type": "application/json",
                "Cache-Control": "public, max-age=60",
                "ETag": '"abc123"',
                "X-Custom-Trace": "trace-42",
                "Connection": "keep-alive, X-Hop-Secret",
                "Keep-Alive": "timeout=5",
                "Transfer-Encoding": "chunked",
                "X-Hop-Secret": "should-be-stripped",
            },
        )

    def _fake_async_client(**kwargs: Any) -> _PooledFakeAsyncClient:
        client = _PooledFakeAsyncClient(_responder, calls, **kwargs)
        created_clients.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", _fake_async_client)
    monkeypatch.setenv("FETCH_OPENAPI_ON_STARTUP", "false")

    async with gateway_main.lifespan(gateway_main.app):
        assert len(created_clients) == 1
        pooled_client = created_clients[0]
        assert pooled_client.init_kwargs["follow_redirects"] is False
        limits: httpx.Limits = pooled_client.init_kwargs["limits"]
        assert limits.max_connections == 100
        assert limits.max_keepalive_connections == 30
        assert limits.keepalive_expiry == 30.0
        timeout: httpx.Timeout = pooled_client.init_kwargs["timeout"]
        assert timeout.connect == gateway_main._DEFAULT_CONNECT_TIMEOUT
        assert timeout.read == gateway_main._DEFAULT_PROXY_TIMEOUT

        req1 = _make_starlette_request()
        req2 = _make_starlette_request()
        resp1 = await gateway_main._proxy_request(req1, "http://exercises-service:8000/exercises/definitions/15", {})
        resp2 = await gateway_main._proxy_request(
            req2,
            "http://exercises-service:8000/exercises/definitions/35",
            {},
            timeout=12.5,
        )

        assert resp1.status_code == 200
        assert resp2.status_code == 200
        assert len(created_clients) == 1
        assert len(calls) == 2
        assert calls[0]["client_id"] == calls[1]["client_id"] == id(pooled_client)
        assert "timeout" not in calls[0]["kwargs"]
        assert calls[1]["kwargs"]["timeout"] == 12.5

        # Preserves application/caching headers while stripping hop-by-hop headers.
        assert resp1.headers["content-type"] == "application/json"
        assert resp1.headers["cache-control"] == "public, max-age=60"
        assert resp1.headers["etag"] == '"abc123"'
        assert resp1.headers["x-custom-trace"] == "trace-42"
        assert "connection" not in resp1.headers
        assert "keep-alive" not in resp1.headers
        assert "transfer-encoding" not in resp1.headers
        assert "x-hop-secret" not in resp1.headers

    assert pooled_client.is_closed is True
    assert pooled_client.aclose_count == 1
    assert gateway_main._proxy_http_client is None


@pytest.mark.asyncio
async def test_get_proxy_http_client_lazy_init_outside_lifespan_and_after_close(monkeypatch: pytest.MonkeyPatch):
    created_clients: list[_PooledFakeAsyncClient] = []
    calls: list[dict[str, Any]] = []

    def _fake_async_client(**kwargs: Any) -> _PooledFakeAsyncClient:
        client = _PooledFakeAsyncClient(lambda _m, _u, _k: httpx.Response(200), calls, **kwargs)
        created_clients.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", _fake_async_client)

    client_a = gateway_main.get_proxy_http_client()
    client_b = gateway_main.get_proxy_http_client()
    assert client_a is client_b
    assert len(created_clients) == 1

    await client_a.aclose()
    client_c = gateway_main.get_proxy_http_client()
    assert client_c is not client_a
    assert len(created_clients) == 2


# ---------------------------------------------------------------------------
# 4.2: GET /api/v1/exercises/definitions/{id} and GET /api/v1/exercises/definitions/
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_exercise_definition_by_id_proxies_via_http_not_grpc_and_preserves_metadata_and_404(
    auth_as_user_a,
    monkeypatch: pytest.MonkeyPatch,
):
    orig_async_client = httpx.AsyncClient
    calls: list[dict[str, Any]] = []

    async def _fail_if_grpc_called():
        raise AssertionError("gRPC ExercisesService must not be called for GET /exercises/definitions/{id}")

    monkeypatch.setattr(grpc_clients.grpc_client_manager, "get_exercises_stub", _fail_if_grpc_called)

    def _responder(_method: str, url: str, _kwargs: dict[str, Any]) -> httpx.Response:
        if url.endswith("/exercises/definitions/15"):
            return httpx.Response(200, json=_FULL_EXERCISE_PAYLOAD)
        if url.endswith("/exercises/definitions/999999"):
            return httpx.Response(404, json={"detail": "Exercise definition not found"})
        raise AssertionError(f"Unexpected upstream URL: {url}")

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _PooledFakeAsyncClient(_responder, calls, **kwargs))

    transport = httpx.ASGITransport(app=gateway_main.app)
    async with orig_async_client(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated request must still be rejected.
        unauth_resp = await client.get("/api/v1/exercises/definitions/15")
        assert unauth_resp.status_code == 401

        resp = await client.get(
            "/api/v1/exercises/definitions/15",
            headers={
                "Authorization": "Bearer valid-token",
                "X-User-Id": "spoofed-user",
                "X-Internal-Secret": "forged-secret",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body == _FULL_EXERCISE_PAYLOAD
        for expected_field in (
            "target_muscles",
            "synergist_muscles",
            "movement_type",
            "region",
            "root_exercise_id",
            "name_i18n",
            "instructions",
            "instruction_steps",
            "image_url",
            "gif_url",
            "attribution",
        ):
            assert expected_field in body

        not_found = await client.get(
            "/api/v1/exercises/definitions/999999",
            headers={"Authorization": "Bearer valid-token"},
        )
        assert not_found.status_code == 404
        assert not_found.json() == {"detail": "Exercise definition not found"}

    assert len(calls) == 2
    assert calls[0]["url"] == "http://exercises-service:8000/exercises/definitions/15"
    assert calls[1]["url"] == "http://exercises-service:8000/exercises/definitions/999999"
    # Same pooled client instance reused across both requests.
    assert calls[0]["client_id"] == calls[1]["client_id"]
    sent_headers = {k.lower(): v for k, v in calls[0]["kwargs"]["headers"].items()}
    assert sent_headers["x-user-id"] == "user-a"
    assert "authorization" not in sent_headers
    assert "x-internal-secret" not in sent_headers


@pytest.mark.asyncio
async def test_get_exercise_definitions_ids_and_filters_proxy_via_http_and_preserve_400(
    auth_as_user_a,
    monkeypatch: pytest.MonkeyPatch,
):
    orig_async_client = httpx.AsyncClient
    calls: list[dict[str, Any]] = []

    async def _fail_if_grpc_called():
        raise AssertionError("gRPC ExercisesService must not be called for GET /exercises/definitions/")

    monkeypatch.setattr(grpc_clients.grpc_client_manager, "get_exercises_stub", _fail_if_grpc_called)

    second_exercise = {
        **_FULL_EXERCISE_PAYLOAD,
        "id": 35,
        "name": "Back Squat",
        "muscle_group": "Quadriceps",
        "region": "lower",
        "name_i18n": {"en": "Back Squat", "uk": "Присідання зі штангою"},
    }

    def _responder(_method: str, url: str, kwargs: dict[str, Any]) -> httpx.Response:
        assert url == "http://exercises-service:8000/exercises/definitions/"
        params = kwargs.get("params") or []
        if ("ids", "15,abc") in params:
            return httpx.Response(
                400,
                json={"detail": "Invalid ID format: 'abc'. All IDs must be valid integers."},
            )
        if ("ids", "15,35") in params:
            return httpx.Response(200, json=[_FULL_EXERCISE_PAYLOAD, second_exercise])
        return httpx.Response(200, json=[_FULL_EXERCISE_PAYLOAD])

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _PooledFakeAsyncClient(_responder, calls, **kwargs))

    transport = httpx.ASGITransport(app=gateway_main.app)
    async with orig_async_client(transport=transport, base_url="http://testserver") as client:
        unauth_resp = await client.get("/api/v1/exercises/definitions/?ids=15,35")
        assert unauth_resp.status_code == 401

        ids_resp = await client.get(
            "/api/v1/exercises/definitions/?ids=15,35&include_instructions=true",
            headers={"Authorization": "Bearer valid-token"},
        )
        assert ids_resp.status_code == 200
        ids_body = ids_resp.json()
        assert len(ids_body) == 2
        assert ids_body[0]["name_i18n"]["uk"] == "Жим штанги лежачи"
        assert ids_body[0]["instructions"]["en"] == _FULL_EXERCISE_PAYLOAD["instructions"]["en"]
        assert ids_body[1]["id"] == 35

        bad_ids_resp = await client.get(
            "/api/v1/exercises/definitions/?ids=15,abc",
            headers={"Authorization": "Bearer valid-token"},
        )
        assert bad_ids_resp.status_code == 400
        assert "Invalid ID format" in bad_ids_resp.json()["detail"]

        list_resp = await client.get(
            "/api/v1/exercises/definitions/?equipment=barbell&equipment=dumbbells&catalog_tier=core&search=жим",
            headers={"Authorization": "Bearer valid-token"},
        )
        assert list_resp.status_code == 200
        assert list_resp.json() == [_FULL_EXERCISE_PAYLOAD]

    assert len(calls) == 3
    assert calls[0]["kwargs"]["params"] == [("ids", "15,35"), ("include_instructions", "true")]
    assert calls[1]["kwargs"]["params"] == [("ids", "15,abc")]
    assert calls[2]["kwargs"]["params"] == [
        ("equipment", "barbell"),
        ("equipment", "dumbbells"),
        ("catalog_tier", "core"),
        ("search", "жим"),
    ]
    assert len({call["client_id"] for call in calls}) == 1


# ---------------------------------------------------------------------------
# 4.3: Public media routes /media/image and /media/gif
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_public_exercise_media_routes_proxy_without_auth_and_preserve_headers_and_404(
    auth_as_user_a,
    monkeypatch: pytest.MonkeyPatch,
):
    orig_async_client = httpx.AsyncClient
    calls: list[dict[str, Any]] = []
    jpeg_bytes = b"\xff\xd8\xff\xe0fake-jpeg-payload"
    gif_bytes = b"GIF89afake-gif-payload"

    def _responder(method: str, url: str, _kwargs: dict[str, Any]) -> httpx.Response:
        if url == "http://exercises-service:8000/exercises/definitions/15/media/image":
            return httpx.Response(
                200,
                content=b"" if method == "HEAD" else jpeg_bytes,
                headers={
                    "Content-Type": "image/jpeg",
                    "Cache-Control": "public, max-age=86400",
                    "ETag": '"img-etag-15"',
                    "Content-Length": str(len(jpeg_bytes)),
                },
            )
        if url == "http://exercises-service:8000/exercises/definitions/15/media/gif":
            return httpx.Response(
                200,
                content=b"" if method == "HEAD" else gif_bytes,
                headers={
                    "Content-Type": "image/gif",
                    "Cache-Control": "public, max-age=86400",
                    "ETag": '"gif-etag-15"',
                    "Content-Length": str(len(gif_bytes)),
                },
            )
        if url.endswith(("/exercises/definitions/999999/media/image", "/exercises/definitions/999999/media/gif")):
            return httpx.Response(
                404,
                json={"detail": "Exercise media not found"},
                headers={"Content-Type": "application/json"},
            )
        raise AssertionError(f"Unexpected upstream media URL: {url}")

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _PooledFakeAsyncClient(_responder, calls, **kwargs))

    transport = httpx.ASGITransport(app=gateway_main.app)
    async with orig_async_client(transport=transport, base_url="http://testserver") as client:
        # GET /media/image without Authorization
        img_resp = await client.get("/api/v1/exercises/definitions/15/media/image")
        assert img_resp.status_code == 200
        assert img_resp.content == jpeg_bytes
        assert img_resp.headers["content-type"] == "image/jpeg"
        assert img_resp.headers["cache-control"] == "public, max-age=86400"
        assert img_resp.headers["etag"] == '"img-etag-15"'

        # GET /media/gif without Authorization
        gif_resp = await client.get("/api/v1/exercises/definitions/15/media/gif")
        assert gif_resp.status_code == 200
        assert gif_resp.content == gif_bytes
        assert gif_resp.headers["content-type"] == "image/gif"
        assert gif_resp.headers["cache-control"] == "public, max-age=86400"
        assert gif_resp.headers["etag"] == '"gif-etag-15"'

        # HEAD /media/image without Authorization
        head_resp = await client.head("/api/v1/exercises/definitions/15/media/image")
        assert head_resp.status_code == 200
        assert head_resp.content == b""
        assert head_resp.headers["content-type"] == "image/jpeg"
        assert head_resp.headers["cache-control"] == "public, max-age=86400"
        assert head_resp.headers["etag"] == '"img-etag-15"'

        # Missing image & gif return 404 without Cache-Control
        missing_img = await client.get("/api/v1/exercises/definitions/999999/media/image")
        assert missing_img.status_code == 404
        assert "cache-control" not in missing_img.headers

        missing_gif = await client.get("/api/v1/exercises/definitions/999999/media/gif")
        assert missing_gif.status_code == 404
        assert "cache-control" not in missing_gif.headers

    assert len(calls) == 5
    # All media proxy requests reuse the same pooled AsyncClient instance.
    assert len({call["client_id"] for call in calls}) == 1
    assert calls[2]["method"] == "HEAD"
