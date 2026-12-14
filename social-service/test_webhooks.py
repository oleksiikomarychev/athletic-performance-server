"""Tests for social-service webhook subscription API, isolation, secret protection, and SSRF."""

from __future__ import annotations

from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
import ssrf_validator
import webhooks
from database import Base, get_db
from fastapi.testclient import TestClient
from main import app
from models import WebhookSubscription
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from ssrf_validator import SSRFValidationError

# Create test database
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_database(monkeypatch: pytest.MonkeyPatch):
    """Create tables before each test, stub public DNS, and drop tables after."""
    app.dependency_overrides[get_db] = override_get_db
    Base.metadata.create_all(bind=engine)

    async def _fake_resolve(url: str) -> list[str]:
        ssrf_validator.validate_webhook_url_static(url)
        return ["93.184.216.34"]

    monkeypatch.setattr(webhooks, "resolve_and_validate_webhook_url", _fake_resolve)

    yield
    Base.metadata.drop_all(bind=engine)
    app.dependency_overrides.pop(get_db, None)


def test_webhook_endpoints_require_authentication():
    """All webhook endpoints must reject requests without X-User-Id with 401."""
    sub_id = str(uuid4())
    assert (
        client.post(
            "/social/webhooks/subscriptions",
            json={"target_url": "https://example.com/webhook", "events": ["post.created"]},
        ).status_code
        == 401
    )
    assert client.get("/social/webhooks/subscriptions").status_code == 401
    assert client.get(f"/social/webhooks/subscriptions/{sub_id}").status_code == 401
    assert client.delete(f"/social/webhooks/subscriptions/{sub_id}").status_code == 401
    assert (
        client.post(
            "/social/webhooks/test-delivery",
            json={"subscription_id": sub_id},
        ).status_code
        == 401
    )


def test_create_webhook_subscription_returns_secret_once_and_hides_in_get():
    """POST returns secret once; subsequent GET list and GET by id omit secret."""
    response = client.post(
        "/social/webhooks/subscriptions",
        json={
            "target_url": "https://example.com/webhook",
            "events": ["post.created", "comment.created"],
            "filters": {"scope": ["public"]},
        },
        headers={"X-User-Id": "test-user-123"},
    )

    assert response.status_code == 201
    data = response.json()
    assert data["service"] == "social"
    assert data["owner_id"] == "test-user-123"
    assert data["target_url"] == "https://example.com/webhook"
    assert data["events"] == ["post.created", "comment.created"]
    assert data["filters"] == {"scope": ["public"]}
    assert data["active"] == "true"
    assert data["has_secret"] is True
    assert "secret" in data
    assert len(data["secret"]) > 0

    sub_id = data["id"]

    # GET list omits secret
    list_resp = client.get("/social/webhooks/subscriptions", headers={"X-User-Id": "test-user-123"})
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1
    assert "secret" not in list_resp.json()["subscriptions"][0]
    assert list_resp.json()["subscriptions"][0]["has_secret"] is True

    # GET single omits secret
    get_resp = client.get(f"/social/webhooks/subscriptions/{sub_id}", headers={"X-User-Id": "test-user-123"})
    assert get_resp.status_code == 200
    assert "secret" not in get_resp.json()
    assert get_resp.json()["has_secret"] is True


def test_owner_isolation_and_ownerless_subscriptions():
    """User B cannot read, delete, or test-deliver User A's or legacy ownerless subscriptions."""
    create_resp = client.post(
        "/social/webhooks/subscriptions",
        json={"target_url": "https://example.com/webhook-a", "events": ["post.created"]},
        headers={"X-User-Id": "user-a"},
    )
    sub_a_id = create_resp.json()["id"]

    # Insert a legacy ownerless subscription directly in DB
    db = TestingSessionLocal()
    try:
        legacy_sub = WebhookSubscription(
            id=uuid4(),
            owner_id=None,
            service="social",
            target_url="https://example.com/legacy",
            secret="legacy-secret",
            events=["post.created"],
            filters={},
            active="true",
        )
        db.add(legacy_sub)
        db.commit()
        legacy_id = str(legacy_sub.id)
    finally:
        db.close()

    # User B sees empty list
    list_b = client.get("/social/webhooks/subscriptions", headers={"X-User-Id": "user-b"})
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 0

    for target_id in (sub_a_id, legacy_id):
        assert (
            client.get(f"/social/webhooks/subscriptions/{target_id}", headers={"X-User-Id": "user-b"}).status_code
            == 404
        )
        assert (
            client.delete(f"/social/webhooks/subscriptions/{target_id}", headers={"X-User-Id": "user-b"}).status_code
            == 404
        )
        assert (
            client.post(
                "/social/webhooks/test-delivery",
                json={"subscription_id": target_id},
                headers={"X-User-Id": "user-b"},
            ).status_code
            == 404
        )


def test_create_webhook_subscription_requires_https():
    """Test that webhook subscription requires HTTPS URL."""
    response = client.post(
        "/social/webhooks/subscriptions",
        json={"target_url": "http://example.com/webhook", "events": ["post.created"]},
        headers={"X-User-Id": "test-user-123"},
    )
    assert response.status_code == 422
    assert "https" in response.text.lower()


def test_create_webhook_subscription_requires_events():
    """Test that webhook subscription requires at least one event."""
    response = client.post(
        "/social/webhooks/subscriptions",
        json={"target_url": "https://example.com/webhook", "events": []},
        headers={"X-User-Id": "test-user-123"},
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://127.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/hook",
        "https://172.16.0.5/hook",
        "https://192.168.0.1/hook",
        "https://[::ffff:127.0.0.1]/hook",
        "https://localhost/hook",
        "https://user:pass@example.com/hook",
        "https://example.com:8443/hook",
    ],
)
def test_create_webhook_blocks_ssrf_urls(bad_url: str):
    """Creating a subscription pointing to internal/metadata/non-443/userinfo URLs must fail."""
    response = client.post(
        "/social/webhooks/subscriptions",
        json={"target_url": bad_url, "events": ["post.created"]},
        headers={"X-User-Id": "test-user-123"},
    )
    assert response.status_code == 422


def test_create_webhook_blocks_private_dns_resolution(monkeypatch: pytest.MonkeyPatch):
    """Hostname resolving to a private IP must be rejected at creation time."""

    async def _reject_dns(url: str) -> list[str]:
        raise SSRFValidationError("Target URL resolves to a disallowed IP address")

    monkeypatch.setattr(webhooks, "resolve_and_validate_webhook_url", _reject_dns)

    response = client.post(
        "/social/webhooks/subscriptions",
        json={"target_url": "https://internal.service.local/hook", "events": ["post.created"]},
        headers={"X-User-Id": "test-user-123"},
    )
    assert response.status_code == 422


def test_delete_webhook_subscription():
    """Test deleting own webhook subscription."""
    create_response = client.post(
        "/social/webhooks/subscriptions",
        json={"target_url": "https://example.com/webhook", "events": ["post.created"]},
        headers={"X-User-Id": "test-user-123"},
    )
    subscription_id = create_response.json()["id"]

    response = client.delete(
        f"/social/webhooks/subscriptions/{subscription_id}",
        headers={"X-User-Id": "test-user-123"},
    )
    assert response.status_code == 204

    get_response = client.get(
        f"/social/webhooks/subscriptions/{subscription_id}",
        headers={"X-User-Id": "test-user-123"},
    )
    assert get_response.status_code == 404


def test_test_delivery_blocks_dns_rebinding_redirect_and_sanitizes_errors(monkeypatch: pytest.MonkeyPatch):
    """Test delivery must block DNS rebinding, reject 3xx redirects, and never leak str(e)."""
    create_resp = client.post(
        "/social/webhooks/subscriptions",
        json={"target_url": "https://rebind.example.com/webhook", "events": ["post.created"]},
        headers={"X-User-Id": "test-user-123"},
    )
    sub_id = create_resp.json()["id"]

    # 1. DNS rebinding to loopback -> blocked without connecting
    async def _rebind_fail(url: str) -> list[str]:
        raise SSRFValidationError("Target URL resolves to a disallowed IP address")

    client_called = False

    def _no_connect(*_args, **_kwargs):
        nonlocal client_called
        client_called = True
        raise AssertionError("Must not connect on DNS rebinding")

    monkeypatch.setattr(webhooks, "resolve_and_validate_webhook_url", _rebind_fail)
    monkeypatch.setattr(webhooks, "create_ssrf_safe_async_client", _no_connect)

    resp_rebind = client.post(
        "/social/webhooks/test-delivery",
        json={"subscription_id": sub_id},
        headers={"X-User-Id": "test-user-123"},
    )
    assert resp_rebind.status_code == 200
    assert resp_rebind.json()["status"] == "failed"
    assert resp_rebind.json()["message"] == "Test webhook delivery failed"
    assert client_called is False

    # Restore valid DNS for redirect & network error checks
    async def _ok_dns(url: str) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(webhooks, "resolve_and_validate_webhook_url", _ok_dns)

    # 2. 3xx redirect
    class _RedirectClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        @asynccontextmanager
        async def stream(self, method: str, url: str, **kwargs):
            yield httpx.Response(307, headers={"Location": "http://127.0.0.1/admin"})

    monkeypatch.setattr(webhooks, "create_ssrf_safe_async_client", lambda timeout=10.0: _RedirectClient())

    resp_redir = client.post(
        "/social/webhooks/test-delivery",
        json={"subscription_id": sub_id},
        headers={"X-User-Id": "test-user-123"},
    )
    assert resp_redir.status_code == 200
    assert resp_redir.json()["status"] == "failed"
    assert "redirect" in resp_redir.json()["message"].lower()

    # 3. Network error sanitized (no str(e) leaked)
    class _ErrorClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        @asynccontextmanager
        async def stream(self, method: str, url: str, **kwargs):
            raise httpx.ConnectError("internal-redis:6379 refused")
            yield  # pragma: no cover

    monkeypatch.setattr(webhooks, "create_ssrf_safe_async_client", lambda timeout=10.0: _ErrorClient())

    resp_err = client.post(
        "/social/webhooks/test-delivery",
        json={"subscription_id": sub_id},
        headers={"X-User-Id": "test-user-123"},
    )
    assert resp_err.status_code == 200
    assert resp_err.json()["status"] == "failed"
    assert resp_err.json()["message"] == "Test webhook delivery failed"
    assert "internal-redis" not in resp_err.json()["message"]
