"""Unit and security tests for messaging webhooks API endpoints."""

from __future__ import annotations

from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
import ssrf_validator
import webhooks
from fastapi.testclient import TestClient
from models import WebhookSubscription
from sqlalchemy.orm import Session
from ssrf_validator import SSRFValidationError
from webhooks import generate_hmac_signature, generate_secret


@pytest.fixture(autouse=True)
def _stub_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub DNS resolution in unit tests so public hostnames resolve without network."""

    async def _fake_resolve(url: str) -> list[str]:
        ssrf_validator.validate_webhook_url_static(url)
        return ["93.184.216.34"]

    monkeypatch.setattr(webhooks, "resolve_and_validate_webhook_url", _fake_resolve)


def test_generate_secret_and_hmac() -> None:
    secret = generate_secret()
    assert len(secret) > 20

    payload = b'{"event":"test"}'
    sig1 = generate_hmac_signature(payload, secret)
    sig2 = generate_hmac_signature(payload, secret)
    assert sig1 == sig2
    assert len(sig1) == 64  # sha256 hex digest length


def test_webhook_endpoints_require_authentication(client: TestClient) -> None:
    """All webhook endpoints must reject requests without X-User-Id with 401."""
    sub_id = str(uuid4())

    assert (
        client.post(
            "/messaging/webhooks/subscriptions",
            json={"target_url": "https://secure.example.com/webhook", "events": ["message.created"]},
        ).status_code
        == 401
    )
    assert client.get("/messaging/webhooks/subscriptions").status_code == 401
    assert client.get(f"/messaging/webhooks/subscriptions/{sub_id}").status_code == 401
    assert client.delete(f"/messaging/webhooks/subscriptions/{sub_id}").status_code == 401
    assert (
        client.post(
            "/messaging/webhooks/test-delivery",
            json={"subscription_id": sub_id},
        ).status_code
        == 401
    )


def test_create_webhook_subscription_requires_https(client: TestClient) -> None:
    payload = {
        "target_url": "http://insecure.com/webhook",
        "events": ["message.created"],
    }
    resp = client.post(
        "/messaging/webhooks/subscriptions",
        json=payload,
        headers={"X-User-Id": "user-a"},
    )
    assert resp.status_code == 422


def test_create_webhook_returns_secret_once_and_hides_in_get(
    client: TestClient,
    db_session: Session,
) -> None:
    payload = {
        "target_url": "https://secure.example.com/webhook",
        "events": ["message.created", "channel.created"],
    }

    create_resp = client.post(
        "/messaging/webhooks/subscriptions",
        json=payload,
        headers={"X-User-Id": "user-a"},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["target_url"] == "https://secure.example.com/webhook"
    assert created["owner_id"] == "user-a"
    assert created["service"] == "messaging"
    assert created["has_secret"] is True
    assert "secret" in created and len(created["secret"]) > 20

    # GET list hides secret
    list_resp = client.get("/messaging/webhooks/subscriptions", headers={"X-User-Id": "user-a"})
    assert list_resp.status_code == 200
    list_data = list_resp.json()
    assert list_data["total"] == 1
    assert "secret" not in list_data["subscriptions"][0]
    assert list_data["subscriptions"][0]["has_secret"] is True

    # GET by id hides secret
    get_resp = client.get(
        f"/messaging/webhooks/subscriptions/{created['id']}",
        headers={"X-User-Id": "user-a"},
    )
    assert get_resp.status_code == 200
    get_data = get_resp.json()
    assert "secret" not in get_data
    assert get_data["has_secret"] is True


def test_webhook_subscription_owner_isolation_and_ownerless_hidden(
    client: TestClient,
    db_session: Session,
) -> None:
    sub_a = WebhookSubscription(
        id=uuid4(),
        owner_id="user-a",
        service="messaging",
        target_url="https://secure.example.com/a",
        secret="secret-a",
        events=["message.created"],
        filters={},
        active="true",
    )
    sub_ownerless = WebhookSubscription(
        id=uuid4(),
        owner_id=None,
        service="messaging",
        target_url="https://secure.example.com/legacy",
        secret="secret-legacy",
        events=["message.created"],
        filters={},
        active="true",
    )
    db_session.add_all([sub_a, sub_ownerless])
    db_session.commit()

    # User B sees neither user A's nor legacy ownerless subscriptions
    resp_list_b = client.get("/messaging/webhooks/subscriptions", headers={"X-User-Id": "user-b"})
    assert resp_list_b.status_code == 200
    assert resp_list_b.json()["total"] == 0

    for target_id in (sub_a.id, sub_ownerless.id):
        assert (
            client.get(
                f"/messaging/webhooks/subscriptions/{target_id}",
                headers={"X-User-Id": "user-b"},
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/messaging/webhooks/subscriptions/{target_id}",
                headers={"X-User-Id": "user-b"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/messaging/webhooks/test-delivery",
                json={"subscription_id": str(target_id)},
                headers={"X-User-Id": "user-b"},
            ).status_code
            == 404
        )

    # User A sees only their own subscription
    resp_list_a = client.get("/messaging/webhooks/subscriptions", headers={"X-User-Id": "user-a"})
    assert resp_list_a.status_code == 200
    assert resp_list_a.json()["total"] == 1
    assert resp_list_a.json()["subscriptions"][0]["id"] == str(sub_a.id)


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://127.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/internal",
        "https://192.168.1.10/hook",
        "https://[::ffff:127.0.0.1]/hook",
        "https://localhost/hook",
        "https://user:pass@example.com/hook",
        "https://example.com:8443/hook",
    ],
)
def test_create_webhook_blocks_ssrf_static_urls(client: TestClient, bad_url: str) -> None:
    resp = client.post(
        "/messaging/webhooks/subscriptions",
        json={"target_url": bad_url, "events": ["message.created"]},
        headers={"X-User-Id": "user-a"},
    )
    assert resp.status_code == 422


def test_create_webhook_blocks_dns_resolving_to_private_ip(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _reject_dns(url: str) -> list[str]:
        raise SSRFValidationError("Target URL resolves to a disallowed IP address")

    monkeypatch.setattr(webhooks, "resolve_and_validate_webhook_url", _reject_dns)

    resp = client.post(
        "/messaging/webhooks/subscriptions",
        json={"target_url": "https://internal.corp.example/hook", "events": ["message.created"]},
        headers={"X-User-Id": "user-a"},
    )
    assert resp.status_code == 422


def test_test_delivery_blocks_dns_rebinding_without_connecting(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sub = WebhookSubscription(
        id=uuid4(),
        owner_id="user-a",
        service="messaging",
        target_url="https://rebind.example.com/hook",
        secret="secret-a",
        events=["message.created"],
        filters={},
        active="true",
    )
    db_session.add(sub)
    db_session.commit()

    async def _rebind_to_loopback(url: str) -> list[str]:
        raise SSRFValidationError("Target URL resolves to a disallowed IP address")

    client_called = False

    def _fail_if_called(*_args, **_kwargs):
        nonlocal client_called
        client_called = True
        raise AssertionError("HTTP client must not be invoked on SSRF block")

    monkeypatch.setattr(webhooks, "resolve_and_validate_webhook_url", _rebind_to_loopback)
    monkeypatch.setattr(webhooks, "create_ssrf_safe_async_client", _fail_if_called)

    resp = client.post(
        "/messaging/webhooks/test-delivery",
        json={"subscription_id": str(sub.id)},
        headers={"X-User-Id": "user-a"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "failed"
    assert data["message"] == "Test webhook delivery failed"
    assert client_called is False


def test_test_delivery_blocks_redirect_and_sanitizes_network_error(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sub = WebhookSubscription(
        id=uuid4(),
        owner_id="user-a",
        service="messaging",
        target_url="https://secure.example.com/hook",
        secret="secret-a",
        events=["message.created"],
        filters={},
        active="true",
    )
    db_session.add(sub)
    db_session.commit()

    # 1. 3xx redirect must fail without following
    class _RedirectClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        @asynccontextmanager
        async def stream(self, method: str, url: str, **kwargs):
            yield httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    monkeypatch.setattr(webhooks, "create_ssrf_safe_async_client", lambda timeout=10.0: _RedirectClient())

    resp_redir = client.post(
        "/messaging/webhooks/test-delivery",
        json={"subscription_id": str(sub.id)},
        headers={"X-User-Id": "user-a"},
    )
    assert resp_redir.status_code == 200
    assert resp_redir.json()["status"] == "failed"
    assert "redirect" in resp_redir.json()["message"].lower()

    # 2. Network error must NOT leak raw exception string
    class _FailingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        @asynccontextmanager
        async def stream(self, method: str, url: str, **kwargs):
            raise httpx.ConnectError("secret-internal-host:5432 connection refused")
            yield  # pragma: no cover

    monkeypatch.setattr(webhooks, "create_ssrf_safe_async_client", lambda timeout=10.0: _FailingClient())

    resp_err = client.post(
        "/messaging/webhooks/test-delivery",
        json={"subscription_id": str(sub.id)},
        headers={"X-User-Id": "user-a"},
    )
    assert resp_err.status_code == 200
    err_data = resp_err.json()
    assert err_data["status"] == "failed"
    assert err_data["message"] == "Test webhook delivery failed"
    assert "secret-internal-host" not in err_data["message"]
