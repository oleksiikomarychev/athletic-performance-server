"""Unit and security tests for Webhook Dispatcher service."""

from __future__ import annotations

import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch
from uuid import NAMESPACE_DNS, uuid4, uuid5

import delivery as delivery_module
import httpx
import pytest
import ssrf_validator
from config import Settings
from database import normalize_sync_database_url
from delivery import BLOCKED_TARGET_ERROR, DeliveryResult, WebhookDelivery
from event_processor import EventProcessor
from models import WebhookSubscription
from redis_client import RedisStreamClient
from ssrf_validator import SSRFValidationError, is_global_ip, read_response_capped
from stream_consumer import StreamConsumer
from webhook_manager import WebhookManager


def test_config_settings_defaults_and_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that Settings respects aliases and ignores extra environment variables."""
    monkeypatch.setenv("REDIS_URL", "redis://redis-test:6379")
    monkeypatch.setenv("WEBHOOK_TIMEOUT", "15")
    monkeypatch.setenv("WEBHOOK_MAX_RETRIES", "7")
    monkeypatch.setenv("SOME_UNKNOWN_VAR", "ignored_value")

    s = Settings()
    assert s.redis_url == "redis://redis-test:6379"
    assert s.delivery_timeout == 15
    assert s.max_retries == 7


def test_database_url_normalization() -> None:
    """Test sync PostgreSQL URL normalization."""
    assert (
        normalize_sync_database_url("postgresql://user:pass@host:5432/db")
        == "postgresql+psycopg2://user:pass@host:5432/db"
    )
    assert (
        normalize_sync_database_url("postgresql+asyncpg://user:pass@host:5432/db")
        == "postgresql+psycopg2://user:pass@host:5432/db"
    )
    assert (
        normalize_sync_database_url("postgresql+psycopg2://user:pass@host:5432/db")
        == "postgresql+psycopg2://user:pass@host:5432/db"
    )
    assert normalize_sync_database_url("sqlite:///./test.db") == "sqlite:///./test.db"


def test_hmac_signature_generation() -> None:
    """Test HMAC SHA256 signature calculation matches standard specification."""
    delivery = WebhookDelivery()
    payload = b'{"hello": "world"}'
    secret = "secret-key-123"

    expected = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    assert delivery.generate_signature(payload, secret) == expected


def test_retry_delay_calculation() -> None:
    """Test exponential backoff delays and bounds."""
    delivery = WebhookDelivery()
    assert delivery.get_retry_delay(0) == 60
    assert delivery.get_retry_delay(1) == 300
    assert delivery.get_retry_delay(2) == 900
    assert delivery.get_retry_delay(3) == 3600
    assert delivery.get_retry_delay(4) == 10800
    assert delivery.get_retry_delay(10) == 10800
    assert delivery.get_retry_delay(-1) == 60


def test_should_retry_rules() -> None:
    """Test HTTP status code, redirect, SSRF-block, and network error retry classification."""
    delivery = WebhookDelivery()
    # Network / timeout errors
    assert delivery.should_retry(None, "Timeout") is True
    # SSRF-blocked target must NOT retry
    assert delivery.should_retry(None, BLOCKED_TARGET_ERROR) is False
    # Server errors (5xx)
    assert delivery.should_retry(500, "Internal Server Error") is True
    assert delivery.should_retry(502, "Bad Gateway") is True
    assert delivery.should_retry(503, "Service Unavailable") is True
    # Rate limiting (429)
    assert delivery.should_retry(429, "Too Many Requests") is True
    # Redirects (3xx) should NOT retry
    assert delivery.should_retry(301, "Redirect not allowed: 301") is False
    assert delivery.should_retry(302, "Redirect not allowed: 302") is False
    # Client errors (4xx except 429) should NOT retry
    assert delivery.should_retry(400, "Bad Request") is False
    assert delivery.should_retry(401, "Unauthorized") is False
    assert delivery.should_retry(404, "Not Found") is False
    assert delivery.should_retry(422, "Unprocessable Entity") is False


@pytest.mark.asyncio
async def test_webhook_delivery_success(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test successful webhook delivery returns tuple-compatible DeliveryResult."""
    delivery = WebhookDelivery()
    sub = WebhookSubscription(
        id=uuid4(),
        owner_id="user-1",
        service="social",
        target_url="https://example.com/webhook",
        secret="test-secret",
        events=["post.created"],
    )

    async def _fake_resolve(url: str) -> list[str]:
        return ["93.184.216.34"]

    @asynccontextmanager
    async def _fake_stream(method: str, url: str, **kwargs):
        yield httpx.Response(200, content=b"ok")

    monkeypatch.setattr(delivery_module, "resolve_and_validate_webhook_url", _fake_resolve)
    monkeypatch.setattr(delivery.http_client, "stream", _fake_stream)

    result = await delivery.deliver(sub, {"event_type": "post.created", "post_id": "123"})

    assert result.success is True
    assert result.status_code == 200
    assert result.error_message is None
    success, code, err, del_id = result
    assert success is True
    assert code == 200
    assert err is None
    assert del_id == result.delivery_id


@pytest.mark.asyncio
async def test_webhook_delivery_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test webhook delivery timeout handling."""
    delivery = WebhookDelivery()
    sub = WebhookSubscription(
        id=uuid4(),
        owner_id="user-1",
        service="social",
        target_url="https://example.com/webhook",
        secret="test-secret",
        events=["post.created"],
    )

    async def _fake_resolve(url: str) -> list[str]:
        return ["93.184.216.34"]

    @asynccontextmanager
    async def _timeout_stream(method: str, url: str, **kwargs):
        raise httpx.TimeoutException("Read timeout")
        yield  # pragma: no cover

    monkeypatch.setattr(delivery_module, "resolve_and_validate_webhook_url", _fake_resolve)
    monkeypatch.setattr(delivery.http_client, "stream", _timeout_stream)

    result = await delivery.deliver(sub, {"event_type": "post.created"})

    assert result.success is False
    assert result.status_code is None
    assert result.error_message == "Timeout"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_url",
    [
        "https://127.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/internal",
        "https://192.168.1.5/internal",
        "https://[::ffff:127.0.0.1]/hook",
        "http://example.com/hook",
        "https://example.com:8443/hook",
        "https://user:pass@example.com/hook",
    ],
)
async def test_webhook_delivery_blocks_ssrf_urls_without_http_call(
    bad_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SSRF target URLs must be rejected before any HTTP call is attempted."""
    delivery = WebhookDelivery()
    sub = WebhookSubscription(
        id=uuid4(),
        owner_id="user-1",
        service="social",
        target_url=bad_url,
        secret="test-secret",
        events=["post.created"],
    )

    stream_called = False

    @asynccontextmanager
    async def _fail_stream(*args, **kwargs):
        nonlocal stream_called
        stream_called = True
        yield httpx.Response(200)

    monkeypatch.setattr(delivery.http_client, "stream", _fail_stream)

    result = await delivery.deliver(sub, {"event_type": "post.created"})

    assert result.success is False
    assert result.status_code is None
    assert result.error_message == BLOCKED_TARGET_ERROR
    assert delivery.should_retry(result.status_code, result.error_message) is False
    assert stream_called is False


@pytest.mark.asyncio
async def test_webhook_delivery_blocks_dns_rebinding(monkeypatch: pytest.MonkeyPatch) -> None:
    """When DNS resolves to loopback/private IP at delivery time, delivery is aborted."""
    delivery = WebhookDelivery()
    sub = WebhookSubscription(
        id=uuid4(),
        owner_id="user-1",
        service="social",
        target_url="https://rebind.example.com/hook",
        secret="test-secret",
        events=["post.created"],
    )

    async def _rebind_dns(url: str) -> list[str]:
        raise SSRFValidationError("Target URL resolves to a disallowed IP address")

    stream_called = False

    @asynccontextmanager
    async def _fail_stream(*args, **kwargs):
        nonlocal stream_called
        stream_called = True
        yield httpx.Response(200)

    monkeypatch.setattr(delivery_module, "resolve_and_validate_webhook_url", _rebind_dns)
    monkeypatch.setattr(delivery.http_client, "stream", _fail_stream)

    result = await delivery.deliver(sub, {"event_type": "post.created"})

    assert result.success is False
    assert result.error_message == BLOCKED_TARGET_ERROR
    assert stream_called is False


@pytest.mark.asyncio
async def test_webhook_delivery_rejects_3xx_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    """3xx redirects must not be followed and must fail without retrying."""
    delivery = WebhookDelivery()
    assert delivery.http_client.follow_redirects is False

    sub = WebhookSubscription(
        id=uuid4(),
        owner_id="user-1",
        service="social",
        target_url="https://example.com/hook",
        secret="test-secret",
        events=["post.created"],
    )

    async def _fake_resolve(url: str) -> list[str]:
        return ["93.184.216.34"]

    @asynccontextmanager
    async def _redirect_stream(method: str, url: str, **kwargs):
        yield httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    monkeypatch.setattr(delivery_module, "resolve_and_validate_webhook_url", _fake_resolve)
    monkeypatch.setattr(delivery.http_client, "stream", _redirect_stream)

    result = await delivery.deliver(sub, {"event_type": "post.created"})

    assert result.success is False
    assert result.status_code == 302
    assert "Redirect not allowed" in (result.error_message or "")
    assert delivery.should_retry(result.status_code, result.error_message) is False


@pytest.mark.asyncio
async def test_ssrf_ip_classification_and_response_cap() -> None:
    """Verify IPv4/IPv6/IPv4-mapped SSRF checks and 64KB response body cap."""
    assert is_global_ip("93.184.216.34") is True
    assert is_global_ip("127.0.0.1") is False
    assert is_global_ip("169.254.169.254") is False
    assert is_global_ip("10.0.0.1") is False
    assert is_global_ip("192.168.1.1") is False
    assert is_global_ip("::1") is False
    assert is_global_ip("::ffff:127.0.0.1") is False
    assert is_global_ip("::ffff:169.254.169.254") is False

    oversized = b"x" * (ssrf_validator.MAX_WEBHOOK_RESPONSE_BYTES + 10000)
    resp = httpx.Response(200, content=oversized)
    capped = await read_response_capped(resp)
    assert len(capped) == ssrf_validator.MAX_WEBHOOK_RESPONSE_BYTES


def test_redis_client_unconnected_guard() -> None:
    """Test that RedisStreamClient raises RuntimeError when methods are called before connect()."""
    client = RedisStreamClient()
    with pytest.raises(RuntimeError, match="Redis client is not connected"):
        client.create_consumer_group("stream", "group")

    with pytest.raises(RuntimeError, match="Redis client is not connected"):
        client.read_events({"s": ">"}, "group", "c1")


def test_stream_consumer_parses_unpacked_event_payload() -> None:
    """Test that stream consumer correctly reconstructs payload unpacked by redis_publisher."""
    consumer = StreamConsumer()
    raw_message = {
        "event_id": str(uuid4()),
        "event_type": "post.created",
        "timestamp": datetime.now(UTC).isoformat(),
        "post_id": "p-100",
        "author_id": "a-200",
        "scope": "public",
        "extra_dict": json.dumps({"tags": ["workout", "fitness"]}),
    }

    event = consumer._parse_event("app.social.post.created", "1700000000-0", raw_message)
    assert event is not None
    assert event["service"] == "social"
    assert event["event_type"] == "post.created"
    assert event["payload"]["post_id"] == "p-100"
    assert event["payload"]["author_id"] == "a-200"
    assert event["payload"]["scope"] == "public"
    assert event["payload"]["extra_dict"] == {"tags": ["workout", "fitness"]}


def test_stream_consumer_parses_explicit_nested_payload() -> None:
    """Test that stream consumer supports explicit nested payload string or dict."""
    consumer = StreamConsumer()
    raw_message = {
        "payload": json.dumps({"channel_id": "ch-1", "message_id": "msg-99"}),
    }

    event = consumer._parse_event("app.messaging.message.created", "1700000001-0", raw_message)
    assert event is not None
    assert event["service"] == "messaging"
    assert event["event_type"] == "message.created"
    assert event["payload"]["channel_id"] == "ch-1"
    assert event["payload"]["message_id"] == "msg-99"


def test_stream_consumer_move_to_dlq() -> None:
    """Test moving failed event to Dead Letter Queue."""
    consumer = StreamConsumer()
    event = {
        "stream_name": "app.social.post.created",
        "message_id": "msg-12345",
        "service": "social",
        "event_type": "post.created",
        "payload": {"post_id": "p-1"},
        "retry_count": 5,
        "raw_data": {"post_id": "p-1"},
    }

    with (
        patch("stream_consumer.redis_client.add_to_dlq") as mock_add_dlq,
        patch("stream_consumer.redis_client.acknowledge_event") as mock_ack,
    ):
        mock_add_dlq.return_value = "dlq-msg-1"

        consumer.move_to_dlq(event, "Max retries exceeded")

        mock_add_dlq.assert_called_once()
        args, _ = mock_add_dlq.call_args
        assert args[0] == "app.dlq.social"
        assert args[1]["original_message_id"] == "msg-12345"
        assert args[1]["failure_reason"] == "Max retries exceeded"

        mock_ack.assert_called_once_with(
            stream_name="app.social.post.created",
            group_name="webhook-dispatcher",
            message_id="msg-12345",
        )


def test_webhook_manager_subscription_filtering_and_privacy() -> None:
    """Test webhook subscription filtering, owner_id requirement, private posts, and channel access."""
    wm = WebhookManager()

    # 1. Ownerless subscription (owner_id=None) must NEVER match
    sub_ownerless = WebhookSubscription(
        id=uuid4(),
        owner_id=None,
        service="social",
        target_url="https://example.com/ownerless",
        secret="s0",
        events=["post.created"],
        filters={},
    )
    assert wm._matches_subscription(sub_ownerless, "post.created", {"scope": "public", "author_id": "a1"}) is False

    # 2. Private & followers posts must NOT leak to another user's subscription even with filters={}
    sub_user_b = WebhookSubscription(
        id=uuid4(),
        owner_id="user-b",
        service="social",
        target_url="https://example.com/b",
        secret="sb",
        events=["post.created"],
        filters={},
    )
    assert wm._matches_subscription(sub_user_b, "post.created", {"scope": "public", "author_id": "user-a"}) is True
    assert wm._matches_subscription(sub_user_b, "post.created", {"scope": "private", "author_id": "user-a"}) is False
    assert wm._matches_subscription(sub_user_b, "post.created", {"scope": "followers", "author_id": "user-a"}) is False

    # 3. Author's own subscription receives their own private post (both raw UID and normalized UUID5)
    author_uuid = str(uuid5(NAMESPACE_DNS, "firebase:user-a"))
    sub_user_a = WebhookSubscription(
        id=uuid4(),
        owner_id="user-a",
        service="social",
        target_url="https://example.com/a",
        secret="sa",
        events=["post.created"],
        filters={},
    )
    assert wm._matches_subscription(sub_user_a, "post.created", {"scope": "private", "author_id": "user-a"}) is True
    assert wm._matches_subscription(sub_user_a, "post.created", {"scope": "private", "author_id": author_uuid}) is True

    # 4. Author filter on public posts
    sub_author = WebhookSubscription(
        id=uuid4(),
        owner_id="user-b",
        service="social",
        target_url="https://example.com/2",
        secret="s2",
        events=["post.created"],
        filters={"authors": ["author-123", "author-456"]},
    )
    assert wm._matches_subscription(sub_author, "post.created", {"scope": "public", "author_id": "author-123"}) is True
    assert wm._matches_subscription(sub_author, "post.created", {"scope": "public", "author_id": "unknown"}) is False

    # 5. Messaging events: foreign channel blocked; member / sender allowed
    chan_id = str(uuid4())
    sub_msg_outsider = WebhookSubscription(
        id=uuid4(),
        owner_id="outsider-user",
        service="messaging",
        target_url="https://example.com/3",
        secret="s3",
        events=["message.created", "channel.created"],
        filters={"channels": [chan_id]},
    )
    with patch.object(wm, "_is_channel_member", return_value=False):
        assert (
            wm._matches_subscription(
                sub_msg_outsider,
                "message.created",
                {"channel_id": chan_id, "sender_id": "alice"},
            )
            is False
        )
        assert (
            wm._matches_subscription(
                sub_msg_outsider,
                "channel.created",
                {"channel_id": chan_id, "members": ["alice", "bob"]},
            )
            is False
        )

    sub_msg_member = WebhookSubscription(
        id=uuid4(),
        owner_id="bob",
        service="messaging",
        target_url="https://example.com/bob",
        secret="sbob",
        events=["message.created", "channel.created"],
        filters={"channels": [chan_id]},
    )
    assert (
        wm._matches_subscription(
            sub_msg_member,
            "channel.created",
            {"channel_id": chan_id, "members": ["alice", "bob"]},
        )
        is True
    )
    with patch.object(wm, "_is_channel_member", return_value=True):
        assert (
            wm._matches_subscription(
                sub_msg_member,
                "message.created",
                {"channel_id": chan_id, "sender_id": "alice"},
            )
            is True
        )


def test_webhook_manager_cache_invalidation() -> None:
    """Test invalidation of cached webhook subscriptions."""
    wm = WebhookManager()
    wm._subscription_cache["subscriptions_social"] = [MagicMock()]
    wm._cache_timestamp = datetime.now(UTC)

    assert len(wm._subscription_cache) > 0
    wm.invalidate_cache()
    assert len(wm._subscription_cache) == 0
    assert wm._cache_timestamp is None


@pytest.mark.asyncio
async def test_event_processor_multi_subscription_tracking() -> None:
    """Test that event processor only acknowledges event when ALL subscriptions have completed."""
    processor = EventProcessor()

    sub1 = WebhookSubscription(
        id=uuid4(),
        owner_id="user-1",
        service="social",
        target_url="https://example.com/sub1",
        secret="sec1",
        events=["post.created"],
        filters={},
    )
    sub2 = WebhookSubscription(
        id=uuid4(),
        owner_id="user-2",
        service="social",
        target_url="https://example.com/sub2",
        secret="sec2",
        events=["post.created"],
        filters={},
    )

    event = {
        "stream_name": "app.social.post.created",
        "message_id": "msg-test-1",
        "service": "social",
        "event_type": "post.created",
        "payload": {"post_id": "p-1", "scope": "public"},
        "retry_count": 0,
    }

    with (
        patch("event_processor.webhook_manager.find_matching_webhooks") as mock_find,
        patch("event_processor.webhook_delivery.deliver") as mock_deliver,
        patch("event_processor.stream_consumer.acknowledge_event") as mock_ack,
    ):
        mock_find.return_value = [(sub1, {"data": 1}), (sub2, {"data": 2})]

        mock_deliver.side_effect = [
            DeliveryResult(True, 200, None, "del-1"),
            DeliveryResult(False, 500, "Server Error", "del-2"),
        ]

        await processor._process_event(event)

        mock_ack.assert_not_called()
        assert "msg-test-1" in processor.active_event_deliveries
        assert str(sub2.id) in processor.active_event_deliveries["msg-test-1"]["pending_sub_ids"]

        retry_key = f"msg-test-1_{sub2.id}"
        assert retry_key in processor.pending_retries
        retry_info = processor.pending_retries[retry_key]

        mock_deliver.side_effect = [DeliveryResult(True, 200, None, "del-2")]
        await processor._execute_retry(retry_key, retry_info)

        mock_ack.assert_called_once_with(event)
        assert "msg-test-1" not in processor.active_event_deliveries
