from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import Response
from fastapi.testclient import TestClient

_GATEWAY_ROOT = Path(__file__).resolve().parents[1]
_PROTO_GEN = _GATEWAY_ROOT / "proto_gen"
for _p in (str(_PROTO_GEN), str(_GATEWAY_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common_pb2  # noqa: E402, F401

from gateway_app import main as gateway_main  # noqa: E402


def test_revenuecat_webhook_is_public_and_forwards_authorization():
    assert "/api/v1/subscriptions/webhooks/revenuecat" in gateway_main._PUBLIC_PATHS

    captured: dict[str, object] = {}

    async def _fake_proxy(request, target_url, headers):
        captured["target_url"] = target_url
        captured["headers"] = dict(headers)
        return Response(content=b'{"status":"ok"}', status_code=200, media_type="application/json")

    with (
        patch.object(gateway_main, "ACCOUNTS_SERVICE_URL", "http://accounts-service:8007"),
        patch.object(gateway_main, "_proxy_request", side_effect=_fake_proxy),
        patch.object(gateway_main, "_get_rate_limit_redis", new=AsyncMock(return_value=None)),
    ):
        client = TestClient(gateway_main.app)
        resp = client.post(
            "/api/v1/subscriptions/webhooks/revenuecat",
            headers={"Authorization": "Bearer rc_webhook_secret_xyz"},
            json={"event": {"id": "ev1", "type": "TEST"}},
        )
        assert resp.status_code == 200
        assert captured["target_url"] == "http://accounts-service:8007/subscriptions/webhooks/revenuecat"
        assert captured["headers"]["Authorization"] == "Bearer rc_webhook_secret_xyz"
