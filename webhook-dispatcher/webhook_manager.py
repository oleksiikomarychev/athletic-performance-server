"""Webhook subscription manager for filtering and routing events."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_DNS, UUID, uuid5

from database import db_manager
from models import WebhookSubscription
from sqlalchemy import select, text

logger = logging.getLogger(__name__)


def _owner_uuid(owner_id: str) -> UUID:
    """Normalize an owner_id (UUID or Firebase UID) to deterministic UUID."""
    try:
        return UUID(str(owner_id))
    except (ValueError, AttributeError):
        return uuid5(NAMESPACE_DNS, f"firebase:{owner_id}")


def _owner_identifiers(owner_id: str) -> set[str]:
    """Return all canonical string representations of an owner_id (raw + normalized UUID)."""
    raw = str(owner_id).strip()
    if not raw:
        return set()
    return {raw, str(_owner_uuid(raw))}


class WebhookManager:
    """Manages webhook subscriptions and event routing."""

    def __init__(self) -> None:
        """Initialize webhook manager with cache."""
        self._subscription_cache: dict[str, list[WebhookSubscription]] = {}
        self._cache_timestamp: datetime | None = None
        self._cache_ttl: int = 60  # Cache for 60 seconds

    def get_active_subscriptions(self, service: str) -> list[WebhookSubscription]:
        """Get all active webhook subscriptions with a valid owner_id for a service."""
        cache_key = f"subscriptions_{service}"
        now = datetime.now(UTC)

        if (
            self._cache_timestamp
            and cache_key in self._subscription_cache
            and (now - self._cache_timestamp).total_seconds() < self._cache_ttl
        ):
            logger.debug("Using cached subscriptions for %s", service)
            return self._subscription_cache[cache_key]

        try:
            if service == "social":
                session_cm = db_manager.social_session()
            elif service == "messaging":
                session_cm = db_manager.messaging_session()
            else:
                logger.error("Unknown service: %s", service)
                return []

            with session_cm as session:
                # Query active subscriptions with a valid owner_id (ignore legacy ownerless rows)
                stmt = select(WebhookSubscription).where(
                    WebhookSubscription.service == service,
                    WebhookSubscription.active == "true",
                    WebhookSubscription.owner_id.is_not(None),
                    WebhookSubscription.owner_id != "",
                )

                # Filter out expired leases
                stmt = stmt.where(
                    (WebhookSubscription.lease_expires_at.is_(None)) | (WebhookSubscription.lease_expires_at > now)
                )

                result = session.execute(stmt)
                subscriptions = list(result.scalars().all())

                # Update cache
                self._subscription_cache[cache_key] = subscriptions
                self._cache_timestamp = now

                logger.info("Loaded %d active subscriptions for %s", len(subscriptions), service)
                return subscriptions

        except Exception as e:
            logger.error("Error fetching subscriptions for %s: %s", service, e, exc_info=True)
            return []

    def find_matching_webhooks(self, event: dict[str, Any]) -> list[tuple[WebhookSubscription, dict[str, Any]]]:
        """Find all webhook subscriptions that match an event."""
        service = str(event["service"])
        event_type = str(event["event_type"])
        payload = event.get("payload", {})

        subscriptions = self.get_active_subscriptions(service)
        if not subscriptions:
            logger.debug("No active subscriptions for service %s", service)
            return []

        matches: list[tuple[WebhookSubscription, dict[str, Any]]] = []
        for subscription in subscriptions:
            if self._matches_subscription(subscription, event_type, payload):
                delivery_payload = self._build_delivery_payload(event, subscription)
                matches.append((subscription, delivery_payload))

        logger.info("Found %d matching webhooks for event %s", len(matches), event_type)
        return matches

    def _is_channel_member(self, channel_id: str, owner_id: str) -> bool:
        """Verify active channel membership for owner_id in messaging database (fail-closed)."""
        try:
            channel_uuid = UUID(str(channel_id))
        except (ValueError, TypeError):
            return False

        owner_uuid = _owner_uuid(owner_id)
        try:
            with db_manager.messaging_session() as session:
                row = session.execute(
                    text(
                        "SELECT 1 FROM channel_members "
                        "WHERE channel_id = :channel_id AND user_id = :user_id AND left_at IS NULL "
                        "LIMIT 1"
                    ),
                    {"channel_id": channel_uuid, "user_id": owner_uuid},
                ).first()
                return row is not None
        except Exception as exc:
            logger.warning(
                "Failed to verify channel membership for channel=%s owner=%s: %s",
                channel_id,
                owner_id,
                exc,
            )
            return False

    def _is_authorized_for_event(
        self,
        subscription: WebhookSubscription,
        event_type: str,
        payload: dict[str, Any],
        owner_id: str,
    ) -> bool:
        """Enforce access boundaries so private social posts and foreign messaging channels never leak."""
        owner_ids = _owner_identifiers(owner_id)
        if not owner_ids:
            return False

        if subscription.service == "social":
            is_post_event = event_type.startswith("post.")
            if is_post_event or "scope" in payload:
                scope = payload.get("scope")
                if scope != "public":
                    author_candidates: set[str] = set()
                    for key in ("author_id", "firebase_uid"):
                        val = payload.get(key)
                        if val is not None:
                            author_candidates.add(str(val))
                    return bool(owner_ids & author_candidates)
            return True

        if subscription.service == "messaging":
            explicit_participants: set[str] = set()
            for list_key in ("members", "participant_ids"):
                raw_list = payload.get(list_key)
                if isinstance(raw_list, list):
                    for item in raw_list:
                        if item is not None:
                            explicit_participants.add(str(item))
            for scalar_key in ("sender_id", "user_id", "added_by", "created_by", "recipient_id"):
                val = payload.get(scalar_key)
                if val is not None:
                    explicit_participants.add(str(val))

            if owner_ids & explicit_participants:
                return True

            channel_id = payload.get("channel_id")
            if channel_id is not None:
                return self._is_channel_member(str(channel_id), owner_id)

            return False

        return False

    def _matches_subscription(
        self,
        subscription: WebhookSubscription,
        event_type: str,
        payload: dict[str, Any],
    ) -> bool:
        """Check if an event matches a webhook subscription's owner, access rules, events, and filters."""
        owner_id = (getattr(subscription, "owner_id", None) or "").strip()
        if not owner_id:
            return False

        if not subscription.events or event_type not in subscription.events:
            return False

        if not self._is_authorized_for_event(subscription, event_type, payload, owner_id):
            return False

        filters: dict[str, Any] = subscription.filters or {}

        # Filter by scope (for social posts)
        if "scope" in filters and "scope" in payload:
            allowed_scopes = filters["scope"]
            if isinstance(allowed_scopes, list) and payload["scope"] not in allowed_scopes:
                return False

        # Filter by authors (social posts, messages)
        if "authors" in filters:
            allowed_authors = filters["authors"]
            author_id = payload.get("author_id") or payload.get("sender_id")
            if isinstance(allowed_authors, list) and author_id is not None:
                allowed_set = {str(a) for a in allowed_authors}
                if str(author_id) not in allowed_set:
                    return False

        # Filter by channel_id (for messaging)
        if "channels" in filters and "channel_id" in payload:
            allowed_channels = filters["channels"]
            channel_id = payload.get("channel_id")
            if isinstance(allowed_channels, list) and channel_id is not None:
                allowed_set = {str(c) for c in allowed_channels}
                if str(channel_id) not in allowed_set:
                    return False

        return True

    def _build_delivery_payload(
        self,
        event: dict[str, Any],
        subscription: WebhookSubscription,
    ) -> dict[str, Any]:
        """Build the payload dictionary to be delivered to the webhook."""
        return {
            "event_type": f"{event['service']}.{event['event_type']}",
            "timestamp": datetime.now(UTC).isoformat(),
            "data": event.get("payload", {}),
        }

    def invalidate_cache(self) -> None:
        """Invalidate the subscription cache."""
        self._subscription_cache.clear()
        self._cache_timestamp = None
        logger.info("Subscription cache invalidated")


# Global webhook manager instance
webhook_manager = WebhookManager()
